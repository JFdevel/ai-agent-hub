"""Бот хаба в Telegram: тот же агент, что в ⌘K, голосом и текстом, подтверждения кнопками и тревоги «Сегодня».

Только владелец (HUB_TG_OWNER_ID): остальным бот не отвечает вовсе. Агент ходит от имени AGENT, поэтому
запись — всегда подтверждение: кнопки «Подтвердить / Отклонить» прямо под ответом. Голосовые расшифровывает
ПК (whisper), если он в сети, иначе облако. Тревоги — новые строки «Сегодня» уровня warning и выше; что уже
отправлено, хаб помнит в state и после перезапуска не повторяет. Утром — сводка «Сегодня» одним сообщением.

«/idea текст» или голосом «идея: …» — идея в newera без модели, тоже через кнопку. Кнопки под тревогами
orcestr («тишина», «логи», «рестарт») orcestr только рисует: нажатия приходят сюда, смысл кнопки хаб
спрашивает у orcestr по её токену.
"""

import asyncio
import hashlib
import html
import logging
import re
import time
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from . import agent, speech
from .clients import ServiceError
from .config import TelegramSettings
from .db import DB
from .llm import LLM, LLMError
from .modules import night, orcestr, week
from .tools import OWNER, Ctx, FeedItem, Registry, ToolInputError, ToolNotFound

log = logging.getLogger(__name__)

TG_LIMIT = 4000
HISTORY = 30
ALERT_EVERY = 60
SENT = "telegram.sent"
# Тревога, которой больше нет в «Сегодня», забывается: вернётся — придёт снова
SENT_KEEP = 7 * 86400
DIGEST = "telegram.digest"
# Хаб лежал в час сводки: позже этого окна (минуты) она уже не утренняя — ждём завтра
DIGEST_WINDOW = 180
# От чьего имени бот предлагает запись сам, без модели (/idea, кнопка «рестарт»)
BOT = "telegram"
IDEA = re.compile(r"^(?:/idea\b|идея\b)[\s:,.—–-]*(.*)$", re.I | re.S)
IDEA_TITLE = 200
LOG_LINES = 30
WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря"]

HELP = """Хаб: спросите что угодно или скажите голосом — отвечает агент.
Записи (перезапуск, новая идея, баны…) — только после вашей кнопки «Подтвердить».

/idea текст — записать идею (голосом: «идея: …»)
/today — что требует внимания
/week — обзор недели
/pending — ждут подтверждения
/new — начать разговор заново"""


def _key(item: FeedItem) -> str:
    return hashlib.sha1(f"{item.source}|{item.title}|{item.detail}".encode()).hexdigest()[:16]


def _clip(text: str) -> str:
    return text if len(text) <= TG_LIMIT else text[: TG_LIMIT - 1] + "…"


class Telegram:
    def __init__(self, settings: TelegramSettings, reg: Registry, db: DB, services: dict[str, Any], llm: LLM | None,
                 transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self.reg = reg
        self.db = db
        self.services = services
        self.llm = llm
        self.http = httpx.AsyncClient(
            base_url=f"https://api.telegram.org/bot{settings.token}", timeout=httpx.Timeout(40, connect=10),
            proxy=settings.proxy, transport=transport,
        )
        self.files = httpx.AsyncClient(
            base_url=f"https://api.telegram.org/file/bot{settings.token}", timeout=60, proxy=settings.proxy,
            transport=transport,
        )
        self.history: list[dict[str, Any]] = []
        self.lock = asyncio.Lock()
        self.tasks: list[asyncio.Task] = []
        self.error: str | None = None
        try:
            self.tz = ZoneInfo(settings.tz)
        except (ZoneInfoNotFoundError, ValueError):
            log.warning("HUB_TZ=%s — нет такого пояса, сводка по Москве", settings.tz)
            self.tz = ZoneInfo("Europe/Moscow")

    # --- Telegram API ---

    async def call(self, method: str, **params: Any) -> Any:
        try:
            r = await self.http.post(f"/{method}", json={k: v for k, v in params.items() if v is not None})
        except httpx.HTTPError as e:
            # В тексте ошибки httpx бывает URL, а в нём токен — наружу только тип
            raise RuntimeError(f"{method}: {type(e).__name__}") from None
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"{method}: {data.get('description', r.status_code)}")
        return data["result"]

    async def send(self, text: str, buttons: list[list[dict]] | None = None, edit: int | None = None) -> int | None:
        markup = {"inline_keyboard": buttons} if buttons else None
        try:
            if edit:
                await self.call("editMessageText", chat_id=self.s.owner_id, message_id=edit, text=_clip(text),
                                parse_mode="HTML", reply_markup=markup)
                return edit
            msg = await self.call("sendMessage", chat_id=self.s.owner_id, text=_clip(text), parse_mode="HTML",
                                  reply_markup=markup, link_preview_options={"is_disabled": True})
            return msg["message_id"]
        except (RuntimeError, httpx.HTTPError) as e:
            log.warning("telegram send: %s", e)
            return None

    # --- жизненный цикл ---

    def start(self) -> None:
        self.tasks = [asyncio.create_task(self._poll(), name="tg-poll"),
                      asyncio.create_task(self._alerts(), name="tg-alerts")]

    async def close(self) -> None:
        for t in self.tasks:
            t.cancel()
        await self.http.aclose()
        await self.files.aclose()

    async def _poll(self) -> None:
        offset = 0
        try:
            await self.call("setMyCommands", commands=[
                {"command": "idea", "description": "Записать идею"},
                {"command": "today", "description": "Что требует внимания"},
                {"command": "week", "description": "Обзор недели"},
                {"command": "pending", "description": "Ждут подтверждения"},
                {"command": "new", "description": "Новый разговор"},
            ])
        except Exception as e:
            log.warning("telegram commands: %s", e)
        while True:
            try:
                updates = await self.call("getUpdates", offset=offset, timeout=25,
                                          allowed_updates=["message", "callback_query"])
                self.error = None
            except Exception as e:  # сеть, прокси, конфликт токена: ждём и пробуем снова
                self.error = str(e)
                log.warning("telegram getUpdates: %s", e)
                await asyncio.sleep(10)
                continue
            for u in updates:
                offset = u["update_id"] + 1
                asyncio.create_task(self._safe(self.handle(u)))

    async def _safe(self, coro) -> None:
        try:
            await coro
        except Exception:
            log.exception("telegram update")

    # --- входящие ---

    async def handle(self, u: dict) -> None:
        if q := u.get("callback_query"):
            if q.get("from", {}).get("id") == self.s.owner_id:
                await self._button(q)
            return
        msg = u.get("message") or {}
        if msg.get("from", {}).get("id") != self.s.owner_id or msg.get("chat", {}).get("type") != "private":
            return
        text = (msg.get("text") or "").strip()
        if voice := msg.get("voice") or msg.get("audio") or msg.get("video_note"):
            text = await self._voice(voice)
            if not text:
                return
        if not text:
            return
        if text in ("/start", "/help"):
            await self.send(HELP)
        elif text == "/new":
            self.history = []
            await self.send("Начали заново.")
        elif text == "/today":
            await self.send(await self._today_text())
        elif text == "/week":
            await self.send(await self._week_text())
        elif text == "/pending":
            await self._pending()
        elif m := IDEA.match(text):
            await self._idea(m.group(1).strip())
        else:
            await self._ask(text)

    async def _voice(self, voice: dict) -> str:
        try:
            f = await self.call("getFile", file_id=voice["file_id"])
            r = await self.files.get(f"/{f['file_path']}")
            r.raise_for_status()
            mime = voice.get("mime_type") or ("video/mp4" if "length" in voice else "audio/ogg")
            t = await speech.transcribe(self.services, r.content, mime)
        except (speech.SpeechError, RuntimeError, httpx.HTTPError) as e:
            await self.send(f"Не расшифровал: {html.escape(str(e))}")
            return ""
        await self.send(f"🎙 <i>{html.escape(t.text)}</i>")
        return t.text

    async def _ask(self, text: str) -> None:
        if self.llm is None:
            await self.send("Агент не настроен: нужен LLM_API_KEY.")
            return
        async with self.lock:
            await self.call("sendChatAction", chat_id=self.s.owner_id, action="typing")
            try:
                answer = await agent.ask(self.reg, self.llm, Ctx(agent.AGENT, self.db, self.services),
                                         [*self.history, {"role": "user", "content": text}])
            except LLMError as e:
                await self.send(f"Модель недоступна: {html.escape(str(e))}")
                return
            self.history = answer.messages[-HISTORY:]
            # История должна начинаться с вопроса: обрезанный хвост вызовов инструментов модель не примет
            while self.history and self.history[0].get("role") != "user":
                self.history.pop(0)
        await self.send(html.escape(answer.reply))
        for step in answer.steps:
            if step.status == "pending" and step.confirmation:
                await self._offer(step.confirmation, step.tool, step.args)

    async def _idea(self, text: str) -> None:
        if not text:
            await self.send("Что за идея? /idea текст — или голосом: «идея: …».")
            return
        short = len(text) <= IDEA_TITLE
        await self._propose("newera.idea", {"title": text} if short else
                            {"title": text[:IDEA_TITLE - 1] + "…", "note": text[:5000]})

    async def _propose(self, tool: str, args: dict) -> None:
        """Запись по слову из чата, без модели. Тоже через кнопку: голос мог расшифроваться не так."""
        try:
            out = await self.reg.run(tool, args, Ctx(BOT, self.db, self.services))
        except ToolNotFound:
            await self.send("Этот проект к хабу не подключён.")
            return
        except ToolInputError:
            await self.send("Не получилось: неверные аргументы.")
            return
        if out.confirmation:
            await self._offer(out.confirmation, tool, args)

    async def _offer(self, cid: str, tool: str, args: dict) -> None:
        try:
            title = self.reg.get(tool).title
        except ToolNotFound:
            title = tool
        shown = " · ".join(f"{k}: {v}" for k, v in args.items())
        await self.send(f"<b>{html.escape(title)}</b>" + (f"\n{html.escape(shown)}" if shown else ""), [[
            {"text": "Подтвердить", "callback_data": f"ok:{cid}"},
            {"text": "Отклонить", "callback_data": f"no:{cid}"},
        ]])

    async def _button(self, q: dict) -> None:
        action, _, cid = (q.get("data") or "").partition(":")
        message = q.get("message") or {}
        await self.call("answerCallbackQuery", callback_query_id=q["id"])
        if action == "b":
            await self._alert_button(cid)
            return
        if action not in ("ok", "no"):
            return
        try:
            out = await self.reg.decide(cid, action == "ok", Ctx(OWNER, self.db, self.services))
        except ToolNotFound:
            await self.send("Уже решено.", edit=message.get("message_id"))
            return
        head = (message.get("text") or "").split("\n")[0]
        if action == "no":
            result = "Отклонено"
        elif out.status == "error":
            result = f"Не вышло: {out.error}"
        else:
            result = "Готово"
        await self.send(f"{html.escape(head)}\n{html.escape(result)}", edit=message.get("message_id"))

    async def _alert_button(self, token: str) -> None:
        """Кнопка под тревогой orcestr: тишина — сразу (нажатие и есть решение), логи — показать, рестарт — спросить."""
        orc = self.services.get(orcestr.ID)
        try:
            if orc is None:
                raise ServiceError("orcestr не подключён")
            p = await orc.get(f"/api/tg-buttons/{token}")
        except ServiceError:
            await self.send("Кнопка устарела.")
            return
        owner = Ctx(OWNER, self.db, self.services)
        action, scope = p.get("a"), str(p.get("scope") or "")
        if action == "mute" and scope.startswith("alert:"):
            minutes = int(p.get("m") or 60)
            out = await self.reg.run("orcestr.mute", {"key": scope.removeprefix("alert:"), "minutes": minutes}, owner)
            label = html.escape(str(p.get("label") or ""))
            await self.send(f"🔕 {minutes} мин: {label}" if out.status == "done"
                            else f"Не вышло: {html.escape(out.error or '')}")
        elif action == "logs":
            out = await self.reg.run("orcestr.tail", {"server": p.get("s"), "service": p.get("v"), "tail": LOG_LINES},
                                     owner)
            if out.status != "done":
                await self.send(f"Не вышло: {html.escape(out.error or '')}")
                return
            text = "\n".join(line["text"] for line in out.result) or "пусто"
            # Хвост важнее: режем начало, чтобы влезло в сообщение
            await self.send(f"<b>{html.escape(str(p.get('v')))}</b>\n<pre>{html.escape(text[-3500:])}</pre>")
        elif action == "restart":
            await self._propose("orcestr.restart", {"server": p.get("s"), "service": p.get("v")})

    async def _pending(self) -> None:
        rows = (await self.reg.run("hub.pending", {}, Ctx(OWNER, self.db, self.services))).result or []
        if not rows:
            await self.send("Ничего не ждёт.")
        for row in rows:
            await self._offer(row["id"], row["tool"], row["args"])

    async def _week_text(self) -> str:
        """Последний обзор, если он про эту неделю; иначе — цифры последних 7 дней без модели."""
        last = await week.reviews(self.db, 1)
        today = datetime.now(self.tz).date()
        if last and (today - date.fromisoformat(last[0].end)).days < 7:
            return week.render(last[0], self.s.public_url)
        data = await week.week(self.reg, self.db, today, self.tz)
        return f"<b>Последние 7 дней</b>\n{html.escape(week.plain(data))}"

    async def _feed(self) -> list[FeedItem]:
        out = await self.reg.run("hub.today", {}, Ctx(OWNER, self.db, self.services))
        return [FeedItem(**i) for i in out.result or []]

    async def _today_text(self) -> str:
        items = await self._feed()
        if not items:
            return "Всё спокойно."
        return "\n".join(self._line(i) for i in items[:30])

    def _line(self, i: FeedItem) -> str:
        mark = {"critical": "🔴", "warning": "🟡", "info": "·"}[i.level]
        link = f' <a href="{self.s.public_url}{i.href}">↗</a>' if self.s.public_url and i.href else ""
        detail = f"\n{html.escape(i.detail)}" if i.detail else ""
        return f"{mark} <b>{html.escape(i.title)}</b>{detail}{link}"

    # --- утренняя сводка ---

    async def _digest_text(self, now: datetime) -> str:
        owner = Ctx(OWNER, self.db, self.services)
        items = await self._feed()
        lines = [self._line(i) for i in items[:30]] or ["Всё спокойно."]
        # Сорванная ночь уже в ленте; удачную лента не показывает — а утром приятно знать
        last = await night.recent(self.db, 1)
        if last and last[0].goal_met and time.time() - last[0].received_at < 36 * 3600:
            lines.append(f"· Ночь: {last[0].evening_minutes} мин после отбоя — в цель, стрик {last[0].streak}")
        pending = (await self.reg.run("hub.pending", {}, owner)).result or []
        if pending:
            lines.append(f"Ждут подтверждения: {len(pending)} — /pending")
        return f"<b>{WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]}</b>\n" + "\n".join(lines)

    async def check_digest(self, now: datetime | None = None) -> bool:
        """Раз в день, в заданный час по своим часам: «Сегодня» одним сообщением. Возвращает, отправлена ли."""
        if self.s.digest is None:
            return False
        now = now or datetime.now(self.tz)
        if not self.s.digest <= now.hour * 60 + now.minute < self.s.digest + DIGEST_WINDOW:
            return False
        today = now.date().isoformat()
        got = await self.db.get_state(DIGEST)
        if got and got[0] == today:
            return False
        await self.db.put_state(DIGEST, today)
        await self.send(await self._digest_text(now))
        return True

    # --- тревоги ---

    async def check_alerts(self) -> int:
        """Новые тревоги — владельцу. Возвращает, сколько отправлено."""
        now = time.time()
        got = await self.db.get_state(SENT)
        sent: dict[str, float] = got[0] if got else {}
        items = [i for i in await self._feed() if i.level != "info" and i.source not in self.s.quiet]
        current = {_key(i): i for i in items}
        new = [i for k, i in current.items() if k not in sent]
        for i in new:
            await self.send(self._line(i))
        # Помним то, что ещё висит, и недавно ушедшее — чтобы мигающая тревога не слала каждую минуту
        sent = {k: (now if k in current else at) for k, at in {**sent, **{k: now for k in current}}.items()
                if k in current or now - at < SENT_KEEP}
        await self.db.put_state(SENT, sent)
        return len(new)

    async def _alerts(self) -> None:
        first = True
        while True:
            try:
                if first:
                    # Первый запуск бота: то, что висит уже сейчас, не шлём пачкой — только новое
                    if await self.db.get_state(SENT) is None:
                        await self.db.put_state(SENT, {_key(i): time.time() for i in await self._feed()})
                    first = False
                await self.check_alerts()
            except Exception:
                log.exception("telegram alerts")
            try:
                await self.check_digest()
            except Exception:
                log.exception("telegram digest")
            await asyncio.sleep(ALERT_EVERY)
