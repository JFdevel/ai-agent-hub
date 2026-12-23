"""newera целиком: каждый инструмент хаба — тот запрос к newera, который нужен, а её отказ — по-русски."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.clients import Newera
from hub.config import Remote, Settings
from test_modules import PASSWORD, PROJECT

PID, SID, BID, EID, IID = "p1", "s1", "b1", "e1", "i1"
IDEA = {"id": IID, "title": "Идея", "note": "", "status": "inbox", "readyToPromote": True,
        "createdAt": "2026-11-01T10:00:00Z", "cooldownUntil": "2026-11-02T10:00:00Z"}


class Fake:
    """Запоминает запросы; отвечает заготовкой или эхом."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str, dict | None]] = []
        self.fail: dict | None = None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/api/v1")
        if path == "/auth/login":
            return httpx.Response(200, json={"token": "t", "expiresAt": "2027-01-01T00:00:00Z"})
        query = f"?{req.url.query.decode()}" if req.url.query else ""
        self.seen.append((req.method, path + query, json.loads(req.content) if req.content else None))
        if self.fail:
            return httpx.Response(self.fail["status"], json=self.fail)
        if req.method == "DELETE":
            return httpx.Response(204)
        if path in (f"/projects/{PID}", f"/projects/{PID}/next-action"):
            return httpx.Response(200, json={**PROJECT, "version": 7})
        if path.startswith("/ideas") and not path.endswith("/promote"):
            return httpx.Response(200, json=[IDEA] if req.method == "GET" else IDEA)
        if path == "/projects":
            return httpx.Response(200, json=[PROJECT])
        if req.method == "GET":
            return httpx.Response(200, json=[{"from": path}])
        return httpx.Response(200, json={"ok": path})


@pytest.fixture
def hub(tmp_path: Path):
    fake = Fake()
    settings = Settings(data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False, owner_login="me",
                        owner_password=PASSWORD, newera=Remote("http://fake", "me", "pw"))
    services = {"newera": Newera("http://newera", "me", "pw", transport=httpx.MockTransport(fake))}
    with TestClient(create_app(settings, services=services), headers={"X-Hub": "1"}) as c:
        assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200
        yield c, fake


def run(c: TestClient, name: str, args: dict | None = None) -> dict:
    out = c.post(f"/api/tools/{name}", json=args or {}).json()
    assert out.get("status") == "done", out
    return out


def test_project_whole(hub):
    c, fake = hub
    out = run(c, "newera.project", {"project_id": PID})["result"]
    assert out["project"]["version"] == 7 and out["steps"] == [{"from": f"/projects/{PID}/steps"}]
    assert set(out) == {"project", "steps", "blockers", "expenses", "events"}
    assert sorted(p for _, p, _ in fake.seen) == sorted(
        f"/projects/{PID}{tail}" for tail in ("", "/steps", "/blockers", "/expenses", "/events"))


def test_every_write_maps_to_newera(hub):
    c, fake = hub
    cases = [
        ("newera.project_edit", {"project_id": PID, "definition_of_done": "Работает", "hours_per_week": 5},
         ("PATCH", f"/projects/{PID}", {"version": 7, "definitionOfDone": "Работает", "hoursPerWeek": 5})),
        ("newera.transition", {"project_id": PID, "to": "active"},
         ("POST", f"/projects/{PID}/transition", {"to": "active"})),
        ("newera.transition", {"project_id": PID, "to": "paused", "reason": "сессия"},
         ("POST", f"/projects/{PID}/transition", {"to": "paused", "reason": "сессия"})),
        ("newera.extend", {"project_id": PID, "due_date": "2026-12-05", "reason": "урезал отчёт"},
         ("POST", f"/projects/{PID}/extend", {"dueDate": "2026-12-05", "reason": "урезал отчёт"})),
        ("newera.next_action", {"project_id": PID, "text": "Позвонить", "at": "2026-11-20T10:00:00Z"},
         ("PUT", f"/projects/{PID}/next-action", {"text": "Позвонить", "at": "2026-11-20T10:00:00Z"})),
        ("newera.step_add", {"project_id": PID, "title": "Макет", "optional": True},
         ("POST", f"/projects/{PID}/steps", {"title": "Макет", "optional": True})),
        ("newera.step_edit", {"step_id": SID, "done": True}, ("PATCH", f"/steps/{SID}", {"done": True})),
        ("newera.step_delete", {"step_id": SID}, ("DELETE", f"/steps/{SID}", None)),
        ("newera.blocker_add", {"project_id": PID, "kind": "delivery", "description": "Плата",
                                "expected_date": "2026-11-25", "cost": 900},
         ("POST", f"/projects/{PID}/blockers", {"kind": "delivery", "description": "Плата",
                                                "expectedDate": "2026-11-25", "cost": 900})),
        ("newera.blocker_edit", {"blocker_id": BID, "expected_date": "2026-11-28"},
         ("PATCH", f"/blockers/{BID}", {"expectedDate": "2026-11-28"})),
        ("newera.blocker_resolve", {"blocker_id": BID}, ("POST", f"/blockers/{BID}/resolve", {"outcome": "resolved"})),
        ("newera.expense_add", {"project_id": PID, "amount": 450},
         ("POST", f"/projects/{PID}/expenses", {"amount": 450})),
        ("newera.expense_delete", {"expense_id": EID}, ("DELETE", f"/expenses/{EID}", None)),
        ("newera.review_done", {"note": "ровно"}, ("POST", "/review", {"note": "ровно"})),
        ("newera.settings_edit", {"max_active_projects": 2, "review_hour": 19},
         ("PATCH", "/settings", {"maxActiveProjects": 2, "reviewHour": 19})),
        ("newera.idea_edit", {"idea_id": IID, "status": "parked"}, ("PATCH", f"/ideas/{IID}", {"status": "parked"})),
        ("newera.promote", {"idea_id": IID, "definition_of_done": "Сайт открыт", "due_date": "2026-12-20",
                            "hours_per_week": 6, "steps": [{"title": "Домен"}],
                            "needs": [{"description": "Хостинг", "expected_date": "2026-11-20"}]},
         ("POST", f"/ideas/{IID}/promote", {
             "definitionOfDone": "Сайт открыт", "dueDate": "2026-12-20", "hoursPerWeek": 6, "moneyBudget": 0,
             "steps": [{"title": "Домен", "optional": False}],
             "needs": [{"kind": "other", "description": "Хостинг", "expectedDate": "2026-11-20", "cost": 0}]})),
    ]
    for name, args, expected in cases:
        fake.seen.clear()
        run(c, name, args)
        assert fake.seen[-1] == expected, name


def test_reads(hub):
    c, fake = hub
    for name, args, path in [
        ("newera.budget", {}, "/budget"), ("newera.review", {}, "/review"), ("newera.settings", {}, "/settings"),
        ("newera.blockers", {}, "/blockers"),
        ("newera.blockers", {"all": True}, "/blockers?status=waiting&status=resolved&status=cancelled"),
        ("newera.ideas", {"all": True}, "/ideas?status=inbox&status=parked&status=promoted&status=discarded"),
    ]:
        run(c, name, args)
        assert fake.seen[-1] == ("GET", path, None), name
    assert run(c, "newera.ideas")["result"][0]["cooldown_until"] == "2026-11-02T10:00:00Z"
    run(c, "newera.projects", {"all": True})
    assert fake.seen[-1][1].endswith("status=queued&status=paused&status=done&status=dropped")


def test_refusal_in_russian(hub):
    c, fake = hub
    fake.fail = {"type": "about:blank", "title": "Conflict", "status": 409, "code": "wip_limit_reached",
                 "detail": "all project slots are taken", "limit": 1, "active": 1}
    out = c.post("/api/tools/newera.transition", json={"project_id": PID, "to": "active"}).json()
    assert out["error"] == ("newera: все слоты заняты (1 из 1): сначала закончите, поставьте на паузу или бросьте "
                            "другой проект")
    fake.fail = {"type": "about:blank", "title": "Teapot", "status": 418, "code": "new_rule", "detail": "as is"}
    assert c.post("/api/tools/newera.budget", json={}).json()["error"] == "newera: as is"
