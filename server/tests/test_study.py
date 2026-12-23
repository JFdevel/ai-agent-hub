"""Учёба через узел: настоящая очередь вызовов, узел играет второй поток теста."""

import datetime as dt
import hashlib
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.config import Settings
from hub.modules import node, study
from test_modules import PASSWORD

TOKEN = "node-token-for-tests"
NODE = {"Authorization": f"Bearer {TOKEN}"}
ITEM = {"id": "d1", "kind": "debt", "discipline": "Физика", "teacher": "Иванов И.И.", "status": "ready",
        "status_name": "Готово к сдаче", "my_deadline": None, "task_text": "", "task_link": "", "notes": "",
        "form": "Зачёт", "semester": "2", "in_lms": True, "last_contact": None,
        "actions": [{"code": "missed", "label": "Ходил — не застал"}, {"code": "submitted", "label": "Сдал"}]}
TODAY = {"synced": "2026-11-03T10:00:00", "working": [], "visits": [{
    "teacher": "Иванов И.И.", "email": "", "message_url": "", "contacts": "", "error": "", "urgent": True,
    "items": [{"id": "d1", "discipline": "Физика", "why": "сдать работу", "urgent": True}],
    "days": [{"date": dt.date.today().isoformat(), "start": "12:20", "end": "15:40", "room": "1-292М", "hint": "…"}],
}]}


@pytest.fixture
def hub(tmp_path: Path):
    study._cache.clear()
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, node_token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(),
    )
    with TestClient(create_app(settings, services={"node": node.Broker()}), headers={"X-Hub": "1"}) as c:
        assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200
        yield c


def tool(c: TestClient, name: str, args: dict | None = None) -> dict:
    return c.post(f"/api/tools/{name}", json=args or {}).json()


def as_node(c: TestClient, answers: dict, seen: list) -> threading.Thread:
    """Узел: забирает вызовы, пока не ответит на все ожидаемые методы."""
    def loop():
        left = dict(answers)
        while left:
            for call in c.get("/api/node/calls?wait=5", headers=NODE).json():
                seen.append((call["method"], call["params"]))
                result, error = left.pop(call["method"])
                c.post(f"/api/node/calls/{call['id']}", headers=NODE, json={"result": result, "error": error})
    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return t


def test_offline_node_fails_fast_and_stays_out_of_today(hub: TestClient):
    out = tool(hub, "study.today")
    assert (out["status"], out["error"]) == ("error", "узел на ПК не в сети")
    assert [f for f in tool(hub, "hub.today")["result"] if f["source"] == "study"] == []
    assert tool(hub, "node.status")["result"]["live"] is False


def test_calls_go_through_the_node(hub: TestClient):
    seen: list = []
    t = as_node(hub, {"mgtu.today": (TODAY, None), "mgtu.act": ({**ITEM, "status": "submitted", "actions": [],
                                                                 "events": [], "teachers": []}, None)}, seen)
    # Узел на связи: первый long-poll отметил его
    for _ in range(50):
        if tool(hub, "node.status")["result"]["live"]:
            break
    feed = [f for f in tool(hub, "hub.today")["result"] if f["source"] == "study"]
    assert [(f["title"], f["detail"]) for f in feed] == [
        ("Иванов И.И.: Физика", "сдать работу · сегодня 12:20, 1-292М")]
    done = tool(hub, "study.act", {"id": "d1", "action": "submitted", "note": "лично"})
    t.join(10)
    assert done["result"]["status"] == "submitted"
    assert seen == [("mgtu.today", {}), ("mgtu.act", {"id": "d1", "action": "submitted", "note": "лично"})]
    # Запись владельца — в журнал
    audit = tool(hub, "hub.audit")["result"]
    assert ("owner", "study.act", "done") in {(e["actor"], e["tool"], e["status"]) for e in audit}


def test_node_error_reaches_the_user(hub: TestClient):
    t = as_node(hub, {"mgtu.items": (None, "mgtu не подключён к узлу")}, [])
    for _ in range(50):
        if tool(hub, "node.status")["result"]["live"]:
            break
    out = tool(hub, "study.items")
    t.join(10)
    assert (out["status"], out["error"]) == ("error", "mgtu не подключён к узлу")


def test_bad_action_rejected_in_hub(hub: TestClient):
    r = hub.post("/api/tools/study.act", json={"id": "d1", "action": "drop"})
    assert r.status_code == 422


def test_calls_need_node_token(hub: TestClient):
    assert hub.get("/api/node/calls?wait=0").status_code == 401
    assert hub.post("/api/node/calls/x", json={"result": 1}).status_code == 401
    # Ответ на неизвестный вызов не ломает ничего
    assert hub.post("/api/node/calls/x", headers=NODE, json={"result": 1}).json() == {"ok": False}
