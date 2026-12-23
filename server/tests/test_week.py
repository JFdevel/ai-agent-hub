"""Память хаба: замеры модулей по дням, неделя против прошлой, обзор раз в неделю — один раз и в Telegram."""

import json
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
from fastapi.testclient import TestClient

from hub.config import LLMSettings
from hub.llm import LLM
from hub.modules import week
from hub.tools import Ctx, Gauge
from test_agent import FakeModel
from test_modules import client, fakes, run  # noqa: F401 — фикстуры

MSK = ZoneInfo("Europe/Moscow")


def put(c: TestClient, day: str, key: str, value: float, better: str | None = "down", title: str = "Долгов по учёбе"):
    c.portal.call(c.app_.state.db.run,
                  "INSERT INTO daily (date, key, title, value, better, at) VALUES (?, ?, ?, ?, ?, 0)",
                  day, key, title, value, better)


def put_night(c: TestClient, day: str, minutes: int, met: bool):
    c.portal.call(c.app_.state.db.run,
                  "INSERT INTO nights (date, total_minutes, evening_minutes, goal_minutes, goal_met, streak, xp, "
                  "freeze_used, apps, received_at) VALUES (?, 100, ?, 30, ?, 0, 0, 0, '[]', 0)", day, minutes, met)


def test_snapshot_collects_every_module_and_survives_a_broken_one(client: TestClient):
    reg = client.app_.state.registry

    @reg.gauge("broken")
    async def broken(ctx):
        raise RuntimeError("лежит")

    @reg.gauge("fake")
    async def fake(ctx):
        return [Gauge(key="fake.x", title="Икс", value=1)]

    today = datetime.now(MSK).date().isoformat()
    ctx = Ctx(week.MEMORY, client.app_.state.db, client.app_.state.services)
    assert client.portal.call(week.snapshot, reg, ctx, today) > 0
    # Второй замер за день — перезаписывает итог дня, а не добавляет
    client.portal.call(week.snapshot, reg, ctx, today)

    history = {s["key"]: s for s in run(client, "week.history", {"days": 7})["result"]}
    assert {k: v["points"][-1]["value"] for k, v in history.items()} == {
        "fake.x": 1, "hub.attention": 2, "hub.pending": 0,
        "newera.active": 1, "newera.decisions": 1, "newera.ideas": 0, "newera.no_next": 0, "newera.steps": 1,
        # Одна тревога заглушена на весь сервис — не считается
        "orcestr.alerts": 1,
    }
    assert all(len(s["points"]) == 1 for s in history.values())
    assert history["newera.no_next"]["better"] == "down"
    only = run(client, "week.history", {"days": 7, "key": "orcestr.alerts"})["result"]
    assert [s["key"] for s in only] == ["orcestr.alerts"]


def test_week_against_the_previous_one(client: TestClient):
    put(client, "2026-11-02", "study.debts", 6)
    put(client, "2026-11-05", "study.debts", 5)  # итог прошлой недели — последний её замер
    put(client, "2026-11-10", "study.debts", 4)
    put(client, "2026-11-14", "study.debts", 3)
    put(client, "2026-11-14", "newera.steps", 7, better="up", title="Шагов")  # прошлой недели нет — сравнивать не с чем
    put(client, "2026-10-01", "old", 1)  # давнее в неделю не попадает
    put_night(client, "2026-11-04", 50, False)
    put_night(client, "2026-11-11", 20, True)
    put_night(client, "2026-11-12", 10, True)
    sunday = datetime(2026, 11, 15, 12, 0, tzinfo=MSK).timestamp()
    db = client.app_.state.db
    client.portal.call(db.audit, "owner", "newera.idea", {}, "done")
    client.portal.call(db.run, "UPDATE audit SET at = ?", sunday)
    client.portal.call(db.audit, "owner", "newera.projects", {}, "done")  # чтение — не «сделано»
    client.portal.call(db.audit, "owner", "week.review_now", {}, "done")  # и сам обзор тоже

    w = client.portal.call(week.week, client.app_.state.registry, db, date(2026, 11, 15), MSK)
    assert (w.start, w.end) == ("2026-11-09", "2026-11-15")
    changes = {c.key: c for c in w.changes}
    assert set(changes) == {"study.debts", "newera.steps", week.NIGHT_KEY}
    debts = changes["study.debts"]
    assert (debts.before, debts.now, debts.low, debts.high, debts.verdict) == (5, 3, 3, 4, "better")
    assert (changes["newera.steps"].before, changes["newera.steps"].verdict) == (None, None)
    # Ночи — за день: неделя — среднее
    assert (changes[week.NIGHT_KEY].before, changes[week.NIGHT_KEY].now) == (50, 15)
    assert (w.nights.nights, w.nights.met) == (2, 2)
    assert [(d.tool, d.count) for d in w.done] == [("newera.idea", 1)]
    assert "✓ Долгов по учёбе: 5 → 3" in week.plain(w)


def test_review_once_a_week_and_to_telegram(client: TestClient):
    put(client, "2026-11-05", "study.debts", 5)
    put(client, "2026-11-14", "study.debts", 3)
    model = FakeModel([{"role": "assistant", "content": "Долги: 5 → 3.\nНа неделю: закрыть физику."}])
    services = {**client.app_.state.services, "llm": LLM(LLMSettings("http://llm/v1", "k", "deepseek"),
                                                         transport=httpx.MockTransport(model))}
    settings = client.app_.state.settings
    sent: list[str] = []

    async def notify(text):
        sent.append(text)

    m = week.Memory(client.app_.state.registry, client.app_.state.db, services, settings, notify)
    assert settings.review == (6, 20 * 60)
    client.portal.call(m.tick, datetime(2026, 11, 15, 19, 59, tzinfo=MSK))
    assert sent == []
    client.portal.call(m.tick, datetime(2026, 11, 15, 20, 5, tzinfo=MSK))
    client.portal.call(m.tick, datetime(2026, 11, 15, 21, 0, tzinfo=MSK))
    assert sent == ["<b>Неделя 09.11–15.11</b>\nДолги: 5 → 3.\nНа неделю: закрыть физику."]
    # Модели — только данные недели, без инструментов
    body = model.requests[0]
    assert "tools" not in body and body["messages"][0]["content"] == week.SYSTEM
    # Замер тика лёг в 15-е — рядом с долгами в данных и цифры проектов
    changes = {c["key"]: c for c in json.loads(body["messages"][1]["content"])["changes"]}
    assert changes["study.debts"]["now"] == 3 and "newera.active" in changes

    reviews = run(client, "week.reviews")["result"]
    assert [(r["week"], r["end"], r["model"]) for r in reviews] == [("2026-11-09", "2026-11-15", "deepseek")]


def test_due():
    at = (6, 20 * 60)
    assert week.due(datetime(2026, 11, 15, 19, 59, tzinfo=MSK), at) is None  # прошлый обзор — неделю назад
    assert week.due(datetime(2026, 11, 15, 20, 0, tzinfo=MSK), at) == date(2026, 11, 15)
    # Хаб лежал в воскресенье вечером — допишет утром в понедельник, но не во вторник
    assert week.due(datetime(2026, 11, 16, 9, 0, tzinfo=MSK), at) == date(2026, 11, 15)
    assert week.due(datetime(2026, 11, 17, 9, 0, tzinfo=MSK), at) is None


def test_review_now_without_model(client: TestClient):
    out = run(client, "week.review_now")
    assert out["status"] == "error" and "нет данных" in out["error"]
    put(client, datetime.now(MSK).date().isoformat(), "study.debts", 2)
    out = run(client, "week.review_now")["result"]
    assert out["model"] is None and out["text"] == "· Долгов по учёбе: — → 2"
    assert time.time() - out["created_at"] < 60
