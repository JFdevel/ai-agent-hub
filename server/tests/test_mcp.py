"""MCP: JSON-RPC поверх POST /mcp, тот же реестр. Запись от MCP — подтверждение, не действие."""

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.config import Settings
from test_modules import PASSWORD

TOKEN = "mcp-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(tmp_path: Path):
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False, owner_login="me",
        owner_password=PASSWORD, mcp_token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(),
    )
    with TestClient(create_app(settings, services={})) as c:
        yield c


def rpc(c: TestClient, method: str, params: dict | None = None, mid: int | None = 1, headers=AUTH):
    body = {"jsonrpc": "2.0", "method": method, **({"params": params} if params else {}), **({"id": mid} if mid else {})}
    return c.post("/mcp", json=body, headers=headers)


def test_needs_token(client: TestClient):
    assert rpc(client, "tools/list", headers={}).status_code == 401
    assert rpc(client, "tools/list", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/mcp").status_code == 405


def test_handshake_and_list(client: TestClient):
    init = rpc(client, "initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init.json()["result"]["protocolVersion"] == "2025-03-26"
    assert init.json()["result"]["capabilities"] == {"tools": {"listChanged": False}}
    assert rpc(client, "notifications/initialized", mid=None).status_code == 202
    tools = {t["name"]: t for t in rpc(client, "tools/list").json()["result"]["tools"]}
    assert tools["hub__today"]["annotations"]["readOnlyHint"] is True
    assert "inputSchema" in tools["hub__audit"]
    assert rpc(client, "nope").json()["error"]["code"] == -32601


def test_reads_run_and_go_to_audit(client: TestClient):
    out = rpc(client, "tools/call", {"name": "hub__pending", "arguments": {}}).json()["result"]
    assert out == {"content": [{"type": "text", "text": "[]"}], "isError": False}
    bad = rpc(client, "tools/call", {"name": "hub__audit", "arguments": {"limit": 0}}).json()["result"]
    assert bad["isError"] is True and "неверные аргументы" in bad["content"][0]["text"]
    missing = rpc(client, "tools/call", {"name": "x__y"}).json()["result"]
    assert missing["isError"] is True


def test_batch(client: TestClient):
    r = client.post("/mcp", headers=AUTH, json=[
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ])
    assert [m["id"] for m in r.json()] == [1, 2]
    assert client.post("/mcp", headers=AUTH, content=b"{").status_code == 400


def test_writes_become_confirmations(client: TestClient):
    done: list = []

    @client.app.state.registry.tool("test.poke", "Ткнуть", "write")
    async def poke(ctx) -> dict:
        done.append(ctx.actor)
        return {"ok": True}

    out = rpc(client, "tools/call", {"name": "test__poke", "arguments": {}}).json()["result"]
    assert out["isError"] is False and "Ждёт подтверждения" in out["content"][0]["text"] and done == []
    client.headers["X-Hub"] = "1"
    assert client.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200
    (pending,) = client.post("/api/tools/hub.pending", json={}).json()["result"]
    assert (pending["tool"], pending["actor"]) == ("test.poke", "mcp")
    assert client.post(f"/api/confirmations/{pending['id']}/approve").json()["status"] == "done"
    assert done == ["mcp"]
