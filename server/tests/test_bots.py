"""Боты: инструменты хаба против поддельных JSON-API ботов (тот же контракт, что admin/api.py и bot/api.py)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.clients import BotClient
from hub.config import BotAPI, Settings
from hub.modules import bots
from test_modules import PASSWORD

CHATS = [
    {"chat_id": -5, "title": "Друзья", "status": "allowed", "added_by": "я", "autopost": True, "updated_at": 100,
     "today_messages": 12},
    {"chat_id": -6, "title": "Работа", "status": "pending", "added_by": "Петя", "autopost": False, "updated_at": 200,
     "today_messages": 0},
]
STATS = {"videos": 10, "uses_total": 99, "users_total": 5, "users_24h": 2, "new_users_24h": 1, "sends_24h": {"inline": 3},
         "submissions_pending": 2, "editors": 1, "banned": 0, "favorites": 4, "missed_queries": 3, "import_pending": 0,
         "busy": False}
JOB = {"percent": 0, "running": False, "finished": False, "results": []}


class FakeBot:
    def __init__(self, token: str):
        self.token = token
        self.calls: list[tuple[str, str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"detail": "нужен токен"})
        body = json.loads(request.content) if request.content and request.method != "PUT" else request.content or None
        self.calls.append((request.method, request.url.path, body))
        return self.answer(request.method, request.url.path, request)

    def answer(self, method: str, path: str, request: httpx.Request) -> httpx.Response:
        routes = {
            ("GET", "/api/chats"): {"chats": CHATS, "today": "2026-11-04"},
            ("GET", "/api/chats/-5/days"): {"days": [{"day": "2026-11-04", "summary": "болтали", "final": False}]},
            ("POST", "/api/chats/-5/summary"): {"text": "пересказ", "days": 3},
            ("POST", "/api/chats/-6"): {"chat_id": -6, "title": "Работа", "status": "allowed", "autopost": False},
            ("GET", "/api/stats"): STATS,
            ("GET", "/api/videos"): {"total": 1, "items": [{"id": 1, "title": "Кот", "tags": "", "description": "",
                                                            "uses": 5, "added_by": "", "created_at": None, "local": True}]},
            ("DELETE", "/api/videos/1"): {"deleted": 1},
            ("GET", "/api/jobs"): {"import": JOB, "refresh": JOB, "scrape": {**JOB, "page": 0}, "import_pending": 4},
            ("GET", "/api/videos/1/thumb"): None,
            ("PUT", "/api/videos/1/media"): {"id": 1},
        }
        if (method, path) == ("GET", "/api/videos/1/thumb"):
            return httpx.Response(200, content=b"JPEG", headers={"content-type": "image/jpeg"})
        if (method, path) == ("POST", "/api/bans"):
            return httpx.Response(422, json={"detail": "Владельца забанить нельзя"})
        if (method, path) not in routes:
            return httpx.Response(404, json={"detail": "нет"})
        return httpx.Response(200, json=routes[(method, path)])


@pytest.fixture
def setup(tmp_path: Path):
    circles, summary = FakeBot("c-tok"), FakeBot("s-tok")
    services = {bots.ID: bots.Bots(
        circles=BotClient("кружочки", "http://admin:8080", "c-tok", transport=httpx.MockTransport(circles)),
        summary=BotClient("пересказ", "http://summarizetgbot:8081", "s-tok", transport=httpx.MockTransport(summary)),
    )}
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False, owner_login="me",
        owner_password=PASSWORD, circles=BotAPI("http://admin:8080", "c-tok"), summary=BotAPI("http://x", "s-tok"),
    )
    with TestClient(create_app(settings, services=services), headers={"X-Hub": "1"}) as c:
        assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200
        yield c, circles, summary


def tool(c: TestClient, name: str, args: dict | None = None) -> dict:
    return c.post(f"/api/tools/{name}", json=args or {}).json()


def test_section_and_feed(setup):
    c, circles, summary = setup
    assert {"id": "bots", "title": "Боты", "url": None} in c.get("/api/modules").json()
    feed = [(f["level"], f["title"]) for f in tool(c, "hub.today")["result"] if f["source"] == "bots"]
    assert feed == [("warning", "Пересказ: «Работа» ждёт решения"), ("info", "Кружки: 2 на модерации")]


def test_summary_tools(setup):
    c, _, summary = setup
    assert [ch["title"] for ch in tool(c, "bots.chats")["result"]] == ["Друзья", "Работа"]
    assert tool(c, "bots.days", {"chat_id": -5, "limit": 3})["result"][0]["summary"] == "болтали"
    assert tool(c, "bots.summarize", {"chat_id": -5, "days": 3})["result"] == {"text": "пересказ", "days": 3}
    assert tool(c, "bots.chat", {"chat_id": -6, "action": "allow"})["result"]["status"] == "allowed"
    assert ("POST", "/api/chats/-6", {"action": "allow", "enabled": False}) in summary.calls
    assert c.post("/api/tools/bots.summarize", json={"chat_id": -5, "days": 30}).status_code == 422


def test_circles_tools(setup):
    c, circles, _ = setup
    assert tool(c, "bots.circles")["result"]["videos"] == 10
    assert tool(c, "bots.videos", {"q": "кот", "page": 1})["result"]["items"][0]["title"] == "Кот"
    assert circles.calls[-1][1] == "/api/videos"
    assert tool(c, "bots.video_delete", {"id": 1})["result"] == {"deleted": 1}
    assert tool(c, "bots.jobs")["result"]["import_pending"] == 4
    out = tool(c, "bots.ban", {"user_id": 42})
    assert (out["status"], out["error"]) == ("error", "кружочки: Владельца забанить нельзя")


def test_files_go_through_hub_for_the_owner_only(setup):
    c, circles, _ = setup
    r = c.get("/api/bots/circles/1/thumb")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, b"JPEG", "image/jpeg")
    assert c.get("/api/bots/circles/2/thumb").status_code == 404
    r = c.put("/api/bots/circles/1/media", content=b"mp4", headers={"Content-Type": "video/mp4"})
    assert r.json() == {"id": 1} and ("PUT", "/api/videos/1/media", b"mp4") in circles.calls
    assert tool(c, "hub.audit")["result"][0]["tool"] == "bots.video_replace"
    c.post("/api/logout")
    assert c.get("/api/bots/circles/1/thumb").status_code == 401


def test_agent_writes_wait_for_owner(setup, tmp_path):
    c, circles, _ = setup
    from hub.tools import Ctx

    reg = c.app.state.registry
    ctx = Ctx("agent", c.app.state.db, c.app.state.services)
    out = c.portal.call(reg.run, "bots.video_delete", {"id": 1}, ctx)
    assert out.status == "pending" and not any(m == "DELETE" for m, _, _ in circles.calls)
