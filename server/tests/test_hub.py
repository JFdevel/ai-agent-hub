import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from hub import security
from hub.app import create_app
from hub.config import Settings
from hub.tools import Ctx

PASSWORD = "correct horse battery"


class Note(BaseModel):
    text: str


@pytest.fixture
def app(tmp_path: Path):
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD,
    )
    app = create_app(settings)
    notes: list[str] = []
    app.state.services["notes"] = notes

    @app.state.registry.tool("test.note", "Заметка", "write")
    async def note(ctx: Ctx, args: Note) -> dict:
        """Добавить заметку."""
        ctx.services["notes"].append(args.text)
        return {"count": len(ctx.services["notes"])}

    return app


@pytest.fixture
def client(app):
    with TestClient(app, headers={"X-Hub": "1"}) as c:
        yield c


def login(c: TestClient, code: str = "") -> None:
    r = c.post("/api/login", json={"login": "me", "password": PASSWORD, "code": code})
    assert r.status_code == 200, r.text


def test_needs_login(client):
    assert client.get("/api/tools").status_code == 401
    assert client.post("/api/login", json={"login": "me", "password": "wrong"}).status_code == 401


def test_csrf_header_required(client):
    r = client.post("/api/login", json={"login": "me", "password": PASSWORD}, headers={"X-Hub": ""})
    assert r.status_code == 403


def test_security_headers_and_no_public_contract(client):
    r = client.get("/api/tools")
    assert r.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert client.get("/openapi.json").status_code == 404


def test_tools_described_from_one_definition(client):
    login(client)
    tools = {t["name"]: t for t in client.get("/api/tools").json()}
    assert tools["test.note"]["kind"] == "write"
    assert tools["test.note"]["description"] == "Добавить заметку."
    assert tools["test.note"]["input"]["required"] == ["text"]
    assert {"hub.pending", "hub.audit"} <= tools.keys()


def test_owner_write_runs_immediately(client, app):
    login(client)
    r = client.post("/api/tools/test.note", json={"text": "a"}).json()
    assert r == {"status": "done", "result": {"count": 1}, "confirmation": None, "error": None}
    assert app.state.services["notes"] == ["a"]


def test_bad_args_and_unknown_tool(client):
    login(client)
    assert client.post("/api/tools/test.note", json={}).status_code == 422
    assert client.post("/api/tools/nope", json={}).status_code == 404


def test_agent_write_waits_for_owner(client, app):
    login(client)
    reg, db = app.state.registry, app.state.db
    out = client.portal.call(reg.run, "test.note", {"text": "from agent"}, Ctx("agent", db, app.state.services))
    assert out.status == "pending"
    assert app.state.services["notes"] == []

    pending = client.post("/api/tools/hub.pending").json()["result"]
    assert [p["id"] for p in pending] == [out.confirmation]
    assert pending[0]["actor"] == "agent"

    r = client.post(f"/api/confirmations/{out.confirmation}/approve").json()
    assert r["status"] == "done"
    assert app.state.services["notes"] == ["from agent"]
    # Второй раз то же подтверждение не выполнить
    assert client.post(f"/api/confirmations/{out.confirmation}/approve").status_code == 404

    log = client.post("/api/tools/hub.audit", json={"limit": 10}).json()["result"]
    assert [(e["actor"], e["status"]) for e in log] == [("agent", "done"), ("agent", "pending")]


def test_reject(client, app):
    login(client)
    out = client.portal.call(
        app.state.registry.run, "test.note", {"text": "x"}, Ctx("mcp", app.state.db, app.state.services)
    )
    assert client.post(f"/api/confirmations/{out.confirmation}/reject").json()["status"] == "done"
    assert app.state.services["notes"] == []
    assert client.post("/api/tools/hub.pending").json()["result"] == []


def test_owner_reads_not_audited(client):
    login(client)
    client.post("/api/tools/hub.pending")
    assert client.post("/api/tools/hub.audit").json()["result"] == []


def test_totp(client, app):
    secret = security.new_totp_secret()
    client.portal.call(app.state.db.run, "UPDATE users SET totp_secret = ?", secret)
    assert client.post("/api/login", json={"login": "me", "password": PASSWORD, "code": "000000"}).status_code == 401
    login(client, security._totp_at(secret, int(__import__("time").time() // 30)))
    assert client.get("/api/me").json() == {"login": "me", "totp": True}


def test_logout(client):
    login(client)
    assert client.post("/api/logout").status_code == 204
    assert client.get("/api/me").status_code == 401


def test_openapi_contract_is_current(app):
    """web/openapi.json генерируется командой `python -m hub openapi ../web/openapi.json`."""
    committed = Path(__file__).parents[2] / "web" / "openapi.json"
    assert json.loads(committed.read_text(encoding="utf-8")) == app.openapi()


def test_forward_auth_check(tmp_path: Path):
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, cookie_domain="example.test", public_url="https://hub.example.test",
    )
    with TestClient(create_app(settings), headers={"X-Hub": "1"}, base_url="http://hub.example.test") as c:
        caddy = {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "example.test", "X-Forwarded-Uri": "/board?x=1"}
        r = c.get("/api/auth/check", headers=caddy, follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "https://hub.example.test/?next=https%3A%2F%2Fexample.test%2Fboard%3Fx%3D1"

        r = c.post("/api/login", json={"login": "me", "password": PASSWORD})
        assert "Domain=example.test" in r.headers["set-cookie"]
        assert c.get("/api/auth/check", headers=caddy).status_code == 204


def test_forward_auth_without_public_url(client):
    assert client.get("/api/auth/check", follow_redirects=False).status_code == 401
