"""Неделя: память хаба. Раз в час модули отдают свои цифры (reg.gauge), хаб пишет их по дням: последний замер
дня — итог дня. Раз в неделю агент пишет по ним обзор — что сдвинулось, что стоит, куда ушли вечера; обзор
хранится здесь и приходит в Telegram.

Ночи Ночника и так лежат по дням (nights) — в историю они попадают оттуда, без замеров.
"""

import asyncio
import html
import json
import logging
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from datetime import time as clock
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field

from ..config import Settings
from ..db import DB
from ..llm import LLM, LLMError
from ..tools import Ctx, Registry
from . import night

log = logging.getLogger(__name__)

ID = "week"
TITLE = "Неделя"
SNAPSHOT = "week.snapshot"
SNAPSHOT_EVERY = 3600
CHECK_EVERY = 300
# Хаб лежал в час обзора: дольше суток спустя он уже не «итог недели» — ждём следующую
LATE = timedelta(days=1)
NIGHT_KEY = "night.evening"
MEMORY = "memory"

SYSTEM = """Ты пишешь владельцу недельный обзор его жизни по данным хаба: проекты, учёба, серверы, сон. \
По-русски, простым текстом без Markdown, 6–10 коротких строк.

Сначала одной строкой — главное за неделю. Потом: что сдвинулось к лучшему, что стоит или ухудшилось \
(с цифрами «было → стало»), куда уходят вечера. В конце — одно-два конкретных действия на следующую неделю, \
вытекающих из данных. Только факты из данных: нет цифры — не упоминай. Без похвалы и утешений."""


def enabled(settings: Settings) -> bool:
    return True


class Conf(BaseModel):
    tz: str = "Europe/Moscow"


def connect(settings: Settings) -> Conf:
    return Conf(tz=settings.tz)


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("HUB_TZ=%s — нет такого пояса, считаю по Москве", name)
        return ZoneInfo("Europe/Moscow")


class Point(BaseModel):
    date: str
    value: float


class Series(BaseModel):
    key: str
    title: str
    better: Literal["up", "down"] | None
    # per_day — за день (минуты ночи): неделя — среднее; иначе уровень (сколько долгов): неделя — последний
    per_day: bool = False
    points: list[Point]


class Change(BaseModel):
    key: str
    title: str
    better: Literal["up", "down"] | None
    now: float | None
    before: float | None
    low: float | None
    high: float | None
    verdict: Literal["better", "worse", "same"] | None


class Done(BaseModel):
    tool: str
    title: str
    count: int


class Week(BaseModel):
    start: str
    end: str
    # Цифры недели против прошлой: now — итог этой, before — прошлой
    changes: list[Change]
    nights: night.Summary | None
    # Что реально сделано через хаб (записи из журнала), чаще — выше
    done: list[Done]


class Review(BaseModel):
    week: str
    end: str
    text: str
    model: str | None
    created_at: float
    data: Week


class History(BaseModel):
    days: int = Field(28, ge=1, le=365, title="Дней")
    key: str | None = Field(None, max_length=100, title="Цифра")


class WeekRef(BaseModel):
    ago: int = Field(0, ge=0, le=52, title="Недель назад")


class Recent(BaseModel):
    limit: int = Field(4, ge=1, le=52, title="Сколько")


# --- замеры ---


async def snapshot(reg: Registry, ctx: Ctx, day: str) -> int:
    """Все цифры всех модулей на сейчас — в итог дня day. Возвращает, сколько записано."""
    sources = list(reg.gauges)
    results = await asyncio.gather(*(reg.gauges[s](ctx) for s in sources), return_exceptions=True)
    n = 0
    now = time.time()
    for source, res in zip(sources, results):
        if isinstance(res, BaseException):
            log.warning("замер %s: %r", source, res)
            continue
        for g in res:
            await ctx.db.conn.execute(
                "INSERT INTO daily (date, key, title, value, better, at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(date, key) DO UPDATE SET title = excluded.title, value = excluded.value, "
                "better = excluded.better, at = excluded.at",
                (day, g.key, g.title, g.value, g.better, now),
            )
            n += 1
    await ctx.db.conn.commit()
    return n


async def series(db: DB, start: str, end: str, key: str | None = None) -> list[Series]:
    rows = await db.all("SELECT date, key, title, value, better FROM daily WHERE date BETWEEN ? AND ? "
                        "ORDER BY key, date", start, end)
    out: dict[str, Series] = {}
    for r in rows:
        s = out.setdefault(r["key"], Series(key=r["key"], title=r["title"], better=r["better"], points=[]))
        s.title, s.better = r["title"], r["better"]
        s.points.append(Point(date=r["date"], value=r["value"]))
    nights = await db.all("SELECT date, evening_minutes FROM nights WHERE date BETWEEN ? AND ? ORDER BY date",
                          start, end)
    if nights:
        out[NIGHT_KEY] = Series(key=NIGHT_KEY, title="Минут в телефоне после отбоя", better="down", per_day=True,
                                points=[Point(date=n["date"], value=n["evening_minutes"]) for n in nights])
    return [s for k, s in sorted(out.items()) if key is None or k == key]


def _within(s: Series, start: str, end: str) -> list[float]:
    return [p.value for p in s.points if start <= p.date <= end]


def _total(s: Series, values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 1) if s.per_day else values[-1]


def _verdict(better: str | None, now: float | None, before: float | None) -> str | None:
    if better is None or now is None or before is None:
        return None
    if now == before:
        return "same"
    return "better" if (now > before) == (better == "up") else "worse"


async def week(reg: Registry, db: DB, end: date, tz: ZoneInfo) -> Week:
    start, prev_start, prev_end = end - timedelta(days=6), end - timedelta(days=13), end - timedelta(days=7)
    s_iso, e_iso = start.isoformat(), end.isoformat()
    changes = []
    for s in await series(db, prev_start.isoformat(), e_iso):
        this, prev = _within(s, s_iso, e_iso), _within(s, prev_start.isoformat(), prev_end.isoformat())
        now, before = _total(s, this), _total(s, prev)
        if now is None and before is None:
            continue
        changes.append(Change(key=s.key, title=s.title, better=s.better, now=now, before=before,
                              low=min(this) if this else None, high=max(this) if this else None,
                              verdict=_verdict(s.better, now, before)))

    nights = await night.between(db, s_iso, e_iso)

    since = datetime.combine(start, clock(), tzinfo=tz).timestamp()
    until = datetime.combine(end + timedelta(days=1), clock(), tzinfo=tz).timestamp()
    rows = await db.all("SELECT tool, COUNT(*) AS n FROM audit WHERE status = 'done' AND at >= ? AND at < ? "
                        "GROUP BY tool ORDER BY n DESC", since, until)
    done = []
    for r in rows:
        try:
            tool = reg.get(r["tool"])
        except LookupError:
            continue
        # Сам обзор — не дело недели
        if tool.kind == "write" and not tool.name.startswith(f"{ID}."):
            done.append(Done(tool=tool.name, title=tool.title, count=r["n"]))

    return Week(start=s_iso, end=e_iso, changes=changes, nights=night.summarize(nights) if nights else None,
                done=done[:15])


def _num(v: float | None) -> str:
    if v is None:
        return "—"
    return str(int(v)) if float(v).is_integer() else f"{v:.1f}"


def plain(w: Week) -> str:
    """Обзор без модели: только цифры."""
    mark = {"better": "✓", "worse": "✗", "same": "=", None: "·"}
    lines = [f"{mark[c.verdict]} {c.title}: {_num(c.before)} → {_num(c.now)}" for c in w.changes]
    if w.nights:
        lines.append(f"· Ночей в цель: {w.nights.met} из {w.nights.nights}")
    if w.done:
        lines.append("· Сделано: " + ", ".join(f"{d.title} ×{d.count}" for d in w.done[:5]))
    return "\n".join(lines) or "Данных за неделю нет."


async def write_review(reg: Registry, db: DB, llm: LLM | None, tz: ZoneInfo, end: date) -> Review | None:
    """Обзор недели, которая кончается end. Нечего обозревать — None. Повторный вызов переписывает обзор."""
    data = await week(reg, db, end, tz)
    if not data.changes and not data.done and data.nights is None:
        return None
    text, model = plain(data), None
    if llm is not None:
        try:
            msg = await llm.chat([
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": json.dumps(data.model_dump(mode="json"), ensure_ascii=False)},
            ], [])
            if msg.get("content"):
                text, model = msg["content"], llm.model
        except LLMError as e:
            log.warning("обзор недели без модели: %s", e)
    review = Review(week=data.start, end=data.end, text=text, model=model, created_at=time.time(), data=data)
    await db.run(
        "INSERT INTO reviews (week, text, data, model, created_at) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(week) DO UPDATE SET text = excluded.text, data = excluded.data, model = excluded.model, "
        "created_at = excluded.created_at",
        review.week, review.text, review.data.model_dump_json(), review.model, review.created_at,
    )
    return review


async def reviews(db: DB, limit: int) -> list[Review]:
    rows = await db.all("SELECT * FROM reviews ORDER BY week DESC LIMIT ?", limit)
    out = []
    for r in rows:
        data = Week.model_validate_json(r["data"])
        out.append(Review(week=r["week"], end=data.end, text=r["text"], model=r["model"], created_at=r["created_at"],
                          data=data))
    return out


def due(now: datetime, at: tuple[int, int]) -> date | None:
    """Последний назначенный обзор не позже now, если он был меньше суток назад, — день, которым кончается неделя."""
    weekday, minutes = at
    day = now.date() - timedelta(days=(now.weekday() - weekday) % 7)
    moment = datetime.combine(day, clock(minutes // 60, minutes % 60), tzinfo=now.tzinfo)
    if moment > now:
        moment -= timedelta(days=7)
    return moment.date() if now - moment < LATE else None


def render(r: Review, public_url: str | None = None) -> str:
    """Обзор для Telegram (HTML)."""
    a, b = date.fromisoformat(r.week), date.fromisoformat(r.end)
    link = f'\n<a href="{public_url}/week">↗</a>' if public_url else ""
    return f"<b>Неделя {a:%d.%m}–{b:%d.%m}</b>\n{html.escape(r.text)}{link}"


# --- инструменты ---


def _today(ctx: Ctx) -> date:
    conf = ctx.services.get(ID) or Conf()
    return datetime.now(zone(conf.tz)).date()


def register(reg: Registry) -> None:
    @reg.tool("week.history", "История", "read")
    async def history(ctx: Ctx, args: History) -> list[Series]:
        """Цифры проектов по дням (итог дня): долги по учёбе, проекты без шага, тревоги серверов, минуты после
        отбоя и другие. key — одна цифра (например, study.debts), без него — все."""
        end = _today(ctx)
        return await series(ctx.db, (end - timedelta(days=args.days - 1)).isoformat(), end.isoformat(), args.key)

    @reg.tool("week.overview", "Итоги недели", "read")
    async def overview(ctx: Ctx, args: WeekRef) -> Week:
        """Неделя против прошлой: каждая цифра «было → стало» и лучше ли это, ночи и что сделано через хаб.
        ago — сколько недель назад (0 — последние 7 дней)."""
        conf = ctx.services.get(ID) or Conf()
        return await week(reg, ctx.db, _today(ctx) - timedelta(days=7 * args.ago), zone(conf.tz))

    @reg.tool("week.reviews", "Обзоры недель", "read")
    async def recent(ctx: Ctx, args: Recent) -> list[Review]:
        """Написанные недельные обзоры, новые сверху."""
        return await reviews(ctx.db, args.limit)

    @reg.tool("week.review_now", "Написать обзор недели", "write")
    async def review_now(ctx: Ctx) -> Review:
        """Обзор последних 7 дней прямо сейчас (обычно он пишется сам раз в неделю). Переписывает обзор этой недели."""
        conf = ctx.services.get(ID) or Conf()
        r = await write_review(reg, ctx.db, ctx.services.get("llm"), zone(conf.tz), _today(ctx))
        if r is None:
            raise ValueError("за неделю нет данных: хаб ещё ничего не запомнил")
        return r


# --- расписание ---


class Memory:
    """Фон: раз в час замер, раз в неделю обзор (и сообщение в Telegram, если бот есть)."""

    def __init__(self, reg: Registry, db: DB, services: dict[str, Any], settings: Settings,
                 notify: Callable[[str], Awaitable[Any]] | None = None):
        self.reg, self.db, self.services, self.s, self.notify = reg, db, services, settings, notify
        self.tz = zone(settings.tz)
        self.task: asyncio.Task | None = None

    async def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now(self.tz)
        got = await self.db.get_state(SNAPSHOT)
        if got is None or now.timestamp() - got[1] >= SNAPSHOT_EVERY - 60:
            n = await snapshot(self.reg, Ctx(MEMORY, self.db, self.services), now.date().isoformat())
            await self.db.put_state(SNAPSHOT, {"date": now.date().isoformat(), "gauges": n})
        if self.s.review and (end := due(now, self.s.review)):
            start = (end - timedelta(days=6)).isoformat()
            if await self.db.one("SELECT 1 FROM reviews WHERE week = ?", start) is None:
                r = await write_review(self.reg, self.db, self.services.get("llm"), self.tz, end)
                if r and self.notify:
                    await self.notify(render(r, self.s.public_url))

    def start(self) -> None:
        self.task = asyncio.create_task(self._loop(), name="memory")

    async def close(self) -> None:
        if self.task:
            self.task.cancel()

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("память хаба")
            await asyncio.sleep(CHECK_EVERY)
