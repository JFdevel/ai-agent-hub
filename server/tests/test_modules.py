"""Модули newera и orcestr против поддельных серверов (httpx.MockTransport)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.clients import Newera, Orcestr
from hub.config import Remote, Settings
from hub.modules.orcestr import env_edit
from hub.tools import Ctx

PASSWORD = "correct horse battery"

PROJECT = {
    "id": "p1", "title": "Хаб", "status": "active", "nextAction": "Написать модуль", "nextActionAt": "2026-11-04T10:00:00Z",
    "dueDate": "2026-11-30", "stepsRequired": 4, "stepsRequiredDone": 1,
}
SUMMARY = {"needsDecision": 1, "overdueBlockers": 0, "reviewDue": True}


class FakeNewera:
    def __init__(self) -> None:
        self.logins = 0
        self.ideas: list[dict] = []
        self.calls: list[str] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append(f"{req.method} {path}?{req.url.query.decode()}")
        if path == "/api/v1/auth/login":
            self.logins += 1
            return httpx.Response(200, json={"token": f"t{self.logins}", "expiresAt": "2027-01-01T00:00:00Z"})
        # Первый токен «протухает»: проверяем повторный вход
        if req.headers.get("authorization") != "Bearer t2":
            return httpx.Response(401, json={"code": "unauthorized"})
        if path == "/api/v1/summary":
            return httpx.Response(200, json=SUMMARY)
        if path == "/api/v1/projects":
            return httpx.Response(200, json=[PROJECT])
        if path == "/api/v1/ideas" and req.method == "GET":
            return httpx.Response(200, json=self.ideas)
        if path == "/api/v1/ideas" and req.method == "POST":
            body = json.loads(req.content)
            idea = {"id": "i1", "note": "", **body, "status": "inbox", "readyToPromote": False,
                    "createdAt": "2026-11-03T12:00:00Z"}
            self.ideas.append(idea)
            return httpx.Response(201, json=idea)
        if path == "/api/v1/projects/p1/next-action/done":
            return httpx.Response(200, json={**PROJECT, "nextAction": ""})
        if path == "/api/v1/projects/nope/next-action/done":
            return httpx.Response(404, json={"title": "Not Found", "status": 404, "code": "not_found", "detail": "project not found"})
        return httpx.Response(404)


STATE = {
    "servers": [{
        "id": "tgbots", "name": "tgbots · play2go", "status": "up", "error": None,
        "host": {"cpu": 7.9, "mem_pct": 43.8, "disk_pct": 21.6, "load1": 0.12, "uptime": 3600.0,
                 "reboot_required": True, "failed_units": []},
        "containers": [
            {"name": "summarizetgbot-bot-1", "state": "running", "running": True, "health": "healthy",
             "restart_count": 2, "started_at": 500.0, "stats": {"cpu": 0.3, "mem": 5e7}},
            {"name": "tgbot", "state": "exited", "running": False, "health": None, "restart_count": 0,
             "started_at": 400.0, "stats": None},
        ],
        "services": [
            {"id": "summarizetgbot", "title": "Саммари", "status": "ok", "project": "summarizetgbot", "dir": "/opt/s",
             "kind": "telegram-bot", "repo": "https://github.com/JFdevel/summarizetgbot",
             "containers": ["summarizetgbot-bot-1"],
             "env_check": {"missing": [{"key": "STATUS_FILE", "default": "data/status.json"}], "extra": ["OLD"]},
             "deploy": {"deployed": "b1c712da8dec", "head": {"commit": "b1c712da8dec", "subject": "Add /del"},
                        "last_result": "success", "last_run": 900.0, "failed": None, "failed_subject": None,
                        "running": False, "timer_active": True},
             "problems": [{"level": "info", "text": "в .env не заданы LOG_LEVEL — действуют значения по умолчанию"}]},
            {"id": "tgbot", "title": "Кружочки", "status": "degraded", "project": None, "dir": None,
             "containers": ["tgbot"], "problems": [{"level": "down", "text": "tgbot: unhealthy"}]},
        ],
    }],
    "alerts": [],
}

ALERTS = {
    "open": [
        {"key": "down:tgbots:tgbot", "server": "tgbots", "service": "tgbot", "severity": "critical",
         "title": "Кружочки упали", "detail": "unhealthy", "started_at": 1000.0},
        {"key": "warn:tgbots:x", "server": "tgbots", "service": "x", "severity": "warning", "title": "Заглушено",
         "detail": None, "started_at": 900.0},
    ],
    "history": [{"key": "deploy:1", "server": "tgbots", "service": "tgbot", "severity": "ok",
                 "title": "tgbot: задеплоено 8b32ec9", "detail": "Deploy", "started_at": 800.0, "resolved_at": 800.0}],
    # Тишина на весь сервис x — тревога x заглушена, хотя её ключ не назван; истёкшая тишина не считается
    "mutes": [{"scope": "svc:tgbots/x", "until": 4e9}, {"scope": "alert:down:tgbots:tgbot", "until": 1.0}],
}

BACKUPS = {"jobs": [
    {"server": "tgbots", "id": "tgbot-db", "kind": "sqlite", "last_ok": {"id": 14, "ts": 700.0, "size": 164125},
     "last_run": {"id": 14, "error": None}, "last_failed": False, "next_due": 2000.0, "running": False},
    {"server": "tgbots", "id": "tgbot-media", "kind": "mirror", "last_ok": {"id": 15, "ts": 700.0, "size": 10},
     "last_run": {"id": 16, "error": "ssh: timeout"}, "last_failed": True, "next_due": 2000.0, "running": False},
]}


class FakeOrcestr:
    def __init__(self) -> None:
        self.actions: list[dict] = []
        self.calls: list[str] = []
        self.newbot: list[tuple[str, dict]] = []
        self.env ="# бот\nBOT_TOKEN=t0ken\nLOG_LEVEL=INFO\n"

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/api/login":
            assert req.headers["x-orcestr"] == "1"
            return httpx.Response(200, json={"ok": True}, headers={"set-cookie": "orcestr_session=s1; HttpOnly; Secure"})
        if req.headers.get("cookie") != "orcestr_session=s1" or req.headers.get("x-orcestr") != "1":
            return httpx.Response(401)
        self.calls.append(f"{req.method} {path}?{req.url.query.decode()}")
        if path == "/api/state":
            return httpx.Response(200, json=STATE)
        if path == "/api/alerts":
            return httpx.Response(200, json=ALERTS)
        if path == "/api/backups":
            return httpx.Response(200, json=BACKUPS)
        if path == "/api/backups/14/download":
            return httpx.Response(200, content=b"SQLite gz", headers={
                "content-type": "application/gzip", "content-disposition": 'attachment; filename="tgbot-db.db.gz"'})
        if path == "/api/backups/99/download":
            return httpx.Response(404, json={"detail": "снимок не найден (старые удаляются по keep)"})
        if path == "/api/metrics/host":
            return httpx.Response(200, json=[{"t": 1.0, "cpu": 5.0, "load1": 0.1, "mem_used": 1.0, "mem_total": 4.0}])
        if path == "/api/servers/tgbots/logs":
            return httpx.Response(200, json=[{"ts": 1.0, "level": "INFO", "text": "started"}])
        if path == "/api/servers/tgbots/services/summarizetgbot/env":
            if req.method == "PUT":
                self.env = json.loads(req.content)["text"]
                return httpx.Response(200, json={"ok": True, "backup": "/var/lib/orcestr/env/x"})
            reveal = req.url.params.get("reveal") == "true"
            pairs = [line.split("=", 1) for line in self.env.splitlines() if "=" in line]
            entries = [{"key": k, "value": v if reveal or k != "BOT_TOKEN" else f"•••• ({len(v)})",
                        "secret": k == "BOT_TOKEN"} for k, v in pairs]
            return httpx.Response(200, json={"path": "/opt/s/.env", "exists": True, "entries": entries,
                                             "text": self.env if reveal else None})
        if path == "/api/servers/tgbots/processes":
            return httpx.Response(200, json=[
                {"pid": 1, "user": "root", "cpu": 0.1, "mem": 9.0, "rss": 900, "elapsed": 5, "comm": "dockerd", "args": "/usr/bin/dockerd"},
                {"pid": 2, "user": "1000", "cpu": 7.3, "mem": 5.7, "rss": 500, "elapsed": 9, "comm": "python", "args": "python -m bot"},
            ])
        if path == "/api/servers/tgbots/units":
            return httpx.Response(200, json={"units": [
                {"unit": "apport.service", "load": "loaded", "active": "inactive", "sub": "dead", "description": "Apport"},
                {"unit": "ssh.service", "load": "loaded", "active": "active", "sub": "running", "description": "OpenSSH"},
                {"unit": "hub-deploy.timer", "load": "loaded", "active": "active", "sub": "waiting", "description": "Hub deploy"},
                {"unit": "mdadm.service", "load": "loaded", "active": "failed", "sub": "failed", "description": "RAID"},
            ]})
        if path == "/api/servers/tgbots/unit-logs":
            return httpx.Response(200, json=[{"ts": 2.0, "level": None, "text": "Started OpenSSH"}])
        if path == "/api/servers/tgbots/docker-df":
            return httpx.Response(200, json=[{"Type": "Images", "TotalCount": "22", "Active": "18",
                                              "Size": "2.1GB", "Reclaimable": "28MB (1%)"}])
        if path.startswith("/api/servers/tgbots/newbot/"):
            step, body = path.rsplit("/", 1)[1], json.loads(req.content)
            self.newbot.append((step, body))
            return httpx.Response(200, json={
                "key": {"public_key": "ssh-ed25519 AAAA mybot-deploy@tgbots", "exists": False,
                        "settings_url": "https://github.com/JFdevel/mybot/settings/keys/new",
                        "remote": "git@github-mybot:JFdevel/mybot.git"},
                "check": {"ok": True, "output": "ref: refs/heads/master\tHEAD", "default_branch": "master"},
                "clone": {"compose": ["compose.yaml"], "example": "BOT_TOKEN=\n", "env_exists": False, "dir": "/opt/mybot"},
                "env": {"ok": True},
                "install": {"ok": True, "unit": "mybot-deploy.service"},
            }[step])
        if path in ("/api/mutes", "/api/backups/run", "/api/servers/tgbots/actions"):
            if req.content:
                self.actions.append(json.loads(req.content))
            return httpx.Response(200, json={"ok": True, "exit_code": 0, "output": ""})
        return httpx.Response(404)


@pytest.fixture
def fakes():
    return FakeNewera(), FakeOrcestr()


@pytest.fixture
def client(tmp_path: Path, fakes):
    newera, orcestr = fakes
    remote = Remote("http://fake", "hub", "pw")
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, newera=remote, orcestr=remote,
    )
    services = {
        "newera": Newera("http://newera", "me", "pw", transport=httpx.MockTransport(newera)),
        "orcestr": Orcestr("http://orcestr", "hub", "pw", transport=httpx.MockTransport(orcestr)),
    }
    app = create_app(settings, services=services)
    with TestClient(app, headers={"X-Hub": "1"}) as c:
        assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200
        c.app_ = app
        yield c


def run(c: TestClient, name: str, args: dict | None = None) -> dict:
    return c.post(f"/api/tools/{name}", json=args or {}).json()


def test_sections_follow_settings(client):
    assert client.get("/api/modules").json() == [
        {"id": "week", "title": "Неделя", "url": None},
        {"id": "newera", "title": "Проекты", "url": None}, {"id": "night", "title": "Ночник", "url": None},
        {"id": "orcestr", "title": "Серверы", "url": None},
    ]


def test_newera_relogins_on_401(client, fakes):
    out = run(client, "newera.projects")
    assert out["status"] == "done"
    assert out["result"][0]["steps"] == "1/4"
    assert fakes[0].logins == 2
    assert "status=active&status=ready_to_resume&status=blocked&status=queued" in fakes[0].calls[-1]


def test_newera_idea_and_problem_detail(client, fakes):
    out = run(client, "newera.idea", {"title": "Голосовые идеи"})
    assert out["result"]["title"] == "Голосовые идеи"
    assert fakes[0].ideas[0] == {"id": "i1", "note": "", "title": "Голосовые идеи", "status": "inbox",
                                 "readyToPromote": False, "createdAt": "2026-11-03T12:00:00Z"}
    err = run(client, "newera.next_done", {"project_id": "nope"})
    assert err == {"status": "error", "result": None, "confirmation": None, "error": "newera: не найдено"}


def test_orcestr_services_and_restart_mapping(client, fakes):
    services = run(client, "orcestr.services")["result"]
    assert [(s["id"], s["status"], s["problems"]) for s in services] == [
        ("summarizetgbot", "ok", []), ("tgbot", "degraded", ["tgbot: unhealthy"]),
    ]
    run(client, "orcestr.restart", {"server": "tgbots", "service": "summarizetgbot"})
    run(client, "orcestr.restart", {"server": "tgbots", "service": "tgbot"})
    run(client, "orcestr.deploy", {"server": "tgbots", "service": "tgbot"})
    assert [(a["action"], a["target"]) for a in fakes[1].actions] == [
        ("compose.restart", "summarizetgbot"), ("container.restart", "tgbot"), ("deploy.run", "tgbot"),
    ]
    assert run(client, "orcestr.restart", {"server": "tgbots", "service": "nope"})["error"] == "нет сервиса tgbots/nope"


def test_agent_restart_waits_for_owner(client, fakes):
    app = client.app_
    out = client.portal.call(
        app.state.registry.run, "orcestr.restart", {"server": "tgbots", "service": "tgbot"},
        Ctx("agent", app.state.db, app.state.services),
    )
    assert out.status == "pending" and fakes[1].actions == []
    client.post(f"/api/confirmations/{out.confirmation}/approve")
    assert fakes[1].actions == [{"action": "container.restart", "target": "tgbot"}]


def test_today_merges_feeds_by_importance(client):
    items = run(client, "hub.today")["result"]
    assert [(i["source"], i["level"], i["title"]) for i in items] == [
        ("orcestr", "critical", "Кружочки упали"),
        ("newera", "warning", "Дедлайн прошёл"),
        ("newera", "info", "Хаб"),
        ("newera", "info", "Недельный обзор"),
    ]


def test_today_survives_dead_module(tmp_path: Path):
    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    remote = Remote("http://fake", "hub", "pw")
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, orcestr=remote,
    )
    app = create_app(settings, services={"orcestr": Orcestr("http://o", "hub", "pw", transport=httpx.MockTransport(down))})
    with TestClient(app, headers={"X-Hub": "1"}) as c:
        c.post("/api/login", json={"login": "me", "password": PASSWORD})
        items = run(c, "hub.today")["result"]
    assert [(i["source"], i["level"], i["title"]) for i in items] == [("orcestr", "warning", "orcestr не отвечает")]


def test_orcestr_server_and_service_detail(client):
    srv = run(client, "orcestr.servers")["result"][0]
    assert (srv["cpu"], srv["reboot_required"]) == (7.9, True) and srv["up_at"] > 0
    svc = run(client, "orcestr.service", {"server": "tgbots", "service": "summarizetgbot"})["result"]
    assert svc["containers"] == [{"name": "summarizetgbot-bot-1", "state": "running", "health": "healthy",
                                  "restarts": 2, "started_at": 500.0, "cpu": 0.3, "mem": 5e7}]
    assert (svc["deploy"]["commit"], svc["deploy"]["subject"], svc["problems"]) == ("b1c712d", "Add /del", [])
    down = run(client, "orcestr.service", {"server": "tgbots", "service": "tgbot"})["result"]
    assert down["containers"][0]["started_at"] is None and down["deploy"] is None
    assert run(client, "orcestr.metrics", {"server": "tgbots"})["result"][0]["mem_pct"] == 25.0


def test_orcestr_server_internals(client, fakes):
    srv = {"server": "tgbots"}
    top = run(client, "orcestr.processes", srv)["result"]
    assert [p["pid"] for p in top] == [2, 1] and top[0]["command"] == "python -m bot"
    assert [p["pid"] for p in run(client, "orcestr.processes", {**srv, "sort": "mem", "limit": 1})["result"]] == [1]
    # Без поиска — упавшие, работающие и таймеры; остановленные только поиском
    units = [u["unit"] for u in run(client, "orcestr.units", srv)["result"]]
    assert units == ["mdadm.service", "ssh.service", "hub-deploy.timer"]
    assert [u["unit"] for u in run(client, "orcestr.units", {**srv, "find": "APPORT"})["result"]] == ["apport.service"]
    assert run(client, "orcestr.unit_log", {**srv, "unit": "ssh.service"})["result"][0]["text"] == "Started OpenSSH"
    assert run(client, "orcestr.docker_disk", srv)["result"] == [
        {"type": "Images", "count": 22, "active": 18, "size": "2.1GB", "reclaimable": "28MB (1%)"}]


def test_orcestr_server_actions_confirm_dangerous(client, fakes):
    srv = {"server": "tgbots"}
    run(client, "orcestr.unit", {**srv, "unit": "ssh.service"})
    run(client, "orcestr.unit", {**srv, "unit": "mdadm.service", "action": "stop"})
    run(client, "orcestr.prune", srv)
    run(client, "orcestr.reboot", srv)
    # orcestr требует ввести имя для опасного — хаб подставляет его сам: подтверждение уже было у него
    assert fakes[1].actions == [
        {"action": "unit.restart", "target": "ssh.service"},
        {"action": "unit.stop", "target": "mdadm.service", "confirm": "mdadm.service"},
        {"action": "server.docker-prune", "target": "", "confirm": "tgbots"},
        {"action": "server.reboot", "target": "", "confirm": "tgbots"},
    ]
    bad = client.post("/api/tools/orcestr.unit", json={**srv, "unit": "ssh; reboot"})
    assert bad.status_code == 422 and len(fakes[1].actions) == 4


def test_orcestr_newbot_wizard(client, fakes):
    bot = {"server": "tgbots", "id": "mybot", "repo": "git@github.com:JFdevel/mybot.git"}
    key = run(client, "orcestr.newbot_key", bot)["result"]
    assert key["public_key"].startswith("ssh-ed25519") and key["exists"] is False
    assert run(client, "orcestr.newbot_check", bot)["result"]["default_branch"] == "master"
    assert run(client, "orcestr.newbot_clone", {**bot, "branch": "master"})["result"]["compose"] == ["compose.yaml"]
    env = {"server": "tgbots", "id": "mybot", "text": "BOT_TOKEN=s3cr3t\n"}
    run(client, "orcestr.newbot_env", env)
    assert run(client, "orcestr.newbot_install", {"server": "tgbots", "id": "mybot", "branch": "master"})["result"] == {
        "ok": True, "unit": "mybot-deploy.service"}
    assert [s for s, _ in fakes[1].newbot] == ["key", "check", "clone", "env", "install"]
    assert fakes[1].newbot[2][1] == {"id": "mybot", "repo": bot["repo"], "branch": "master"}
    assert fakes[1].newbot[4][1] == {"id": "mybot", "branch": "master", "health_timeout": 150}
    # Секреты .env — в orcestr, но не в журнал хаба
    audit = run(client, "hub.audit")["result"]
    assert next(e for e in audit if e["tool"] == "orcestr.newbot_env")["args"]["text"] == "•••"
    # id и репозиторий проверяются ещё в хабе
    for bad in ({**bot, "id": "../etc"}, {**bot, "repo": "https://gitlab.com/x/y"}):
        assert client.post("/api/tools/orcestr.newbot_key", json=bad).status_code == 422
    assert len(fakes[1].newbot) == 5


def test_orcestr_mutes_follow_scopes(client, fakes):
    alerts = {a["key"]: a["muted_until"] for a in run(client, "orcestr.alerts")["result"]}
    assert alerts == {"down:tgbots:tgbot": None, "warn:tgbots:x": 4e9}
    run(client, "orcestr.mute", {"key": "down:tgbots:tgbot"})
    run(client, "orcestr.unmute", {"key": "down:tgbots:tgbot"})
    assert fakes[1].actions == [{"scope": "alert:down:tgbots:tgbot", "minutes": 60}]
    assert fakes[1].calls[-1] == "DELETE /api/mutes?scope=alert%3Adown%3Atgbots%3Atgbot"
    history = run(client, "orcestr.history", {"service": "tgbot"})["result"]
    assert history[0]["title"] == "tgbot: задеплоено 8b32ec9"
    assert fakes[1].calls[-1] == "GET /api/alerts?service=tgbot&limit=50"


def test_orcestr_tail_only_own_containers(client, fakes):
    lines = run(client, "orcestr.tail", {"server": "tgbots", "service": "summarizetgbot"})["result"]
    assert lines == [{"at": 1.0, "level": "INFO", "text": "started"}]
    assert "container=summarizetgbot-bot-1" in fakes[1].calls[-1]
    err = run(client, "orcestr.tail", {"server": "tgbots", "service": "summarizetgbot", "container": "newera-db-1"})
    assert err["error"] == "у summarizetgbot нет контейнера newera-db-1"
    run(client, "orcestr.logs", {"server": "tgbots", "service": "tgbot"})
    assert "level=ERROR" in fakes[1].calls[-1]


def test_orcestr_backups_and_download(client, fakes):
    jobs = {b["job"]: b for b in run(client, "orcestr.backups")["result"]}
    assert (jobs["tgbot-db"]["download"], jobs["tgbot-db"]["error"]) == (14, None)
    assert (jobs["tgbot-media"]["download"], jobs["tgbot-media"]["error"]) == (None, "ssh: timeout")
    run(client, "orcestr.backup", {"server": "tgbots", "job": "tgbot-db"})
    assert fakes[1].actions == [{"server": "tgbots", "job": "tgbot-db"}]

    r = client.get("/api/orcestr/backups/14")
    assert (r.status_code, r.content, r.headers["content-disposition"]) == (
        200, b"SQLite gz", 'attachment; filename="tgbot-db.db.gz"')
    missing = client.get("/api/orcestr/backups/99")
    assert (missing.status_code, missing.json()["detail"]) == (502, "orcestr: снимок не найден (старые удаляются по keep)")
    log = run(client, "hub.audit")["result"]
    assert [e["args"] for e in log if e["tool"] == "orcestr.download"] == [{"run": 14}]


def test_env_edit_keeps_layout():
    text = "# бот\nBOT_TOKEN=old\n\nLOG_LEVEL=INFO\nBOT_TOKEN=dup\n"
    assert env_edit(text, "BOT_TOKEN", "new") == "# бот\nBOT_TOKEN=new\n\nLOG_LEVEL=INFO\n"
    assert env_edit(text, "LOG_LEVEL", None) == "# бот\nBOT_TOKEN=old\n\nBOT_TOKEN=dup\n"
    assert env_edit("", "A", "two words") == "A='two words'\n"
    assert env_edit("A=1", "B", "it's $HOME") == 'A=1\nB="it\'s $$HOME"\n'
    assert env_edit("A=1\n", "C", "") == "A=1\nC=\n"


def test_env_masks_secrets_and_audits_keys_only(client, fakes):
    env = run(client, "orcestr.env", {"server": "tgbots", "service": "summarizetgbot"})["result"]
    assert [(e["key"], e["value"]) for e in env["entries"]] == [("BOT_TOKEN", "•••• (5)"), ("LOG_LEVEL", "INFO")]
    assert env["missing"] == [{"key": "STATUS_FILE", "default": "data/status.json"}] and env["extra"] == ["OLD"]

    ref = {"server": "tgbots", "service": "summarizetgbot"}
    assert run(client, "orcestr.env_set", {**ref, "key": "BOT_TOKEN", "value": "s3cr3t-new"})["status"] == "done"
    run(client, "orcestr.env_unset", {**ref, "key": "LOG_LEVEL"})
    assert fakes[1].env == "# бот\nBOT_TOKEN=s3cr3t-new\n"
    run(client, "orcestr.apply", ref)
    assert fakes[1].actions[-1] == {"action": "compose.up", "target": "summarizetgbot"}

    log = run(client, "hub.audit")["result"]
    sets = [e["args"] for e in log if e["tool"] == "orcestr.env_set"]
    assert sets == [{**ref, "key": "BOT_TOKEN", "value": "•••"}]
    assert "s3cr3t-new" not in json.dumps(log, ensure_ascii=False)


def test_env_value_without_newlines(client):
    out = client.post("/api/tools/orcestr.env_set",
                      json={"server": "tgbots", "service": "summarizetgbot", "key": "A", "value": "x\nB=evil"})
    assert out.status_code == 422


def test_env_reveal_only_for_web(client):
    assert client.get("/api/orcestr/env/tgbots/summarizetgbot").json() == {"BOT_TOKEN": "t0ken", "LOG_LEVEL": "INFO"}
    assert [e["tool"] for e in run(client, "hub.audit")["result"]] == ["orcestr.env_reveal"]
    assert all("reveal" not in t["name"] for t in client.get("/api/tools").json())
