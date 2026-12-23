"""Агент против поддельной модели: те же инструменты, но запись — только через подтверждение."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.clients import Orcestr
from hub.config import LLMSettings, Remote, Settings
from hub.llm import LLM
from test_modules import PASSWORD, FakeOrcestr


def call(name: str, args: dict, cid: str = "c1") -> dict:
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class FakeModel:
    """Отвечает по сценарию: список сообщений assistant по очереди. Запоминает, что ему прислали."""

    def __init__(self, script: list[dict]) -> None:
        self.script = script
        self.requests: list[dict] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer k"
        body = json.loads(req.content)
        self.requests.append(body)
        if not self.script:
            return httpx.Response(500, text="сценарий кончился")
        msg = self.script.pop(0)
        return httpx.Response(200, json={"choices": [{"message": msg, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})


def make(tmp_path: Path, model: FakeModel | None, orcestr: FakeOrcestr):
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, orcestr=Remote("http://fake", "hub", "pw"),
    )
    llm = LLM(LLMSettings("http://llm/v1", "k", "deepseek"), transport=httpx.MockTransport(model)) if model else None
    services = {"orcestr": Orcestr("http://o", "hub", "pw", transport=httpx.MockTransport(orcestr))}
    return create_app(settings, services=services, llm=llm)


@pytest.fixture
def orcestr():
    return FakeOrcestr()


def login(c: TestClient) -> None:
    assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200


def test_agent_reads_and_proposes(tmp_path: Path, orcestr: FakeOrcestr):
    model = FakeModel([
        {"role": "assistant", "content": "", "tool_calls": [call("orcestr__services", {})]},
        {"role": "assistant", "content": "", "tool_calls": [call("orcestr__restart", {"server": "tgbots", "service": "tgbot"}, "c2")]},
        {"role": "assistant", "content": "<think>…</think>Кружочки деградировали, предложил рестарт."},
    ])
    with TestClient(make(tmp_path, model, orcestr), headers={"X-Hub": "1"}) as c:
        login(c)
        assert c.get("/api/agent").json() == {"model": "deepseek"}
        out = c.post("/api/agent", json={"messages": [{"role": "user", "content": "что с ботами?"}]}).json()

        assert out["reply"] == "Кружочки деградировали, предложил рестарт."
        assert [(s["tool"], s["status"]) for s in out["steps"]] == [("orcestr.services", "done"), ("orcestr.restart", "pending")]
        # Рестарт не выполнен — ждёт владельца
        assert orcestr.actions == []
        pending = c.post("/api/tools/hub.pending", json={}).json()["result"]
        assert [(p["tool"], p["actor"]) for p in pending] == [("orcestr.restart", "agent")]

        # Модель видела инструменты с точками, заменёнными на __, и результат чтения
        first, last = model.requests[0], model.requests[-1]
        assert "orcestr__restart" in {t["function"]["name"] for t in first["tools"]}
        assert first["thinking"] == {"type": "disabled"}
        assert [m["role"] for m in last["messages"]] == ["system", "user", "assistant", "tool", "assistant", "tool"]
        assert "Кружочки" in last["messages"][3]["content"]
        assert last["messages"][5]["content"] == "предложено, ждёт подтверждения владельца"
        # Переписка возвращается клиенту целиком, без системного промпта
        assert [m["role"] for m in out["messages"]] == ["user", "assistant", "tool", "assistant", "tool", "assistant"]

        c.post(f"/api/confirmations/{out['steps'][1]['confirmation']}/approve")
        assert orcestr.actions == [{"action": "container.restart", "target": "tgbot"}]
        audit = c.post("/api/tools/hub.audit", json={}).json()["result"]
        assert {(e["actor"], e["tool"], e["status"]) for e in audit} >= {
            ("agent", "orcestr.services", "done"), ("agent", "orcestr.restart", "pending"), ("agent", "orcestr.restart", "done"),
        }


def test_agent_survives_bad_calls(tmp_path: Path, orcestr: FakeOrcestr):
    model = FakeModel([
        {"role": "assistant", "content": "", "tool_calls": [
            call("orcestr__nope", {}), call("orcestr__restart", {"server": "tgbots"}, "c2"),
        ]},
        {"role": "assistant", "content": "Не вышло."},
    ])
    with TestClient(make(tmp_path, model, orcestr), headers={"X-Hub": "1"}) as c:
        login(c)
        out = c.post("/api/agent", json={"messages": [{"role": "user", "content": "x"}]}).json()
    assert [(s["tool"], s["status"], s["error"]) for s in out["steps"]] == [
        ("orcestr.nope", "error", "нет такого инструмента"), ("orcestr.restart", "error", "неверные аргументы"),
    ]
    assert out["reply"] == "Не вышло."


def test_agent_hides_write_only_values(tmp_path: Path, orcestr: FakeOrcestr):
    args = {"server": "tgbots", "service": "summarizetgbot", "key": "BOT_TOKEN", "value": "s3cr3t"}
    model = FakeModel([
        {"role": "assistant", "content": "", "tool_calls": [call("orcestr__env_set", args)]},
        {"role": "assistant", "content": "Предложил."},
    ])
    with TestClient(make(tmp_path, model, orcestr), headers={"X-Hub": "1"}) as c:
        login(c)
        out = c.post("/api/agent", json={"messages": [{"role": "user", "content": "смени токен"}]}).json()
    assert out["steps"][0]["args"]["value"] == "•••"


def test_agent_needs_key_and_login(tmp_path: Path, orcestr: FakeOrcestr):
    with TestClient(make(tmp_path, None, orcestr), headers={"X-Hub": "1"}) as c:
        assert c.post("/api/agent", json={"messages": []}).status_code == 401
        assert c.get("/api/agent").status_code == 401
        login(c)
        assert c.get("/api/agent").status_code == 404


def test_agent_model_error_is_502(tmp_path: Path, orcestr: FakeOrcestr):
    with TestClient(make(tmp_path, FakeModel([]), orcestr), headers={"X-Hub": "1"}) as c:
        login(c)
        r = c.post("/api/agent", json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 502 and "500" in r.json()["detail"]
