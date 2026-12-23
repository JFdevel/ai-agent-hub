"""Реестр инструментов — единственное место, где описываются действия хаба.

Инструмент объявляется один раз, а пользуются им все: веб (кнопки и палитра ⌘K), агент, MCP и Telegram.
Правило одно для всех:
- read выполняется сразу;
- write от владельца выполняется сразу (его клик и есть подтверждение);
- write от кого-то другого (агент, MCP, бот) становится подтверждением и ждёт решения владельца.
Всё, кроме чтения самим владельцем, пишется в аудит. Поля с writeOnly (значения, секреты) — без значения.
"""

import inspect
import json
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from .db import DB

Kind = Literal["read", "write"]
OWNER = "owner"


class Empty(BaseModel):
    pass


@dataclass
class Ctx:
    """С чем вызывается инструмент: кто просит и к каким сервисам есть доступ."""

    actor: str
    db: DB
    services: dict[str, Any] = field(default_factory=dict)


Handler = Callable[[Ctx, BaseModel], Awaitable[Any]]


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    kind: Kind
    description: str
    input: type[BaseModel]
    handler: Handler

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "kind": self.kind,
            "description": self.description,
            "input": self.input.model_json_schema(),
        }


class ToolNotFound(LookupError):
    pass


class ToolInputError(ValueError):
    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__("неверные аргументы")
        self.errors = errors


class Outcome(BaseModel):
    status: Literal["done", "pending", "error"]
    result: Any = None
    confirmation: str | None = None
    error: str | None = None


class FeedItem(BaseModel):
    """Строка ленты «Сегодня». Модуль сам решает, что в его проекте требует внимания сейчас."""

    source: str
    level: Literal["critical", "warning", "info"] = "info"
    title: str
    detail: str = ""
    at: float | None = None
    href: str | None = None


Feed = Callable[[Ctx], Awaitable[list[FeedItem]]]


class Gauge(BaseModel):
    """Одна цифра проекта на сейчас. Раз в час хаб записывает их в историю: последняя за день — итог дня."""

    key: str
    title: str
    value: float
    # Куда лучше: обзор называет рост долгов плохим, а рост закрытых шагов — хорошим
    better: Literal["up", "down"] | None = None


Gauges = Callable[[Ctx], Awaitable[list[Gauge]]]


class Registry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.feeds: dict[str, Feed] = {}
        self.gauges: dict[str, Gauges] = {}

    def feed(self, source: str) -> Callable[[Feed], Feed]:
        def wrap(fn: Feed) -> Feed:
            self.feeds[source] = fn
            return fn

        return wrap

    def gauge(self, source: str) -> Callable[[Gauges], Gauges]:
        """Цифры модуля для памяти хаба. Источник не ответил — за этот час его цифр просто нет."""

        def wrap(fn: Gauges) -> Gauges:
            self.gauges[source] = fn
            return fn

        return wrap

    def tool(self, name: str, title: str, kind: Kind) -> Callable[[Handler], Handler]:
        """Декоратор. Схема аргументов берётся из аннотации второго параметра, описание — из docstring."""

        def wrap(fn: Handler) -> Handler:
            if name in self._tools:
                raise ValueError(f"инструмент {name} уже есть")
            params = list(inspect.signature(fn).parameters.values())
            model = params[1].annotation if len(params) > 1 else Empty
            self._tools[name] = Tool(
                name=name,
                title=title,
                kind=kind,
                description=inspect.cleandoc(fn.__doc__ or title),
                input=model,
                handler=fn if len(params) > 1 else _ignore_args(fn),
            )
            return fn

        return wrap

    def list(self) -> list[Tool]:
        return sorted(self._tools.values(), key=lambda t: t.name)

    def get(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise ToolNotFound(name) from None

    def parse(self, tool: Tool, raw: dict[str, Any] | None) -> BaseModel:
        try:
            return tool.input.model_validate(raw or {})
        except ValidationError as e:
            raise ToolInputError(e.errors(include_url=False, include_context=False)) from None

    async def run(self, name: str, raw: dict[str, Any] | None, ctx: Ctx) -> Outcome:
        tool = self.get(name)
        args = self.parse(tool, raw)
        dumped = args.model_dump(mode="json")

        if tool.kind == "write" and ctx.actor != OWNER:
            cid = secrets.token_hex(8)
            await ctx.db.run(
                "INSERT INTO confirmations (id, tool, args, actor, created_at) VALUES (?, ?, ?, ?, ?)",
                cid, tool.name, json.dumps(dumped, ensure_ascii=False), ctx.actor, time.time(),
            )
            await ctx.db.audit(ctx.actor, tool.name, redact(tool, dumped), "pending")
            return Outcome(status="pending", confirmation=cid)

        return await self._execute(tool, args, dumped, ctx)

    async def _execute(self, tool: Tool, args: BaseModel, dumped: dict, ctx: Ctx) -> Outcome:
        silent = tool.kind == "read" and ctx.actor == OWNER
        try:
            result = await tool.handler(ctx, args)
        except Exception as e:  # ошибка инструмента — это ответ, а не падение хаба
            await ctx.db.audit(ctx.actor, tool.name, redact(tool, dumped), "error", repr(e))
            return Outcome(status="error", error=str(e) or type(e).__name__)
        if not silent:
            await ctx.db.audit(ctx.actor, tool.name, redact(tool, dumped), "done")
        return Outcome(status="done", result=_jsonable(result))

    async def decide(self, cid: str, approve: bool, ctx: Ctx) -> Outcome:
        """Решение владельца по подтверждению. Выполняется от имени того, кто предлагал."""
        row = await ctx.db.one("SELECT * FROM confirmations WHERE id = ?", cid)
        if row is None or row["status"] != "pending":
            raise ToolNotFound(cid)
        now = time.time()
        args_raw = json.loads(row["args"])
        if not approve:
            await ctx.db.run("UPDATE confirmations SET status = 'rejected', decided_at = ? WHERE id = ?", now, cid)
            await ctx.db.audit(ctx.actor, row["tool"], redact(self.get(row["tool"]), args_raw), "rejected")
            return Outcome(status="done")

        tool = self.get(row["tool"])
        args = self.parse(tool, args_raw)
        outcome = await self._execute(tool, args, args_raw, Ctx(row["actor"], ctx.db, ctx.services))
        await ctx.db.run(
            "UPDATE confirmations SET status = ?, result = ?, error = ?, decided_at = ? WHERE id = ?",
            "approved" if outcome.status == "done" else "failed",
            json.dumps(outcome.result, ensure_ascii=False), outcome.error, now, cid,
        )
        return outcome


def redact(tool: Tool, args: dict[str, Any]) -> dict[str, Any]:
    """Для аудита и показа: поля Field(json_schema_extra={"writeOnly": True}) остаются, но без значения."""
    hidden = {k for k, f in tool.input.model_fields.items() if (f.json_schema_extra or {}).get("writeOnly")}
    return {k: "•••" if k in hidden else v for k, v in args.items()}


def _ignore_args(fn: Callable[[Ctx], Awaitable[Any]]) -> Handler:
    async def handler(ctx: Ctx, _: BaseModel) -> Any:
        return await fn(ctx)

    return handler


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    return value
