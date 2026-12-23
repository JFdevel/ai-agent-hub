"""HTTP: вход, реестр инструментов, подтверждения и сборка веба."""

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, agent, auth, mcp, speech, telegram
from .auth import Me, current_user, get_db
from .config import Settings
from .db import DB
from .llm import LLM, LLMError
from .modules import build_registry, build_services, routers, sections, week
from .tools import OWNER, Ctx, Outcome, Registry, ToolInputError, ToolNotFound

log = logging.getLogger(__name__)

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
# Те же, что у newera (deploy/nginx/default.conf): только свои скрипты и стили, без фреймов
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(self), geolocation=()",
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
}


class ToolInfo(BaseModel):
    name: str
    title: str
    kind: str
    description: str
    input: dict[str, Any]


class AgentIn(BaseModel):
    messages: list[dict[str, Any]] = Field(max_length=200)


class AgentInfo(BaseModel):
    model: str


class Section(BaseModel):
    id: str
    title: str
    url: str | None = None


def create_app(settings: Settings, services: dict[str, Any] | None = None, llm: LLM | None = None) -> FastAPI:
    """services и llm — готовые клиенты (в тестах); иначе создаются из настроек."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.db = await DB.open(settings.db_path)
        if services is None:
            app.state.services.update(build_services(settings))
            if settings.llm:
                app.state.services["speech"] = speech.Cloud(settings.llm)
        if app.state.llm is None and settings.llm:
            app.state.llm = LLM(settings.llm)
        if app.state.llm is not None:
            # Модель без инструментов — для обзора недели (week.review_now)
            app.state.services.setdefault("llm", app.state.llm)
        if settings.owner_login and settings.owner_password:
            if await app.state.db.one("SELECT 1 FROM users") is None:
                await auth.set_owner(app.state.db, settings.owner_login, settings.owner_password)
                log.info("владелец %s создан из окружения", settings.owner_login)
        bot = None
        if settings.telegram and services is None:
            bot = telegram.Telegram(settings.telegram, app.state.registry, app.state.db, app.state.services, app.state.llm)
            bot.start()
        memory = None
        if services is None:
            memory = week.Memory(app.state.registry, app.state.db, app.state.services, settings,
                                 bot.send if bot else None)
            memory.start()
        yield
        if memory:
            await memory.close()
        if bot:
            await bot.close()
        # llm лежит и в services: закрываем каждого клиента один раз
        for client in {id(c): c for c in [*app.state.services.values(), app.state.llm]}.values():
            if hasattr(client, "close"):
                await client.close()
        await app.state.db.close()

    # Контракт наружу не отдаётся: он лежит в web/openapi.json (python -m hub openapi)
    app = FastAPI(title="hub", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.registry = build_registry(settings)
    app.state.services = dict(services or {})
    app.state.llm = llm

    @app.middleware("http")
    async def csrf(request: Request, call_next):
        # Cookie с SameSite=Strict + обязательный заголовок: чужой сайт не может отправить ни то, ни другое
        if request.method in UNSAFE and request.url.path.startswith("/api/") and request.headers.get("x-hub") != "1":
            return JSONResponse({"detail": "нужен заголовок X-Hub: 1"}, status_code=403)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    app.include_router(auth.router)
    app.include_router(speech.router)
    app.include_router(mcp.router)
    for router in routers(settings):
        app.include_router(router)

    def registry(request: Request) -> Registry:
        return request.app.state.registry

    def owner_ctx(request: Request, db: DB = Depends(get_db), _: Me = Depends(current_user)) -> Ctx:
        return Ctx(OWNER, db, request.app.state.services)

    @app.get("/api/modules", response_model=list[Section], tags=["tools"])
    async def list_modules(_: Me = Depends(current_user)) -> list[dict]:
        return sections(settings)

    @app.get("/api/tools", response_model=list[ToolInfo], tags=["tools"])
    async def list_tools(reg: Registry = Depends(registry), _: Me = Depends(current_user)) -> list[dict]:
        return [t.describe() for t in reg.list()]

    @app.post("/api/tools/{name}", response_model=Outcome, tags=["tools"])
    async def call_tool(
        name: str,
        args: dict[str, Any] | None = Body(None),
        reg: Registry = Depends(registry),
        ctx: Ctx = Depends(owner_ctx),
    ) -> Outcome:
        try:
            return await reg.run(name, args, ctx)
        except ToolNotFound:
            raise HTTPException(404) from None
        except ToolInputError as e:
            raise HTTPException(422, detail=e.errors) from None

    @app.post("/api/confirmations/{cid}/approve", response_model=Outcome, tags=["tools"])
    async def approve(cid: str, reg: Registry = Depends(registry), ctx: Ctx = Depends(owner_ctx)) -> Outcome:
        return await _decide(reg, cid, True, ctx)

    @app.post("/api/confirmations/{cid}/reject", response_model=Outcome, tags=["tools"])
    async def reject(cid: str, reg: Registry = Depends(registry), ctx: Ctx = Depends(owner_ctx)) -> Outcome:
        return await _decide(reg, cid, False, ctx)

    def get_llm(request: Request) -> LLM:
        if request.app.state.llm is None:
            raise HTTPException(404, "агент не настроен: нужен LLM_API_KEY")
        return request.app.state.llm

    @app.get("/api/agent", response_model=AgentInfo, tags=["agent"])
    async def agent_info(_: Me = Depends(current_user), model: LLM = Depends(get_llm)) -> dict:
        return {"model": model.model}

    @app.post("/api/agent", response_model=agent.Answer, tags=["agent"])
    async def ask(
        body: AgentIn,
        request: Request,
        # Сначала вход: чужому не сообщаем даже, настроен ли агент
        _: Me = Depends(current_user),
        model: LLM = Depends(get_llm),
        reg: Registry = Depends(registry),
        db: DB = Depends(get_db),
    ) -> agent.Answer:
        """Вопрос агенту. Он ходит с правами агента: запись — только через подтверждение владельца."""
        try:
            return await agent.ask(reg, model, Ctx(agent.AGENT, db, request.app.state.services), body.messages)
        except LLMError as e:
            raise HTTPException(502, str(e)) from None

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict:
        return {"ok": True, "version": __version__}

    if settings.web_dist and settings.web_dist.is_dir():
        _mount_web(app, settings.web_dist)
    return app


async def _decide(reg: Registry, cid: str, approve: bool, ctx: Ctx) -> Outcome:
    try:
        return await reg.decide(cid, approve, ctx)
    except ToolNotFound:
        raise HTTPException(404) from None


def _mount_web(app: FastAPI, dist) -> None:
    """Собранный React. Любой неизвестный путь вне /api отдаёт index.html — маршруты решает клиент."""
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")
    index = dist / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise HTTPException(404)
        file = (dist / path).resolve()
        if path and file.is_file() and file.is_relative_to(dist.resolve()):
            return FileResponse(file)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
