"""Учёба: трекер долгов МГТУ. Живёт на ПК (Desktop/mgtu, его база и вход в LMS) — хаб ходит туда через узел."""

import datetime as dt
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..config import Settings
from ..tools import Ctx, FeedItem, Gauge, Registry
from . import node

ID = "study"
TITLE = "Учёба"
# «Сегодня» опрашивается часто, а за ответом mgtu сходит в расписание — держим его пару минут
CACHE = 120
_cache: dict[str, Any] = {}


def enabled(settings: Settings) -> bool:
    return node.enabled(settings)


class Action(BaseModel):
    code: str
    label: str


class Item(BaseModel):
    id: str
    kind: Literal["debt", "task"]
    discipline: str
    teacher: str | None
    status: str
    status_name: str
    my_deadline: str | None
    task_text: str
    task_link: str
    notes: str
    form: str
    semester: str
    in_lms: bool
    last_contact: str | None
    # Что можно сделать в этом статусе: коды для study.act
    actions: list[Action]


class Event(BaseModel):
    at: str
    text: str


class Teacher(BaseModel):
    name: str
    email: str
    contacts: str
    url: str


class ItemDetail(Item):
    events: list[Event]
    teachers: list[Teacher]


class VisitItem(BaseModel):
    id: str
    discipline: str
    why: str
    urgent: bool


class Day(BaseModel):
    date: str
    start: str
    end: str
    room: str
    hint: str


class Visit(BaseModel):
    teacher: str
    email: str
    message_url: str
    contacts: str
    error: str
    urgent: bool
    items: list[VisitItem]
    days: list[Day]


class Today(BaseModel):
    # К кому идти: срочные сверху, потом — кого можно поймать раньше
    visits: list[Visit]
    working: list[Item]
    synced: str | None


class Items(BaseModel):
    closed: bool = Field(False, title="С закрытыми")


class ItemRef(BaseModel):
    id: str = Field(max_length=100, title="Задание")


class Act(ItemRef):
    action: Literal["wrote", "missed", "got_task", "done", "submitted", "reopen", "accepted"] = Field(title="Действие")
    note: str = Field("", max_length=500, title="Заметка")


class NewTask(BaseModel):
    discipline: str = Field(min_length=1, max_length=200, title="Предмет")
    teacher: str = Field(min_length=1, max_length=200, title="Преподаватель")
    task_text: str = Field("", max_length=2000, title="Задание")
    my_deadline: dt.date | None = Field(None, title="Срок")
    task_link: str = Field("", max_length=500, title="Ссылка")


async def _mgtu(ctx: Ctx, method: str, params: dict | None = None, timeout: float = 60) -> Any:
    return await node.broker(ctx).call(f"mgtu.{method}", params, timeout)


async def _today(ctx: Ctx) -> Today:
    hit = _cache.get("today")
    if hit and time.time() - hit[0] < CACHE:
        return hit[1]
    today = Today(**await _mgtu(ctx, "today", timeout=90))
    _cache["today"] = (time.time(), today)
    return today


async def _write(ctx: Ctx, method: str, params: dict, timeout: float = 60) -> Any:
    _cache.clear()
    return await _mgtu(ctx, method, params, timeout)


def register(reg: Registry) -> None:
    @reg.tool("study.today", "Учёба сегодня", "read")
    async def today(ctx: Ctx) -> Today:
        """К каким преподавателям идти (зачем, срочно ли, ближайшие дни с парами: когда и где ловить) и что в работе."""
        return await _today(ctx)

    @reg.tool("study.items", "Долги и задания", "read")
    async def items(ctx: Ctx, args: Items) -> list[Item]:
        """Долги из LMS и текущие задания со статусом, сроком и тем, что можно сделать дальше."""
        return [Item(**i) for i in await _mgtu(ctx, "items", args.model_dump())]

    @reg.tool("study.item", "Долг или задание", "read")
    async def item(ctx: Ctx, args: ItemRef) -> ItemDetail:
        """Одно задание: история (писал, ходил, сдал), преподаватели с почтой и контактами."""
        return ItemDetail(**await _mgtu(ctx, "item", args.model_dump()))

    @reg.tool("study.act", "Отметить по заданию", "write")
    async def act(ctx: Ctx, args: Act) -> ItemDetail:
        """Сдвинуть статус и записать в историю: wrote — написал, missed — ходил, не застал, got_task — получил задание,
        done — сделал, submitted — сдал, accepted — зачтено, reopen — вернуть в работу. Допустимые — в actions задания."""
        return ItemDetail(**await _write(ctx, "act", args.model_dump()))

    @reg.tool("study.add", "Новое задание", "write")
    async def add(ctx: Ctx, args: NewTask) -> ItemDetail:
        """Завести текущее задание (не долг из LMS). Преподаватель — «Фамилия И.О.» или полное ФИО: расписание найдётся само."""
        params = args.model_dump()
        params["my_deadline"] = args.my_deadline.isoformat() if args.my_deadline else None
        return ItemDetail(**await _write(ctx, "add", params))

    @reg.tool("study.sync", "Синхронизировать с LMS", "write")
    async def sync(ctx: Ctx) -> dict:
        """Подтянуть долги из LMS и расписания. Если сессия LMS истекла — на ПК откроется окно входа, войти нужно самому."""
        return await _write(ctx, "sync", {}, timeout=900)

    @reg.gauge(ID)
    async def gauges(ctx: Ctx) -> list[Gauge]:
        # ПК выключен — цифр за этот час нет: в истории останется прошлый замер дня
        if not node.broker(ctx).online:
            return []
        open_ = [Item(**i) for i in await _mgtu(ctx, "items", {"closed": False})]
        visits = (await _today(ctx)).visits
        return [
            Gauge(key="study.debts", title="Долгов по учёбе", value=sum(i.kind == "debt" for i in open_), better="down"),
            Gauge(key="study.tasks", title="Заданий в работе", value=sum(i.kind == "task" for i in open_)),
            Gauge(key="study.urgent", title="Срочно к преподавателю", value=sum(v.urgent for v in visits), better="down"),
        ]

    @reg.feed(ID)
    async def feed(ctx: Ctx) -> list[FeedItem]:
        # ПК выключен — это не новость для «Сегодня»: о долгом молчании узла скажет его собственная строка
        if not node.broker(ctx).online:
            return []
        out = []
        for v in (await _today(ctx)).visits:
            if not v.urgent:
                continue
            when = v.days[0] if v.days else None
            out.append(FeedItem(
                source=ID, level="warning",
                title=f"{v.teacher}: " + ", ".join(i.discipline for i in v.items if i.urgent),
                detail=" · ".join(filter(None, [
                    "; ".join(i.why for i in v.items if i.urgent),
                    when and f"{_day(when.date)} {when.start}, {when.room}",
                    v.error,
                ])),
                href="/study",
            ))
        return out


WEEKDAYS = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]


def _day(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    if d == dt.date.today():
        return "сегодня"
    if d == dt.date.today() + dt.timedelta(days=1):
        return "завтра"
    return f"{WEEKDAYS[d.weekday()]} {d:%d.%m}"
