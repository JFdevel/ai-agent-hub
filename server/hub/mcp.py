"""MCP (streamable HTTP, только ответы JSON, без SSE): тот же реестр инструментов для Claude Code и других клиентов.

    claude mcp add --transport http hub https://hub.<домен>/mcp --header "Authorization: Bearer <токен>"

Клиент ходит от имени MCP: чтение — сразу, запись — подтверждение, которое ждёт владельца в хабе
(«Сегодня» или Telegram). Хаб хранит только sha256 токена (HUB_MCP_TOKEN_SHA256).
"""

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from . import __version__
from .agent import tool_name
from .tools import Ctx, Registry, ToolInputError, ToolNotFound, redact

ACTOR = "mcp"
VERSIONS = ["2025-06-18", "2025-03-26", "2024-11-05"]
MAX_TEXT = 60_000

INSTRUCTIONS = (
    "Хаб владельца: серверы и боты, проекты и идеи, учёба. Инструменты чтения выполняются сразу; "
    "инструменты записи не выполняются, а становятся предложением — владелец подтверждает их в хабе. "
    "Время в результатах — unix-секунды (UTC)."
)

router = APIRouter(include_in_schema=False)


def _authorized(request: Request) -> bool:
    expected = request.app.state.settings.mcp_token_sha256
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    return bool(expected and token) and hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), expected)


def _error(mid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def _result(mid: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def tools_list(reg: Registry) -> list[dict]:
    return [
        {
            "name": tool_name(t.name),
            "title": t.title,
            "description": t.description + (" Запись: ждёт подтверждения владельца." if t.kind == "write" else ""),
            "inputSchema": t.input.model_json_schema(),
            "annotations": {"title": t.title, "readOnlyHint": t.kind == "read"},
        }
        for t in reg.list()
    ]


async def _call(reg: Registry, ctx: Ctx, params: dict) -> dict:
    name = str(params.get("name", "")).replace("__", ".")
    args = params.get("arguments") or {}
    try:
        tool = reg.get(name)
        out = await reg.run(name, args, ctx)
    except ToolNotFound:
        return {"content": [{"type": "text", "text": f"нет инструмента {name}"}], "isError": True}
    except ToolInputError as e:
        return {"content": [{"type": "text", "text": "неверные аргументы: " + json.dumps(e.errors, ensure_ascii=False)}],
                "isError": True}
    if out.status == "pending":
        text = (f"Предложено: {tool.title} {json.dumps(redact(tool, args), ensure_ascii=False)}. "
                f"Ждёт подтверждения владельца в хабе (id {out.confirmation}).")
        return {"content": [{"type": "text", "text": text}], "isError": False}
    if out.status == "error":
        return {"content": [{"type": "text", "text": f"ошибка: {out.error}"}], "isError": True}
    text = json.dumps(out.result, ensure_ascii=False)
    if len(text) > MAX_TEXT:
        text = text[:MAX_TEXT] + "…"
    return {"content": [{"type": "text", "text": text}], "isError": False}


async def _one(request: Request, msg: Any) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "неверный запрос")
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:  # уведомление (notifications/initialized и т.п.): ответа нет
        return None
    reg: Registry = request.app.state.registry
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _result(mid, {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "hub", "title": "Хаб", "version": __version__},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(mid, {})
    if method == "tools/list":
        return _result(mid, {"tools": tools_list(reg)})
    if method == "tools/call":
        ctx = Ctx(ACTOR, request.app.state.db, request.app.state.services)
        return _result(mid, await _call(reg, ctx, params))
    return _error(mid, -32601, f"нет метода {method}")


@router.post("/mcp")
async def mcp(request: Request) -> Response:
    if not _authorized(request):
        return JSONResponse({"error": "нужен токен MCP"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(_error(None, -32700, "не JSON"), status_code=400)
    if isinstance(body, list):
        out = [r for r in [await _one(request, m) for m in body] if r is not None]
        return JSONResponse(out) if out else Response(status_code=202)
    reply = await _one(request, body)
    return JSONResponse(reply) if reply is not None else Response(status_code=202)


@router.get("/mcp")
async def mcp_stream() -> Response:
    # Серверных уведомлений у хаба нет — поток SSE не нужен
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_end() -> Response:
    return Response(status_code=405, headers={"Allow": "POST"})
