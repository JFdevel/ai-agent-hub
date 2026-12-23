"""Боты: кружочки (архив видеокружков, tgbotvieomassange) и пересказ чата (summarizetgbot).

У каждого бота свой маленький JSON-API с токеном; хаб ходит туда по сети compose. Модерация
присланных кружков остаётся в Telegram — здесь видно, сколько ждёт.
"""

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import Me, current_user
from ..clients import BotClient, ServiceError
from ..config import Settings
from ..tools import Ctx, FeedItem, Registry

ID = "bots"
TITLE = "Боты"
PAGE = 24


def enabled(settings: Settings) -> bool:
    return settings.circles is not None or settings.summary is not None


class Bots(dict):
    """Клиенты подключённых ботов по именам: circles, summary."""

    async def close(self) -> None:
        for client in self.values():
            await client.close()


def connect(settings: Settings) -> Bots:
    out = Bots()
    if settings.circles:
        out["circles"] = BotClient("кружочки", settings.circles.url, settings.circles.token)
    if settings.summary:
        out["summary"] = BotClient("пересказ", settings.summary.url, settings.summary.token)
    return out


def _bot(ctx: Ctx, name: str) -> BotClient:
    bot = ctx.services[ID].get(name)
    if bot is None:
        raise ServiceError(f"бот «{name}» не подключён к хабу")
    return bot


# --- пересказ чата ---


class Chat(BaseModel):
    chat_id: int
    title: str
    # allowed | pending | blocked | left
    status: str
    added_by: str | None
    autopost: bool
    updated_at: int
    today_messages: int


class ChatRef(BaseModel):
    chat_id: int = Field(title="Чат")


class Days(ChatRef):
    limit: int = Field(7, ge=1, le=60, title="Дней")


class DaySummary(BaseModel):
    day: str
    summary: str
    final: bool


class Summarize(ChatRef):
    days: int = Field(1, ge=1, le=14, title="За сколько дней")


class Summary(BaseModel):
    text: str
    days: int


class ChatChange(ChatRef):
    action: Literal["allow", "block", "leave", "autopost"] = Field(title="Действие")
    enabled: bool = Field(False, title="Автопост включён")


# --- кружочки ---


class CirclesStats(BaseModel):
    videos: int
    uses_total: int
    users_total: int
    users_24h: int
    new_users_24h: int
    sends_24h: dict[str, int]
    submissions_pending: int
    editors: int
    banned: int
    favorites: int
    missed_queries: int
    import_pending: int
    busy: bool


class Video(BaseModel):
    id: int
    title: str
    tags: str
    description: str
    uses: int
    added_by: str
    created_at: str | None
    # Есть копия файла на сервере: можно смотреть в хабе
    local: bool


class VideoPage(BaseModel):
    total: int
    items: list[Video]


class Search(BaseModel):
    q: str = Field("", max_length=200, title="Поиск")
    page: int = Field(0, ge=0, title="Страница")


class VideoRef(BaseModel):
    id: int = Field(title="Кружок")


class VideoEdit(VideoRef):
    title: str = Field(min_length=1, max_length=255, title="Название")
    tags: str = Field("", max_length=512, title="Теги")
    description: str = Field("", max_length=255, title="Описание")


class Editor(BaseModel):
    user_id: int
    note: str
    added: int
    created_at: str | None


class Editors(BaseModel):
    owners: list[int]
    editors: list[Editor]


class Person(BaseModel):
    user_id: int = Field(title="Telegram ID")
    note: str = Field("", max_length=128, title="Кто это")


class PersonRef(BaseModel):
    user_id: int = Field(title="Telegram ID")


class Visitor(BaseModel):
    user_id: int
    username: str
    name: str
    source: str
    first_seen: str | None
    last_seen: str | None
    editor: bool
    banned: bool


class Visitors(BaseModel):
    total: int
    items: list[Visitor]


class BanRow(BaseModel):
    user_id: int
    note: str
    reason: str
    created_at: str | None


class Bans(BaseModel):
    text: str
    default_text: str
    items: list[BanRow]


class Ban(Person):
    reason: str = Field("", max_length=1000, title="Что ответить ему")


class BanText(BaseModel):
    text: str = Field("", max_length=2000, title="Ответ забаненным")


class Miss(BaseModel):
    id: int
    query: str
    count: int
    last_at: str | None
    # Сколько находится сейчас: >0 — кружок уже добавили
    found: int


class Misses(BaseModel):
    total: int
    items: list[Miss]


class MissesClear(BaseModel):
    what: Literal["found", "all", "ids"] = Field("found", title="Что убрать")
    ids: list[int] = Field(default_factory=list, max_length=1000, title="Строки")


class Job(BaseModel):
    percent: int
    running: bool
    finished: bool
    results: list[dict[str, Any]]
    total: int | None = None
    done: int | None = None
    updated: int | None = None
    skipped: int | None = None
    failed: int | None = None
    downloaded: int | None = None
    page: int | None = None
    page_from: int | None = None
    page_to: int | None = None
    total_pages: int | None = None


class Jobs(BaseModel):
    imports: Job
    refresh: Job
    scrape: Job
    import_pending: int


class JobStart(BaseModel):
    name: Literal["import", "refresh", "fetch-missing", "scrape"] = Field(title="Что запустить")
    page_from: int = Field(1, ge=1, le=500, title="Со страницы")
    page_to: int = Field(10, ge=1, le=500, title="По страницу")


class Submission(BaseModel):
    id: int
    user: str
    kind: str
    title: str
    tags: str
    created_at: str | None


class Pending(BaseModel):
    count: int
    items: list[Submission]


def register(reg: Registry) -> None:
    # --- пересказ ---

    @reg.tool("bots.chats", "Чаты пересказа", "read")
    async def chats(ctx: Ctx) -> list[Chat]:
        """Чаты бота-пересказчика: доступ (allowed/pending/blocked/left), автопост, сколько сообщений сегодня."""
        return [Chat(**c) for c in (await _bot(ctx, "summary").get("/api/chats"))["chats"]]

    @reg.tool("bots.days", "Рассказы дней", "read")
    async def days(ctx: Ctx, args: Days) -> list[DaySummary]:
        """Готовые рассказы о днях чата, новые сверху. Сегодняшний может быть ещё не дописан (final=false)."""
        out = await _bot(ctx, "summary").get(f"/api/chats/{args.chat_id}/days", params={"limit": args.limit})
        return [DaySummary(**d) for d in out["days"]]

    @reg.tool("bots.summarize", "Пересказ чата", "read")
    async def summarize(ctx: Ctx, args: Summarize) -> Summary:
        """Пересказ чата за N дней. Ответ — только сюда: в чат ничего не уходит, лимит чата не тратится."""
        return Summary(**await _bot(ctx, "summary").post(f"/api/chats/{args.chat_id}/summary", {"days": args.days}))

    @reg.tool("bots.chat", "Доступ чата к пересказу", "write")
    async def chat(ctx: Ctx, args: ChatChange) -> dict:
        """allow — разрешить, block — запретить, leave — запретить и выйти из чата, autopost — рассказ дня по вечерам."""
        return await _bot(ctx, "summary").post(f"/api/chats/{args.chat_id}", args.model_dump(exclude={"chat_id"}))

    # --- кружочки ---

    @reg.tool("bots.circles", "Кружочки", "read")
    async def circles(ctx: Ctx) -> CirclesStats:
        """Архив кружков: сколько клипов и отправок, люди за сутки, редакторы, баны, промахи поиска, ждут модерации."""
        return CirclesStats(**await _bot(ctx, "circles").get("/api/stats"))

    @reg.tool("bots.videos", "Найти кружок", "read")
    async def videos(ctx: Ctx, args: Search) -> VideoPage:
        """Поиск по архиву (как ищет бот): название, теги, описание. По 24 на страницу, популярные первыми."""
        out = await _bot(ctx, "circles").get("/api/videos", params={"q": args.q, "limit": PAGE, "offset": args.page * PAGE})
        return VideoPage(**out)

    @reg.tool("bots.video_edit", "Изменить кружок", "write")
    async def video_edit(ctx: Ctx, args: VideoEdit) -> Video:
        """Название, теги (через запятую) и описание — по ним бот ищет."""
        return Video(**await _bot(ctx, "circles").post(f"/api/videos/{args.id}", args.model_dump(exclude={"id"})))

    @reg.tool("bots.video_delete", "Удалить кружок", "write")
    async def video_delete(ctx: Ctx, args: VideoRef) -> dict:
        """Убрать клип из архива вместе с копией на сервере. Отменить нельзя."""
        return await _bot(ctx, "circles").delete(f"/api/videos/{args.id}")

    @reg.tool("bots.editors", "Редакторы кружков", "read")
    async def editors(ctx: Ctx) -> Editors:
        """Кто может добавлять кружки без модерации: владельцы и редакторы."""
        return Editors(**await _bot(ctx, "circles").get("/api/users"))

    @reg.tool("bots.editor_add", "Добавить редактора", "write")
    async def editor_add(ctx: Ctx, args: Person) -> dict:
        """Разрешить человеку добавлять кружки без модерации."""
        return await _bot(ctx, "circles").post("/api/users", args.model_dump())

    @reg.tool("bots.editor_remove", "Убрать редактора", "write")
    async def editor_remove(ctx: Ctx, args: PersonRef) -> dict:
        """Его кружки снова пойдут через модерацию."""
        return await _bot(ctx, "circles").delete(f"/api/users/{args.user_id}")

    @reg.tool("bots.visitors", "Кто пользуется кружками", "read")
    async def visitors(ctx: Ctx, args: Search) -> Visitors:
        """Люди, которые писали боту: имя, @ник, откуда пришли, когда были. Поиск по имени, нику или ID."""
        out = await _bot(ctx, "circles").get("/api/visitors", params={"q": args.q, "limit": 100, "offset": args.page * 100})
        return Visitors(**out)

    @reg.tool("bots.bans", "Баны кружков", "read")
    async def bans(ctx: Ctx) -> Bans:
        """Забаненные и что бот им отвечает."""
        return Bans(**await _bot(ctx, "circles").get("/api/bans"))

    @reg.tool("bots.ban", "Забанить", "write")
    async def ban(ctx: Ctx, args: Ban) -> dict:
        """Бот перестаёт отвечать человеку, присланное им на модерации отклоняется. Владельца забанить нельзя."""
        return await _bot(ctx, "circles").post("/api/bans", args.model_dump())

    @reg.tool("bots.unban", "Разбанить", "write")
    async def unban(ctx: Ctx, args: PersonRef) -> dict:
        """Снять бан."""
        return await _bot(ctx, "circles").delete(f"/api/bans/{args.user_id}")

    @reg.tool("bots.ban_text", "Ответ забаненным", "write")
    async def ban_text(ctx: Ctx, args: BanText) -> dict:
        """Что бот пишет забаненным, если у бана нет своего текста. Пусто — по умолчанию."""
        return await _bot(ctx, "circles").post("/api/bans/text", args.model_dump())

    @reg.tool("bots.misses", "Промахи поиска", "read")
    async def misses(ctx: Ctx) -> Misses:
        """Что искали и не нашли — подсказка, какие кружки добавить. found>0 — уже находится."""
        return Misses(**await _bot(ctx, "circles").get("/api/misses"))

    @reg.tool("bots.misses_clear", "Убрать промахи", "write")
    async def misses_clear(ctx: Ctx, args: MissesClear) -> dict:
        """found — те, что уже находятся; all — все; ids — выбранные строки."""
        return await _bot(ctx, "circles").post("/api/misses/clear", args.model_dump())

    @reg.tool("bots.jobs", "Заливки кружков", "read")
    async def jobs(ctx: Ctx) -> Jobs:
        """Фоновые задачи архива: импорт файлов в Telegram, проверка клипов, сбор новых мемов. Ход и итоги."""
        out = await _bot(ctx, "circles").get("/api/jobs")
        return Jobs(imports=out["import"], refresh=out["refresh"], scrape=out["scrape"], import_pending=out["import_pending"])

    @reg.tool("bots.job_start", "Запустить заливку", "write")
    async def job_start(ctx: Ctx, args: JobStart) -> dict:
        """import — залить файлы из папки импорта; refresh — перепроверить клипы в Telegram; fetch-missing —
        скачать недостающие копии на сервер; scrape — собрать новые мемы со страниц page_from…page_to."""
        body = {"page_from": args.page_from, "page_to": args.page_to} if args.name == "scrape" else None
        return await _bot(ctx, "circles").post(f"/api/jobs/{args.name}", body)

    @reg.tool("bots.pending", "Кружки на модерации", "read")
    async def pending(ctx: Ctx) -> Pending:
        """Присланное людьми и ждущее решения. Решают в Telegram: кнопки приходят владельцам."""
        return Pending(**await _bot(ctx, "circles").get("/api/pending"))

    @reg.feed(ID)
    async def feed(ctx: Ctx) -> list[FeedItem]:
        out = []
        bots = ctx.services[ID]
        if "summary" in bots:
            for c in await chats(ctx):
                if c.status == "pending":
                    out.append(FeedItem(source=ID, level="warning", title=f"Пересказ: «{c.title}» ждёт решения",
                                        detail=f"добавил {c.added_by}" if c.added_by else "", at=c.updated_at,
                                        href="/bots"))
        if "circles" in bots:
            n = (await _bot(ctx, "circles").get("/api/stats"))["submissions_pending"]
            if n:
                out.append(FeedItem(source=ID, title=f"Кружки: {n} на модерации", detail="решают в Telegram",
                                    href="/bots"))
        return out


# --- файлы кружков: превью, просмотр, замена. Это не JSON — отдельные маршруты, только владельцу ---

router = APIRouter(prefix="/api/bots/circles", include_in_schema=False, dependencies=[Depends(current_user)])


def _circles(request: Request) -> BotClient:
    bot = request.app.state.services.get(ID, {}).get("circles")
    if bot is None:
        raise HTTPException(404, "кружочки не подключены")
    return bot


async def _proxy(bot: BotClient, path: str) -> StreamingResponse:
    try:
        upstream = await bot.stream(path)
    except ServiceError as e:
        raise HTTPException(404, str(e)) from None

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()

    headers = {k: v for k, v in upstream.headers.items() if k in ("content-type", "content-length")}
    return StreamingResponse(body(), headers={**headers, "Cache-Control": "private, max-age=3600"})


@router.get("/{video_id}/thumb")
async def thumb(video_id: int, request: Request) -> StreamingResponse:
    return await _proxy(_circles(request), f"/api/videos/{video_id}/thumb")


@router.get("/{video_id}/media")
async def media(video_id: int, request: Request) -> StreamingResponse:
    return await _proxy(_circles(request), f"/api/videos/{video_id}/media")


@router.put("/{video_id}/media")
async def replace(video_id: int, request: Request, me: Me = Depends(current_user)) -> dict:
    """Тело — новый mp4: бот сделает из него кружок и перезальёт (тот же id, поиск и счётчики)."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > 50 * 2**20:
            raise HTTPException(413, "больше 50 МБ")
    bot = _circles(request)
    try:
        out = await bot.request("PUT", f"/api/videos/{video_id}/media", content=bytes(data))
    except ServiceError as e:
        raise HTTPException(502, str(e)) from None
    await request.app.state.db.audit("owner", "bots.video_replace", {"id": video_id}, "done")
    return out
