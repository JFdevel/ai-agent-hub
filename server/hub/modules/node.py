"""Узел на ПК (node/hubnode.py): сам ходит в хаб по токену. Забирает свежие снимки баз (копия вне сервера)
и выполняет вызовы хаба — то, что живёт только на ПК (mgtu, позже whisper и Ollama).

Портов на ПК не открываем: узел только спрашивает. Вызов ждёт в очереди, узел забирает его long-poll'ом
и присылает ответ. Хаб хранит лишь sha256 токена и последний отчёт узла.
"""

import asyncio
import hashlib
import hmac
import time
import uuid
from pathlib import PurePosixPath
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import get_db
from ..clients import Orcestr, ServiceError
from ..config import Settings
from ..db import DB
from ..tools import Ctx, FeedItem, Registry
from . import orcestr

ID = "node"
ACTOR = "node"
REPORT = "node.report"
# Узел синхронизируется раз в час; сутки без отчёта — копия вне сервера устаревает
STALE = 26 * 3600


# Узел ждёт вызовов по 25 с и сразу спрашивает снова: дольше 40 с тишины — его нет
POLL = 25
OFFLINE_AFTER = 40


def enabled(settings: Settings) -> bool:
    return settings.node_token_sha256 is not None


class Broker:
    """Очередь вызовов к узлу. Живёт в памяти процесса хаба: перезапуск хаба — вызовы в полёте теряются."""

    def __init__(self) -> None:
        self.queue: list[dict[str, Any]] = []
        self.futures: dict[str, asyncio.Future] = {}
        self.ready = asyncio.Event()
        self.seen_at = 0.0
        self.polling = 0

    @property
    def online(self) -> bool:
        return self.polling > 0 or time.time() - self.seen_at < OFFLINE_AFTER

    async def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 60) -> Any:
        if not self.online:
            raise ServiceError("узел на ПК не в сети")
        cid = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self.futures[cid] = fut
        self.queue.append({"id": cid, "method": method, "params": params or {}, "timeout": timeout})
        self.ready.set()
        try:
            return await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            raise ServiceError(f"узел не ответил за {int(timeout)} с") from None
        finally:
            self.futures.pop(cid, None)
            self.queue = [c for c in self.queue if c["id"] != cid]

    async def take(self, wait: float) -> list[dict[str, Any]]:
        self.polling += 1
        try:
            if not self.queue:
                self.ready.clear()
                try:
                    await asyncio.wait_for(self.ready.wait(), wait)
                except TimeoutError:
                    pass
            calls, self.queue = self.queue, []
            return calls
        finally:
            self.polling -= 1
            self.seen_at = time.time()

    def resolve(self, cid: str, result: Any = None, error: str | None = None) -> bool:
        fut = self.futures.get(cid)
        if fut is None or fut.done():
            return False
        if error is not None:
            fut.set_exception(ServiceError(error))
        else:
            fut.set_result(result)
        return True

    async def close(self) -> None:
        for fut in self.futures.values():
            fut.cancel()


def connect(settings: Settings) -> Broker:
    return Broker()


def broker(ctx: Ctx) -> Broker:
    return ctx.services[ID]


class Copy(BaseModel):
    server: str
    job: str
    file: str
    size: int
    at: float


class Report(BaseModel):
    version: str = Field(max_length=40)
    host: str = Field(max_length=100)
    free: int | None = None
    copies: list[Copy] = Field(max_length=500)
    errors: list[str] = Field(default_factory=list, max_length=50)


class Snapshot(BaseModel):
    run: int
    server: str
    job: str
    kind: str
    file: str
    size: int | None
    at: float


class Status(BaseModel):
    seen_at: float | None
    # Отчитывался о копиях за последние сутки
    online: bool
    # Прямо сейчас ждёт вызовов хаба (hubnode.py run)
    live: bool
    host: str | None
    free: int | None
    copies: list[Copy]
    errors: list[str]


async def status(ctx: Ctx) -> Status:
    live = broker(ctx).online
    got = await ctx.db.get_state(REPORT)
    if not got:
        return Status(seen_at=None, online=False, live=live, host=None, free=None, copies=[], errors=[])
    report, at = Report(**got[0]), got[1]
    return Status(seen_at=at, online=time.time() - at < STALE, live=live, host=report.host, free=report.free,
                  copies=report.copies, errors=report.errors)


def register(reg: Registry) -> None:
    @reg.tool("node.status", "Узел на ПК", "read")
    async def node_status(ctx: Ctx) -> Status:
        """Узел на ПК: в сети ли он, когда отчитывался, какие снимки баз у него лежат и ошибки синхронизации."""
        return await status(ctx)

    @reg.feed(ID)
    async def feed(ctx: Ctx) -> list[FeedItem]:
        s = await status(ctx)
        if s.seen_at is None:
            return []
        if not s.online:
            return [FeedItem(source=ID, level="warning", title="Узел на ПК давно не выходил на связь",
                             detail="копии бэкапов вне сервера не обновляются", at=s.seen_at, href="/orcestr")]
        return [FeedItem(source=ID, level="warning", title="Узел на ПК: ошибка копирования", detail=e,
                         at=s.seen_at, href="/orcestr") for e in s.errors[:3]]


def node_auth(request: Request, authorization: str = Header("")) -> None:
    expected = request.app.state.settings.node_token_sha256
    token = authorization.removeprefix("Bearer ").strip()
    if not token or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), expected):
        raise HTTPException(401, "нужен токен узла")


# Не для веба и не для агента: это API самого узла
router = APIRouter(prefix="/api/node", dependencies=[Depends(node_auth)], include_in_schema=False)


def _orcestr(request: Request) -> Orcestr:
    orc = request.app.state.services.get(orcestr.ID)
    if orc is None:
        raise HTTPException(404, "в хабе нет orcestr — снимков нет")
    return orc


@router.get("/backups")
async def snapshots(request: Request) -> list[Snapshot]:
    """Последний удачный снимок каждой базы. Зеркала каталогов orcestr не отдаёт — их здесь нет."""
    try:
        jobs = (await _orcestr(request).get("/api/backups"))["jobs"]
    except ServiceError as e:
        raise HTTPException(502, str(e)) from None
    out = []
    for j in jobs:
        ok = j.get("last_ok") or {}
        if j["kind"] in ("sqlite", "postgres") and ok.get("id") and ok.get("path"):
            out.append(Snapshot(run=ok["id"], server=j["server"], job=j["id"], kind=j["kind"],
                                file=PurePosixPath(ok["path"]).name, size=ok.get("size"), at=ok["ts"]))
    return out


@router.get("/backups/{run_id}")
async def download(run_id: int, request: Request, db: DB = Depends(get_db)):
    try:
        upstream = await _orcestr(request).stream(f"/api/backups/{run_id}/download")
    except ServiceError as e:
        raise HTTPException(502, str(e)) from None
    await db.audit(ACTOR, "orcestr.download", {"run": run_id}, "done")
    headers = {k: v for k, v in upstream.headers.items() if k in ("content-type", "content-length", "content-disposition")}

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(body(), headers=headers)


@router.post("/report")
async def report(body: Report, db: DB = Depends(get_db)) -> dict:
    await db.put_state(REPORT, body.model_dump())
    return {"ok": True}


class Call(BaseModel):
    id: str
    method: str
    params: dict[str, Any]
    timeout: float


class Answer(BaseModel):
    result: Any = None
    error: str | None = Field(None, max_length=4000)


@router.get("/calls")
async def calls(request: Request, wait: float = POLL) -> list[Call]:
    """Long-poll: отдаёт накопившиеся вызовы сразу или ждёт до wait секунд."""
    return [Call(**c) for c in await request.app.state.services[ID].take(min(max(wait, 0), POLL))]


@router.post("/calls/{cid}")
async def answer(cid: str, body: Answer, request: Request) -> dict:
    # Ответ на вызов, которого уже никто не ждёт (истёк таймаут), просто отбрасываем
    return {"ok": request.app.state.services[ID].resolve(cid, body.result, body.error)}
