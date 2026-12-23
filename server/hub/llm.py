"""LLM через OpenAI-совместимый API: cloud.ru Foundation Models, Ollama, любой такой же.

Переменные те же, что у summarizetgbot: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, LLM_THINKING.
Пока маршрут один — агент. Локальные модели (узел на ПК) добавятся вторым маршрутом.
"""

import logging
import re
from typing import Any

import httpx

from .config import LLMSettings

log = logging.getLogger(__name__)

THINK_BLOCK = re.compile(r"<think>.*?</think>", re.S)


class LLMError(Exception):
    pass


class LLM:
    def __init__(self, settings: LLMSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.model = settings.model
        # DeepSeek в cloud.ru по умолчанию рассуждает перед ответом: дольше и дороже
        self.extra = {} if settings.thinking else {"thinking": {"type": "disabled"}}
        self.http = httpx.AsyncClient(
            base_url=settings.url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.key}"},
            timeout=httpx.Timeout(120, connect=10),
            transport=transport,
        )

    async def close(self) -> None:
        await self.http.aclose()

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        """Один шаг: ответ модели — сообщение assistant (текст и/или tool_calls)."""
        body = {"model": self.model, "messages": messages, "max_tokens": 1500, "temperature": 0.2, **self.extra}
        if tools:
            body["tools"] = tools
        try:
            r = await self.http.post("/chat/completions", json=body)
        except httpx.HTTPError as e:
            raise LLMError(f"модель недоступна: {e!r}") from e
        if r.is_error:
            raise LLMError(f"модель ответила {r.status_code}: {r.text[:300]}")
        data = r.json()
        msg = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        log.info("LLM %s: prompt %s tok, output %s tok", self.model, usage.get("prompt_tokens"), usage.get("completion_tokens"))
        out: dict[str, Any] = {"role": "assistant", "content": THINK_BLOCK.sub("", msg.get("content") or "").strip()}
        if msg.get("tool_calls"):
            out["tool_calls"] = msg["tool_calls"]
        return out
