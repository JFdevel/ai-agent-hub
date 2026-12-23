"""Бот хаба в Telegram против поддельного Bot API: чужим молчит, агент отвечает, запись — по кнопке, тревоги — один раз,
сводка — раз в утро, идея и кнопки тревог orcestr — без модели."""

import json
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.clients import Newera, Orcestr
from hub.config import LLMSettings, Remote, Settings, TelegramSettings
from hub.llm import LLM
from hub.telegram import Telegram
from hub.tools import FeedItem
from test_agent import FakeModel, call
from test_modules import PASSWORD, FakeNewera, FakeOrcestr

OWNER = 42


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.next_id = 100

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/file/"):
            return httpx.Response(200, content=b"OggS-voice")
        method = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content) if req.content else {}
        self.sent.append((method, body))
        if method == "sendMessage":
            self.next_id += 1
            return httpx.Response(200, json={"ok": True, "result": {"message_id": self.next_id}})
        if method == "getFile":
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/1.oga"}})
        return httpx.Response(200, json={"ok": True, "result": True})

    def texts(self) -> list[str]:
        return [b["text"] for m, b in self.sent if m in ("sendMessage", "editMessageText")]


@pytest.fixture
def setup(tmp_path: Path):
    settings = Settings(data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
                        owner_login="me", owner_password=PASSWORD)
    with TestClient(create_app(settings, services={})) as c:
        yield c


@pytest.fixture
def full(tmp_path: Path):
    """Хаб с newera и orcestr: бот ходит в них теми же инструментами."""
    remote = Remote("http://fake", "hub", "pw")
    settings = Settings(data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
                        owner_login="me", owner_password=PASSWORD, newera=remote, orcestr=remote)
    newera, orcestr = FakeNewera(), Buttons()
    services = {"newera": Newera("http://newera", "me", "pw", transport=httpx.MockTransport(newera)),
                "orcestr": Orcestr("http://orcestr", "hub", "pw", transport=httpx.MockTransport(orcestr))}
    with TestClient(create_app(settings, services=services)) as c:
        yield c, newera, orcestr


class Buttons(FakeOrcestr):
    """orcestr помнит, что значит каждая кнопка под его тревогой."""

    known = {
        "m1": {"a": "mute", "scope": "alert:down:tgbots:tgbot", "m": 60, "label": "Кружочки упали"},
        "l1": {"a": "logs", "s": "tgbots", "v": "summarizetgbot"},
        "r1": {"a": "restart", "s": "tgbots", "v": "summarizetgbot"},
    }

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.startswith("/api/tg-buttons/") and req.headers.get("cookie"):
            payload = self.known.get(req.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, json=payload) if payload else httpx.Response(404, json={"detail": "кнопка устарела"})
        return super().__call__(req)


def press(data: str, text: str = "") -> dict:
    return {"update_id": 9, "callback_query": {"id": "q", "from": {"id": OWNER}, "data": data,
                                                "message": {"message_id": 102, "text": text}}}


def keyboard(tg: "FakeTelegram") -> list[dict]:
    return [b for m, b in tg.sent if m == "sendMessage" and b.get("reply_markup")][-1]["reply_markup"]["inline_keyboard"][0]


def bot(c: TestClient, script: list[dict] | None = None, services: dict | None = None, quiet=frozenset(),
        digest: int | None = None):
    tg = FakeTelegram()
    llm = LLM(LLMSettings("http://llm/v1", "k", "m"), transport=httpx.MockTransport(FakeModel(script))) if script is not None else None
    b = Telegram(TelegramSettings("T", OWNER, public_url="https://hub.test", quiet=quiet, digest=digest),
                 c.app.state.registry,
                 c.app.state.db, services if services is not None else c.app.state.services, llm,
                 transport=httpx.MockTransport(tg))
    return b, tg


def msg(text: str = "", sender: int = OWNER, **extra) -> dict:
    return {"update_id": 1, "message": {"from": {"id": sender}, "chat": {"id": sender, "type": "private"}, "text": text, **extra}}


def test_strangers_get_silence(setup: TestClient):
    b, tg = bot(setup, [])
    setup.portal.call(b.handle, msg("/start", sender=7))
    setup.portal.call(b.handle, {"update_id": 2, "callback_query": {"id": "q", "from": {"id": 7}, "data": "ok:x"}})
    assert tg.sent == []
    setup.portal.call(b.handle, msg("/start"))
    assert "агент" in tg.texts()[0]


def test_agent_write_waits_for_the_button(setup: TestClient):
    done: list = []

    @setup.app.state.registry.tool("test.poke", "Ткнуть", "write")
    async def poke(ctx) -> dict:
        done.append(ctx.actor)
        return {"ok": True}

    b, tg = bot(setup, [
        {"role": "assistant", "content": "", "tool_calls": [call("test__poke", {})]},
        {"role": "assistant", "content": "Предложил ткнуть."},
    ])
    setup.portal.call(b.handle, msg("ткни"))
    assert done == [] and tg.texts()[:2] == ["Предложил ткнуть.", "<b>Ткнуть</b>"]
    buttons = [bb for m, bb in tg.sent if m == "sendMessage"][-1]["reply_markup"]["inline_keyboard"][0]
    assert [x["text"] for x in buttons] == ["Подтвердить", "Отклонить"]
    press = {"update_id": 3, "callback_query": {"id": "q", "from": {"id": OWNER}, "data": buttons[0]["callback_data"],
                                                 "message": {"message_id": 102, "text": "Ткнуть"}}}
    setup.portal.call(b.handle, press)
    assert done == ["agent"] and tg.texts()[-1] == "Ткнуть\nГотово"
    setup.portal.call(b.handle, press)
    assert tg.texts()[-1] == "Уже решено."
    assert b.history[0]["role"] == "user"


def test_voice_is_transcribed_then_asked(setup: TestClient):
    class Cloud:
        model = "whisper"

        async def transcribe(self, audio, mime, language):
            assert (audio, mime) == (b"OggS-voice", "audio/ogg")
            return "что с ботами"

    b, tg = bot(setup, [{"role": "assistant", "content": "Все живы."}], services={"speech": Cloud()})
    setup.portal.call(b.handle, msg(voice={"file_id": "f1", "duration": 2}))
    assert tg.texts() == ["🎙 <i>что с ботами</i>", "Все живы."]


def test_alerts_once(setup: TestClient):
    reg = setup.app.state.registry
    items = [FeedItem(source="orcestr", level="critical", title="tgbot упал", href="/orcestr"),
             FeedItem(source="study", level="warning", title="Иванов: Физика"),
             FeedItem(source="newera", level="info", title="следующий шаг")]

    @reg.feed("fake")
    async def feed(ctx):
        return list(items)

    b, tg = bot(setup, [], quiet=frozenset({"study"}))
    assert setup.portal.call(b.check_alerts) == 1
    assert tg.texts() == ['🔴 <b>tgbot упал</b> <a href="https://hub.test/orcestr">↗</a>']
    assert setup.portal.call(b.check_alerts) == 0
    items.pop(0)
    assert setup.portal.call(b.check_alerts) == 0
    setup.portal.call(b.handle, msg("/today"))
    assert "Иванов: Физика" in tg.texts()[-1] and "следующий шаг" in tg.texts()[-1]


def test_digest_once_a_morning(setup: TestClient):
    @setup.app.state.registry.feed("fake")
    async def feed(ctx):
        return [FeedItem(source="study", level="warning", title="Иванов: Физика")]

    night = ("INSERT INTO nights (date, total_minutes, evening_minutes, goal_minutes, goal_met, streak, xp, freeze_used, "
             "apps, received_at) VALUES ('2026-11-09', 200, 12, 30, 1, 5, 0, 0, '[]', ?)")
    setup.portal.call(setup.app.state.db.run, night, time.time())
    msk = ZoneInfo("Europe/Moscow")
    b, tg = bot(setup, digest=9 * 60)
    assert setup.portal.call(b.check_digest, datetime(2026, 11, 10, 8, 59, tzinfo=msk)) is False
    assert setup.portal.call(b.check_digest, datetime(2026, 11, 10, 9, 5, tzinfo=msk)) is True
    assert tg.texts() == ["<b>Вторник, 10 ноября</b>\n🟡 <b>Иванов: Физика</b>\n"
                          "· Ночь: 12 мин после отбоя — в цель, стрик 5"]
    assert setup.portal.call(b.check_digest, datetime(2026, 11, 10, 9, 6, tzinfo=msk)) is False
    # Хаб лежал всё утро — днём сводку уже не шлём
    assert setup.portal.call(b.check_digest, datetime(2026, 11, 11, 12, 30, tzinfo=msk)) is False
    assert setup.portal.call(b.check_digest, datetime(2026, 11, 12, 9, 0, tzinfo=msk)) is True
    off, tg2 = bot(setup)
    assert setup.portal.call(off.check_digest, datetime(2026, 11, 13, 9, 0, tzinfo=msk)) is False and tg2.sent == []


def test_idea_without_the_model(full):
    c, newera, _ = full

    class Cloud:
        model = "whisper"

        async def transcribe(self, audio, mime, language):
            return "Идея: " + "очень длинная мысль " * 20

    b, tg = bot(c, services={**c.app.state.services, "speech": Cloud()})
    c.portal.call(b.handle, msg("/idea"))
    assert "Что за идея" in tg.texts()[-1]
    c.portal.call(b.handle, msg("/idea Бот для заметок"))
    assert tg.texts()[-1] == "<b>Новая идея</b>\ntitle: Бот для заметок" and newera.ideas == []
    c.portal.call(b.handle, press(keyboard(tg)[0]["callback_data"], "Новая идея"))
    assert [i["title"] for i in newera.ideas] == ["Бот для заметок"] and tg.texts()[-1] == "Новая идея\nГотово"

    c.portal.call(b.handle, msg(voice={"file_id": "f1", "duration": 9}))
    c.portal.call(b.handle, press(keyboard(tg)[0]["callback_data"], "Новая идея"))
    long = newera.ideas[-1]
    assert len(long["title"]) == 200 and long["title"].endswith("…") and long["note"].startswith("очень длинная")
    # «идеи покажи» — обычный вопрос агенту, а агента здесь нет
    c.portal.call(b.handle, msg("идеи покажи"))
    assert "Агент не настроен" in tg.texts()[-1]


def test_orcestr_alert_buttons(full):
    c, _, orcestr = full
    b, tg = bot(c)
    c.portal.call(b.handle, press("b:m1"))
    assert orcestr.actions == [{"scope": "alert:down:tgbots:tgbot", "minutes": 60}]
    assert tg.texts()[-1] == "🔕 60 мин: Кружочки упали"

    c.portal.call(b.handle, press("b:l1"))
    assert tg.texts()[-1] == "<b>summarizetgbot</b>\n<pre>started</pre>"

    c.portal.call(b.handle, press("b:r1"))
    assert tg.texts()[-1].startswith("<b>Перезапустить сервис</b>") and len(orcestr.actions) == 1
    c.portal.call(b.handle, press(keyboard(tg)[0]["callback_data"], "Перезапустить сервис"))
    assert orcestr.actions[-1] == {"action": "compose.restart", "target": "summarizetgbot"}

    c.portal.call(b.handle, press("b:gone"))
    assert tg.texts()[-1] == "Кнопка устарела."


def test_week_command(setup: TestClient):
    b, tg = bot(setup)
    setup.portal.call(b.handle, msg("/week"))
    assert tg.texts() == ["<b>Последние 7 дней</b>\nДанных за неделю нет."]
    today = datetime.now(ZoneInfo("Europe/Moscow")).date()
    setup.portal.call(setup.app.state.db.run, "INSERT INTO reviews (week, text, data, model, created_at) "
                      "VALUES (?, 'Неделя <ровная>', ?, 'm', 0)", "2026-01-01",
                      json.dumps({"start": "2026-01-01", "end": today.isoformat(), "changes": [], "nights": None,
                                  "done": []}))
    setup.portal.call(b.handle, msg("/week"))
    assert tg.texts()[-1].endswith("Неделя &lt;ровная&gt;\n<a href=\"https://hub.test/week\">↗</a>")
