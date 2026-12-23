"""newera: идеи и проекты целиком — ворота, шаги, ожидания, расходы, продление, обзор, настройки.

Правила (ворота, слоты, бюджет, дедлайны) остаются в newera — хаб только просит и пересказывает отказ.
Короткие списки (newera.projects, newera.ideas) — в полях хаба; всё остальное — как отдаёт newera (camelCase).
"""

import asyncio
import datetime as dt
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from ..clients import Newera
from ..config import Settings
from ..tools import Ctx, FeedItem, Gauge, Registry

ID = "newera"
TITLE = "Проекты"
OPEN = ["active", "ready_to_resume", "blocked", "queued"]


def enabled(settings: Settings) -> bool:
    return settings.newera is not None


def connect(settings: Settings) -> Newera:
    r = settings.newera
    return Newera(r.url, r.login, r.password)


class Project(BaseModel):
    id: str
    title: str
    status: str
    next_action: str
    next_action_at: str | None
    due_date: str
    steps: str


class Idea(BaseModel):
    id: str
    title: str
    note: str
    status: str
    ready: bool
    created_at: str
    cooldown_until: str | None = None


class NewIdea(BaseModel):
    title: str = Field(min_length=1, max_length=200, title="Идея")
    note: str = Field("", max_length=5000, title="Заметка")


class ProjectRef(BaseModel):
    project_id: str = Field(title="Проект")


class NextAction(BaseModel):
    project_id: str = Field(title="Проект")
    text: str = Field(max_length=500, title="Следующий шаг")
    at: datetime | None = Field(None, title="Когда")


class Projects(BaseModel):
    all: bool = Field(False, title="С паузой и завершёнными")


class Ideas(BaseModel):
    all: bool = Field(False, title="С выброшенными и ставшими проектами")


class IdeaEdit(BaseModel):
    idea_id: str = Field(title="Идея")
    title: str | None = Field(None, min_length=1, max_length=200, title="Идея")
    note: str | None = Field(None, max_length=5000, title="Заметка")
    status: Literal["inbox", "parked", "discarded"] | None = Field(None, title="Куда")


class StepNew(BaseModel):
    title: str = Field(min_length=1, max_length=200, title="Шаг")
    optional: bool = Field(False, title="Можно урезать")


class Need(BaseModel):
    kind: Literal["delivery", "venue", "meeting", "other"] = Field("other", title="Чего ждём")
    description: str = Field(min_length=1, max_length=500, title="Описание")
    expected_date: dt.date = Field(title="Когда ждать")
    cost: int = Field(0, ge=0, title="Уже оплачено, ₽")


class Promote(BaseModel):
    idea_id: str = Field(title="Идея")
    definition_of_done: str = Field(min_length=1, max_length=2000, title="Что будет готово в конце")
    due_date: dt.date = Field(title="Срок")
    hours_per_week: int = Field(ge=1, le=168, title="Часов в неделю")
    money_budget: int = Field(0, ge=0, title="Бюджет, ₽")
    title: str = Field("", max_length=200, title="Название")
    next_action: str = Field("", max_length=500, title="Следующий шаг")
    steps: list[StepNew] = Field(default_factory=list, max_length=20, title="Шаги")
    needs: list[Need] = Field(default_factory=list, max_length=20, title="Чего не хватает")


class ProjectEdit(BaseModel):
    project_id: str = Field(title="Проект")
    title: str | None = Field(None, min_length=1, max_length=200, title="Название")
    definition_of_done: str | None = Field(None, min_length=1, max_length=2000, title="Что будет готово в конце")
    due_date: dt.date | None = Field(None, title="Срок")
    hours_per_week: int | None = Field(None, ge=1, le=168, title="Часов в неделю")
    money_budget: int | None = Field(None, ge=0, title="Бюджет, ₽")


class Transition(BaseModel):
    project_id: str = Field(title="Проект")
    to: Literal["queued", "active", "paused", "done", "dropped"] = Field(title="Куда")
    reason: str = Field("", max_length=1000, title="Причина")
    due_date: dt.date | None = Field(None, title="Новый срок")


class Extend(BaseModel):
    project_id: str = Field(title="Проект")
    due_date: dt.date = Field(title="Новый срок")
    reason: str = Field(min_length=1, max_length=1000, title="Что урезано или изменилось")


class StepAdd(StepNew):
    project_id: str = Field(title="Проект")


class StepRef(BaseModel):
    step_id: str = Field(title="Шаг")


class StepEdit(StepRef):
    title: str | None = Field(None, min_length=1, max_length=200, title="Название")
    optional: bool | None = Field(None, title="Можно урезать")
    done: bool | None = Field(None, title="Сделан")


class BlockerAdd(Need):
    project_id: str = Field(title="Проект")


class Blockers(BaseModel):
    all: bool = Field(False, title="С закрытыми")


class BlockerEdit(BaseModel):
    blocker_id: str = Field(title="Ожидание")
    expected_date: dt.date | None = Field(None, title="Когда ждать")
    description: str | None = Field(None, min_length=1, max_length=500, title="Чего ждём")


class BlockerResolve(BaseModel):
    blocker_id: str = Field(title="Ожидание")
    outcome: Literal["resolved", "cancelled"] = Field("resolved", title="Итог")


class ExpenseAdd(BaseModel):
    project_id: str = Field(title="Проект")
    amount: int = Field(ge=1, title="Сумма, ₽")
    note: str = Field("", max_length=500, title="На что")
    spent_on: dt.date | None = Field(None, title="Когда")


class ExpenseRef(BaseModel):
    expense_id: str = Field(title="Расход")


class ReviewDone(BaseModel):
    note: str = Field("", max_length=2000, title="Заметка")


class SettingsEdit(BaseModel):
    max_active_projects: int | None = Field(None, ge=1, le=10, title="Слотов в работе")
    max_blocked_projects: int | None = Field(None, ge=1, le=10, title="Слотов ожидания")
    monthly_money_pool: int | None = Field(None, ge=0, title="Денег в месяц, ₽")
    weekly_hours_pool: int | None = Field(None, ge=0, le=168, title="Часов в неделю")
    cooldown_hours: int | None = Field(None, ge=0, le=720, title="Идея остывает, часов")
    max_project_weeks: int | None = Field(None, ge=1, le=52, title="Проект не дольше, недель")
    timezone: str | None = Field(None, min_length=1, max_length=64, title="Часовой пояс")
    review_weekday: int | None = Field(None, ge=0, le=6, title="День обзора (0 — воскресенье)")
    review_hour: int | None = Field(None, ge=0, le=23, title="Час обзора")


def _camel(name: str) -> str:
    head, *rest = name.split("_")
    return head + "".join(w.capitalize() for w in rest)


def _body(args: BaseModel, *skip: str) -> dict[str, Any]:
    """Аргументы инструмента → тело запроса newera: camelCase, без незаданного и без id из пути."""

    def conv(v: Any) -> Any:
        if isinstance(v, dict):
            return {_camel(k): conv(x) for k, x in v.items()}
        return [conv(x) for x in v] if isinstance(v, list) else v

    return conv(args.model_dump(mode="json", exclude_none=True, exclude=set(skip)))


def _project(p: dict[str, Any]) -> Project:
    return Project(
        id=p["id"],
        title=p["title"],
        status=p["status"],
        next_action=p["nextAction"],
        next_action_at=p.get("nextActionAt"),
        due_date=p["dueDate"],
        steps=f"{p['stepsRequiredDone']}/{p['stepsRequired']}",
    )


def _idea(i: dict[str, Any]) -> Idea:
    return Idea(id=i["id"], title=i["title"], note=i["note"], status=i["status"], ready=i["readyToPromote"],
                created_at=i["createdAt"], cooldown_until=i.get("cooldownUntil"))


def _ts(value: str | None) -> float | None:
    return datetime.fromisoformat(value).timestamp() if value else None


def client(ctx: Ctx) -> Newera:
    return ctx.services[ID]


def register(reg: Registry) -> None:
    @reg.tool("newera.projects", "Проекты", "read")
    async def projects(ctx: Ctx, args: Projects) -> list[Project]:
        """Открытые проекты newera (в работе, ждут, в очереди) со следующим шагом и дедлайном.
        all — ещё и на паузе, готовые и брошенные."""
        order = [*OPEN, "paused", "done", "dropped"] if args.all else OPEN
        rows = await client(ctx).get("/api/v1/projects", params=[("status", s) for s in order])
        rows.sort(key=lambda p: order.index(p["status"]))
        return [_project(p) for p in rows]

    @reg.tool("newera.project", "Проект", "read")
    async def project(ctx: Ctx, args: ProjectRef) -> dict:
        """Проект целиком: план (project: готово когда, срок, часы, бюджет и расход, продлён ли), шаги (steps),
        чего ждёт (blockers), расходы (expenses) и журнал (events)."""
        c, base = client(ctx), f"/api/v1/projects/{args.project_id}"
        p, steps, blockers, expenses, events = await asyncio.gather(
            c.get(base), c.get(f"{base}/steps"), c.get(f"{base}/blockers"), c.get(f"{base}/expenses"),
            c.get(f"{base}/events"))
        return {"project": p, "steps": steps, "blockers": blockers, "expenses": expenses, "events": events}

    @reg.tool("newera.project_edit", "Изменить план", "write")
    async def project_edit(ctx: Ctx, args: ProjectEdit) -> dict:
        """Название, «готово когда», часы, бюджет; срок — только до начала проекта (потом — newera.extend)."""
        path = f"/api/v1/projects/{args.project_id}"
        version = (await client(ctx).get(path))["version"]
        return await client(ctx).request("PATCH", path, json={"version": version, **_body(args, "project_id")})

    @reg.tool("newera.transition", "Сменить статус проекта", "write")
    async def transition(ctx: Ctx, args: Transition) -> dict:
        """Начать (active), на паузу (paused), готово (done), бросить (dropped), воскресить в очередь (queued).
        Для паузы и «бросить» нужна причина; начать просроченный — с новым сроком."""
        body = _body(args, "project_id")
        if not args.reason:
            body.pop("reason")
        return await client(ctx).post(f"/api/v1/projects/{args.project_id}/transition", json=body)

    @reg.tool("newera.extend", "Продлить срок", "write")
    async def extend(ctx: Ctx, args: Extend) -> dict:
        """Перенести срок начатого проекта: один раз за проект, не больше чем на неделю, с причиной."""
        return await client(ctx).post(f"/api/v1/projects/{args.project_id}/extend", json=_body(args, "project_id"))

    @reg.tool("newera.step_add", "Новый шаг", "write")
    async def step_add(ctx: Ctx, args: StepAdd) -> dict:
        """Добавить шаг в незавершённый проект. optional — можно урезать, чтобы успеть."""
        return await client(ctx).post(f"/api/v1/projects/{args.project_id}/steps", json=_body(args, "project_id"))

    @reg.tool("newera.step_edit", "Шаг: отметить или изменить", "write")
    async def step_edit(ctx: Ctx, args: StepEdit) -> dict:
        """Отметить шаг сделанным (done) или снять отметку, переименовать, сделать необязательным."""
        return await client(ctx).request("PATCH", f"/api/v1/steps/{args.step_id}", json=_body(args, "step_id"))

    @reg.tool("newera.step_delete", "Убрать шаг", "write")
    async def step_delete(ctx: Ctx, args: StepRef) -> None:
        """Удалить шаг из незавершённого проекта."""
        await client(ctx).request("DELETE", f"/api/v1/steps/{args.step_id}")

    @reg.tool("newera.blockers", "Ожидания", "read")
    async def blockers(ctx: Ctx, args: Blockers) -> list[dict]:
        """Чего ждут проекты (доставка, помещение, встреча), ближайшее сверху; overdue — ждём дольше обещанного."""
        params = [("status", s) for s in ("waiting", "resolved", "cancelled")] if args.all else None
        return await client(ctx).get("/api/v1/blockers", params=params)

    @reg.tool("newera.blocker_add", "Проект ждёт", "write")
    async def blocker_add(ctx: Ctx, args: BlockerAdd) -> dict:
        """Проекту чего-то не хватает: он освободит слот и будет ждать до expected_date. cost — уже оплачено
        (запишется расходом)."""
        return await client(ctx).post(f"/api/v1/projects/{args.project_id}/blockers", json=_body(args, "project_id"))

    @reg.tool("newera.blocker_edit", "Ожидание: перенести", "write")
    async def blocker_edit(ctx: Ctx, args: BlockerEdit) -> dict:
        """Сдвинуть ожидаемую дату или поправить описание."""
        return await client(ctx).request("PATCH", f"/api/v1/blockers/{args.blocker_id}", json=_body(args, "blocker_id"))

    @reg.tool("newera.blocker_resolve", "Ожидание: пришло", "write")
    async def blocker_resolve(ctx: Ctx, args: BlockerResolve) -> dict:
        """Пришло (resolved) или уже не нужно (cancelled). Когда ожиданий не останется, проект — «пора вернуться»."""
        return await client(ctx).post(f"/api/v1/blockers/{args.blocker_id}/resolve", json={"outcome": args.outcome})

    @reg.tool("newera.expense_add", "Расход", "write")
    async def expense_add(ctx: Ctx, args: ExpenseAdd) -> dict:
        """Записать деньги, потраченные на проект. Без даты — сегодня."""
        body = _body(args, "project_id")
        if not args.note:
            body.pop("note")
        return await client(ctx).post(f"/api/v1/projects/{args.project_id}/expenses", json=body)

    @reg.tool("newera.expense_delete", "Убрать расход", "write")
    async def expense_delete(ctx: Ctx, args: ExpenseRef) -> None:
        """Удалить ошибочный расход."""
        await client(ctx).request("DELETE", f"/api/v1/expenses/{args.expense_id}")

    @reg.tool("newera.budget", "Бюджет", "read")
    async def budget(ctx: Ctx) -> dict:
        """Деньги месяца (пул, потрачено, обещано проектам, свободно) и часы недели."""
        return await client(ctx).get("/api/v1/budget")

    @reg.tool("newera.review", "Обзор недели newera", "read")
    async def review(ctx: Ctx) -> dict:
        """С чего начинается недельный обзор проектов: что сделано за 7 дней (wins), пора ли (due), стрик."""
        return await client(ctx).get("/api/v1/review")

    @reg.tool("newera.review_done", "Обзор проведён", "write")
    async def review_done(ctx: Ctx, args: ReviewDone) -> dict:
        """Отметить обзор этой недели проведённым, с заметкой."""
        return await client(ctx).post("/api/v1/review", json=_body(args) if args.note else {})

    @reg.tool("newera.settings", "Настройки newera", "read")
    async def settings(ctx: Ctx) -> dict:
        """Слоты, время остывания идеи, предельная длина проекта, пулы денег и часов, день и час обзора."""
        return await client(ctx).get("/api/v1/settings")

    @reg.tool("newera.settings_edit", "Изменить настройки newera", "write")
    async def settings_edit(ctx: Ctx, args: SettingsEdit) -> dict:
        """Поменять правила newera: слоты, остывание, пулы, день обзора."""
        return await client(ctx).request("PATCH", "/api/v1/settings", json=_body(args))

    @reg.tool("newera.ideas", "Идеи", "read")
    async def ideas(ctx: Ctx, args: Ideas) -> list[Idea]:
        """Входящие и отложенные идеи. ready — идея отлежалась и может стать проектом.
        all — ещё и выброшенные и ставшие проектами."""
        params = [("status", s) for s in ("inbox", "parked", "promoted", "discarded")] if args.all else None
        rows = await client(ctx).get("/api/v1/ideas", params=params)
        return [_idea(i) for i in rows]

    @reg.tool("newera.idea_edit", "Идея: изменить или отложить", "write")
    async def idea_edit(ctx: Ctx, args: IdeaEdit) -> Idea:
        """Поправить идею, отложить (parked), выбросить (discarded) или вернуть во входящие (inbox)."""
        return _idea(await client(ctx).request("PATCH", f"/api/v1/ideas/{args.idea_id}", json=_body(args, "idea_id")))

    @reg.tool("newera.promote", "Идею — в проект", "write")
    async def promote(ctx: Ctx, args: Promote) -> dict:
        """Провести отлежавшуюся идею через ворота: что будет готово, срок, часы в неделю, бюджет, шаги и чего
        не хватает (needs — проект сразу ждёт). Есть свободный слот — проект начат, иначе встаёт в очередь."""
        body = _body(args, "idea_id")
        for key in ("title", "nextAction"):
            if not body[key]:
                body.pop(key)
        return await client(ctx).post(f"/api/v1/ideas/{args.idea_id}/promote", json=body)

    @reg.tool("newera.summary", "Сводка newera", "read")
    async def summary(ctx: Ctx) -> dict:
        """Слоты, счётчики, бюджет и флаги: просроченные решения, недельный обзор."""
        return await client(ctx).get("/api/v1/summary")

    @reg.tool("newera.idea", "Новая идея", "write")
    async def idea(ctx: Ctx, args: NewIdea) -> Idea:
        """Записать идею во входящие newera. Проектом она станет только через ворота в newera."""
        return _idea(await client(ctx).post("/api/v1/ideas", json=args.model_dump(exclude_defaults=True)))

    @reg.tool("newera.next_done", "Шаг сделан", "write")
    async def next_done(ctx: Ctx, args: ProjectRef) -> Project:
        """Отметить следующий шаг проекта выполненным. После этого стоит запланировать новый."""
        return _project(await client(ctx).post(f"/api/v1/projects/{args.project_id}/next-action/done"))

    @reg.tool("newera.next_action", "Следующий шаг", "write")
    async def next_action(ctx: Ctx, args: NextAction) -> Project:
        """Задать следующий шаг проекта и, если нужно, когда его делать (at — до двух месяцев вперёд).
        Пустой текст убирает шаг."""
        p = await client(ctx).request("PUT", f"/api/v1/projects/{args.project_id}/next-action",
                                      json=_body(args, "project_id"))
        return _project(p)

    @reg.gauge(ID)
    async def gauges(ctx: Ctx) -> list[Gauge]:
        s = await client(ctx).get("/api/v1/summary")
        rows = await client(ctx).get("/api/v1/projects", params=[("status", st) for st in OPEN])
        active = [p for p in rows if p["status"] == "active"]
        return [
            Gauge(key="newera.active", title="Проектов в работе", value=len(active)),
            Gauge(key="newera.no_next", title="Проектов без следующего шага", better="down",
                  value=sum(not p["nextAction"] for p in active)),
            Gauge(key="newera.steps", title="Обязательных шагов сделано", better="up",
                  value=sum(p["stepsRequiredDone"] for p in rows)),
            Gauge(key="newera.decisions", title="Проектов ждут решения", value=s["needsDecision"], better="down"),
            Gauge(key="newera.ideas", title="Идей во входящих", value=len(await client(ctx).get("/api/v1/ideas"))),
        ]

    @reg.feed(ID)
    async def feed(ctx: Ctx) -> list[FeedItem]:
        s = await client(ctx).get("/api/v1/summary")
        items: list[FeedItem] = []
        if s["needsDecision"]:
            items.append(FeedItem(source=ID, level="warning", title="Дедлайн прошёл", href="/newera",
                                  detail=f"Проектов ждут решения: {s['needsDecision']}"))
        if s["overdueBlockers"]:
            items.append(FeedItem(source=ID, level="warning", title="Блокеры просрочены", href="/newera",
                                  detail=f"Ждут дольше обещанного: {s['overdueBlockers']}"))
        if s["reviewDue"]:
            items.append(FeedItem(source=ID, title="Недельный обзор", href="/newera"))
        for p in await client(ctx).get("/api/v1/projects", params=[("status", "active")]):
            items.append(FeedItem(
                source=ID,
                level="info" if p["nextAction"] else "warning",
                title=p["title"],
                detail=p["nextAction"] or "Нет следующего шага",
                at=_ts(p.get("nextActionAt")),
                href="/newera",
            ))
        return items
