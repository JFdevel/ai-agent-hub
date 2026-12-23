"""Агент: модель + инструменты реестра. Отдельных «агентских» действий нет — те же, что у кнопок.

Агент ходит от имени AGENT, поэтому правило реестра действует само: чтение — сразу (и в аудит),
запись — подтверждение, которое ждёт владельца. Обойти это из агента нельзя.
"""

import json
import time
from typing import Any, Literal

from pydantic import BaseModel

from .llm import LLM
from .tools import Ctx, Registry, ToolInputError, ToolNotFound, redact

AGENT = "agent"
MAX_STEPS = 8
# Сколько результата инструмента отдавать модели: длинные логи режем, хвост важнее
MAX_RESULT = 8000

SYSTEM = """Ты — агент в хабе владельца: одном приложении для всех его проектов (серверы и боты, \
проекты и идеи, учёба, сон) с памятью по дням и недельными обзорами. Отвечай по-русски, коротко и по делу, \
простым текстом без Markdown.

Факты бери только из инструментов, не выдумывай. Нужны данные — вызови инструмент чтения.
Инструменты записи не выполняются сразу: каждый становится предложением, владелец подтверждает \
его кнопкой. Предложил — так и скажи, одной фразой, без «готово».
Время в результатах — unix-секунды. Сейчас {now} UTC."""


class Step(BaseModel):
    tool: str
    args: dict[str, Any]
    status: Literal["done", "pending", "error"]
    confirmation: str | None = None
    error: str | None = None


class Answer(BaseModel):
    reply: str
    steps: list[Step]
    # Вся переписка, включая вызовы инструментов: клиент присылает её обратно со следующим вопросом
    messages: list[dict[str, Any]]


def tool_name(name: str) -> str:
    # В именах функций у OpenAI-совместимых API точки нельзя
    return name.replace(".", "__")


def specs(reg: Registry) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool_name(t.name),
                "description": f"{t.title}. {t.description}" + (" Запись: ждёт подтверждения владельца." if t.kind == "write" else ""),
                "parameters": t.input.model_json_schema(),
            },
        }
        for t in reg.list()
    ]


async def ask(reg: Registry, llm: LLM, ctx: Ctx, messages: list[dict[str, Any]]) -> Answer:
    system = {"role": "system", "content": SYSTEM.format(now=time.strftime("%Y-%m-%d %H:%M", time.gmtime()))}
    tools = specs(reg)
    history = [m for m in messages if m.get("role") != "system"]
    steps: list[Step] = []

    for _ in range(MAX_STEPS):
        msg = await llm.chat([system, *history], tools)
        history.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            return Answer(reply=msg["content"] or "…", steps=steps, messages=history)
        for call in calls:
            step, content = await _call(reg, ctx, call)
            steps.append(step)
            history.append({"role": "tool", "tool_call_id": call["id"], "content": content})

    return Answer(reply=f"Не уложился в {MAX_STEPS} шагов — спросите уже.", steps=steps, messages=history)


async def _call(reg: Registry, ctx: Ctx, call: dict[str, Any]) -> tuple[Step, str]:
    name = call["function"]["name"].replace("__", ".")
    try:
        args = json.loads(call["function"].get("arguments") or "{}")
        tool = reg.get(name)
        outcome = await reg.run(name, args, ctx)
    except ToolNotFound:
        return Step(tool=name, args={}, status="error", error="нет такого инструмента"), "ошибка: нет такого инструмента"
    except (ToolInputError, ValueError) as e:
        detail = e.errors if isinstance(e, ToolInputError) else str(e)
        return (Step(tool=name, args={}, status="error", error="неверные аргументы"),
                f"ошибка: неверные аргументы {json.dumps(detail, ensure_ascii=False)[:1000]}")

    step = Step(tool=name, args=redact(tool, args), status=outcome.status, confirmation=outcome.confirmation,
                error=outcome.error)
    if outcome.status == "pending":
        content = "предложено, ждёт подтверждения владельца"
    elif outcome.status == "error":
        content = f"ошибка: {outcome.error}"
    else:
        content = json.dumps(outcome.result, ensure_ascii=False)
        if len(content) > MAX_RESULT:
            content = "…" + content[-MAX_RESULT:]
    return step, content
