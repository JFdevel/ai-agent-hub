"""Сам хаб: подтверждения и журнал. Этими же инструментами пользуется веб."""

import asyncio
import json

from pydantic import BaseModel, Field

from ..config import Settings
from ..tools import Ctx, FeedItem, Gauge, Registry

LEVELS = ["critical", "warning", "info"]


def enabled(settings: Settings) -> bool:
    return True


class Confirmation(BaseModel):
    id: str
    tool: str
    args: dict
    actor: str
    created_at: float


class AuditEntry(BaseModel):
    id: int
    at: float
    actor: str
    tool: str
    args: dict
    status: str
    error: str | None


class Recent(BaseModel):
    limit: int = Field(50, ge=1, le=500, title="Сколько")


def register(reg: Registry) -> None:
    @reg.tool("hub.pending", "Ждут подтверждения", "read")
    async def pending(ctx: Ctx) -> list[Confirmation]:
        """Действия, которые предложили агент или другие клиенты и которые ждут решения владельца."""
        rows = await ctx.db.all(
            "SELECT id, tool, args, actor, created_at FROM confirmations WHERE status = 'pending' ORDER BY created_at"
        )
        return [Confirmation(**{**dict(r), "args": json.loads(r["args"])}) for r in rows]

    @reg.tool("hub.today", "Сегодня", "read")
    async def today(ctx: Ctx) -> list[FeedItem]:
        """Что требует внимания во всех проектах сейчас: тревоги, следующие действия, решения. Важное сверху."""
        sources = list(reg.feeds)
        results = await asyncio.gather(*(reg.feeds[s](ctx) for s in sources), return_exceptions=True)
        items: list[FeedItem] = []
        for source, res in zip(sources, results):
            if isinstance(res, BaseException):
                items.append(FeedItem(source=source, level="warning", title=f"{source} не отвечает", detail=str(res)))
            else:
                items.extend(res)
        # Внутри уровня — по времени: давние тревоги и ближайшие шаги первыми, без времени — в конце
        items.sort(key=lambda i: (LEVELS.index(i.level), i.at is None, i.at or 0))
        return items

    @reg.gauge("hub")
    async def gauges(ctx: Ctx) -> list[Gauge]:
        items = await today(ctx)
        waiting = await ctx.db.one("SELECT COUNT(*) AS n FROM confirmations WHERE status = 'pending'")
        return [
            Gauge(key="hub.attention", title="Тревог в «Сегодня»", value=sum(i.level != "info" for i in items),
                  better="down"),
            Gauge(key="hub.pending", title="Ждут подтверждения", value=waiting["n"], better="down"),
        ]

    @reg.tool("hub.audit", "Журнал", "read")
    async def audit(ctx: Ctx, args: Recent) -> list[AuditEntry]:
        """Последние вызовы инструментов: кто, что, с каким результатом. Новые сверху."""
        rows = await ctx.db.all("SELECT * FROM audit ORDER BY id DESC LIMIT ?", args.limit)
        return [AuditEntry(**{**dict(r), "args": json.loads(r["args"])}) for r in rows]
