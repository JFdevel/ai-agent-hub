"""Ночник: Android-приложение против залипания в телефоне перед сном. Каждое утро телефон сам присылает
итоги последних закрытых ночей — сколько времени после отбоя, уложился ли в цель, стрик, приложения.

Привязка — QR из хаба: в нём адрес и токен телефона (хаб хранит только sha256). Новый QR — старый токен
больше не работает. Телефон ничего не отправляет, пока его не привязали.
"""

import hashlib
import hmac
import json
import secrets
import time
from datetime import date
from urllib.parse import urlencode

import segno
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from ..auth import get_db
from ..config import Settings
from ..db import DB
from ..tools import Ctx, FeedItem, Registry

ID = "night"
TITLE = "Ночник"
TOKEN = "night.token"


def enabled(settings: Settings) -> bool:
    return True


class Conf(BaseModel):
    public_url: str | None


def connect(settings: Settings) -> Conf:
    return Conf(public_url=settings.public_url)


class App(BaseModel):
    package: str = Field(max_length=200)
    category: str = Field("", max_length=40)
    evening_minutes: int = Field(ge=0)
    total_minutes: int = Field(ge=0)


class NightIn(BaseModel):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    total_minutes: int = Field(ge=0, le=1440)
    evening_minutes: int = Field(ge=0, le=1440)
    goal_minutes: int | None = Field(None, ge=0, le=1440)
    goal_met: bool
    streak: int = Field(ge=0)
    xp: int = Field(0, ge=0)
    freeze_used: bool = False
    apps: list[App] = Field(default_factory=list, max_length=50)


class Ingest(BaseModel):
    nights: list[NightIn] = Field(max_length=31)


class Night(NightIn):
    received_at: float


class Recent(BaseModel):
    days: int = Field(14, ge=1, le=365, title="Ночей")


class Weekday(BaseModel):
    day: str
    nights: int
    met: int
    evening_minutes: int


class TopApp(BaseModel):
    package: str
    evening_minutes: int


class Summary(BaseModel):
    nights: int
    met: int
    # Средние минуты после отбоя за ночь
    evening_minutes: int
    streak: int
    # По дням недели, с понедельника; день — вечер, когда ночь началась
    weekdays: list[Weekday]
    apps: list[TopApp]


class Month(BaseModel):
    days: int = Field(28, ge=1, le=365, title="Ночей")


class Pairing(BaseModel):
    # nochnik://hub?… — его открывает приложение; QR — то же самое картинкой
    link: str
    qr: str


class Status(BaseModel):
    paired: bool
    paired_at: float | None
    last_at: float | None


def _row(r) -> Night:
    return Night(**{**dict(r), "goal_met": bool(r["goal_met"]), "freeze_used": bool(r["freeze_used"]),
                    "apps": json.loads(r["apps"])})


async def recent(db: DB, days: int) -> list[Night]:
    rows = await db.all("SELECT * FROM nights ORDER BY date DESC LIMIT ?", days)
    return [_row(r) for r in rows]


async def between(db: DB, start: str, end: str) -> list[Night]:
    """Ночи с вечерами от start до end включительно, новые сверху."""
    rows = await db.all("SELECT * FROM nights WHERE date BETWEEN ? AND ? ORDER BY date DESC", start, end)
    return [_row(r) for r in rows]


DAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def summarize(nights: list[Night]) -> Summary:
    by_day: dict[int, list[Night]] = {}
    apps: dict[str, int] = {}
    for n in nights:
        by_day.setdefault(date.fromisoformat(n.date).weekday(), []).append(n)
        for a in n.apps:
            apps[a.package] = apps.get(a.package, 0) + a.evening_minutes

    def avg(rows: list[Night]) -> int:
        return round(sum(n.evening_minutes for n in rows) / len(rows)) if rows else 0

    return Summary(
        nights=len(nights), met=sum(n.goal_met for n in nights), evening_minutes=avg(nights),
        streak=nights[0].streak if nights else 0,
        weekdays=[Weekday(day=DAYS[d], nights=len(rows), met=sum(n.goal_met for n in rows), evening_minutes=avg(rows))
                  for d, rows in sorted(by_day.items())],
        apps=[TopApp(package=p, evening_minutes=m) for p, m in sorted(apps.items(), key=lambda x: -x[1])[:5] if m],
    )


def register(reg: Registry) -> None:
    @reg.tool("night.nights", "Ночи", "read")
    async def nights(ctx: Ctx, args: Recent) -> list[Night]:
        """Итоги ночей из Ночника, новые сверху: минуты после отбоя (evening) и за сутки, цель и уложился ли, стрик,
        приложения вечером. Ночь — дата вечера, когда она началась."""
        return await recent(ctx.db, args.days)

    @reg.tool("night.summary", "Ночи: итог", "read")
    async def summary(ctx: Ctx, args: Month) -> Summary:
        """Итог за последние ночи: сколько из них в цель, средние минуты после отбоя, по дням недели (в какие
        вечера цель срывается) и приложения, на которые ушло больше всего вечернего времени."""
        return summarize(await recent(ctx.db, args.days))

    @reg.tool("night.status", "Ночник: привязка", "read")
    async def status(ctx: Ctx) -> Status:
        """Привязан ли телефон и когда он последний раз присылал итоги."""
        token = await ctx.db.get_state(TOKEN)
        last = await ctx.db.one("SELECT MAX(received_at) AS at FROM nights")
        return Status(paired=token is not None, paired_at=token[1] if token else None, last_at=last["at"] if last else None)

    @reg.tool("night.pair", "Привязать телефон", "write")
    async def pair(ctx: Ctx) -> Pairing:
        """Новый токен телефона и QR со ссылкой для приложения. Прежний телефон после этого отправлять не сможет."""
        base = ctx.services[ID].public_url
        if not base:
            raise ValueError("нужен HUB_PUBLIC_URL: телефону нужен адрес хаба")
        token = secrets.token_urlsafe(32)
        await ctx.db.put_state(TOKEN, hashlib.sha256(token.encode()).hexdigest())
        link = "nochnik://hub?" + urlencode({"url": base, "token": token})
        return Pairing(link=link, qr=segno.make(link, error="m").svg_data_uri(scale=6, border=2))

    @reg.feed(ID)
    async def feed(ctx: Ctx) -> list[FeedItem]:
        last = await recent(ctx.db, 1)
        # Только свежая ночь и только когда не уложился: остальное — в разделе
        if not last or last[0].goal_met or time.time() - last[0].received_at > 36 * 3600:
            return []
        n = last[0]
        goal = f", цель {n.goal_minutes}" if n.goal_minutes is not None else ""
        return [FeedItem(source=ID, level="info", title=f"Ночь: {n.evening_minutes} мин в телефоне после отбоя{goal}",
                         detail=", ".join(a.package.rsplit(".", 1)[-1] for a in n.apps[:3]), at=n.received_at,
                         href="/night")]


async def phone_auth(request: Request, authorization: str = Header(""), db: DB = Depends(get_db)) -> None:
    stored = await db.get_state(TOKEN)
    token = authorization.removeprefix("Bearer ").strip()
    if not stored or not token or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), stored[0]):
        raise HTTPException(401, "нужен токен телефона")


router = APIRouter(prefix="/api/ingest", include_in_schema=False)


@router.post("/night", dependencies=[Depends(phone_auth)])
async def ingest(body: Ingest, db: DB = Depends(get_db)) -> dict:
    """Повторная отправка той же ночи перезаписывает её: телефон шлёт последнюю неделю каждый раз."""
    now = time.time()
    for n in body.nights:
        await db.run(
            "INSERT INTO nights (date, total_minutes, evening_minutes, goal_minutes, goal_met, streak, xp, freeze_used, "
            "apps, received_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(date) DO UPDATE SET "
            "total_minutes = excluded.total_minutes, evening_minutes = excluded.evening_minutes, "
            "goal_minutes = excluded.goal_minutes, goal_met = excluded.goal_met, streak = excluded.streak, "
            "xp = excluded.xp, freeze_used = excluded.freeze_used, apps = excluded.apps, received_at = excluded.received_at",
            n.date, n.total_minutes, n.evening_minutes, n.goal_minutes, int(n.goal_met), n.streak, n.xp,
            int(n.freeze_used), json.dumps([a.model_dump() for a in n.apps], ensure_ascii=False), now,
        )
    return {"saved": len(body.nights)}
