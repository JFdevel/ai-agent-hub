"""Ночник: привязка QR-ссылкой, приём ночей по токену телефона, повторная отправка перезаписывает."""

from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.config import Settings
from hub.modules import night
from test_modules import PASSWORD

NIGHT = {"date": "2026-11-03", "total_minutes": 300, "evening_minutes": 41, "goal_minutes": 30, "goal_met": False,
         "streak": 0, "xp": 0, "freeze_used": False,
         "apps": [{"package": "org.telegram.messenger", "category": "SOCIAL", "evening_minutes": 30, "total_minutes": 90}]}


@pytest.fixture
def hub(tmp_path: Path):
    settings = Settings(data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False, owner_login="me",
                        owner_password=PASSWORD, public_url="https://hub.test")
    with TestClient(create_app(settings, services={night.ID: night.Conf(public_url="https://hub.test")}),
                    headers={"X-Hub": "1"}) as c:
        assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200
        yield c


def tool(c, name, args=None):
    return c.post(f"/api/tools/{name}", json=args or {}).json()


def phone(c, token, nights):
    return c.post("/api/ingest/night", json={"nights": nights}, headers={"Authorization": f"Bearer {token}"})


def test_pair_then_ingest(hub: TestClient):
    assert phone(hub, "x", [NIGHT]).status_code == 401
    assert tool(hub, "night.status")["result"]["paired"] is False
    pairing = tool(hub, "night.pair")["result"]
    link = urlparse(pairing["link"])
    assert (link.scheme, link.netloc) == ("nochnik", "hub") and pairing["qr"].startswith("data:image/svg+xml")
    q = parse_qs(link.query)
    assert q["url"] == ["https://hub.test"]
    token = q["token"][0]

    assert phone(hub, token, [NIGHT]).json() == {"saved": 1}
    assert phone(hub, token, [{**NIGHT, "evening_minutes": 45}, {**NIGHT, "date": "2026-11-02", "goal_met": True}]).json() == {"saved": 2}
    got = tool(hub, "night.nights", {"days": 7})["result"]
    assert [(n["date"], n["evening_minutes"]) for n in got] == [("2026-11-03", 45), ("2026-11-02", 41)]
    assert got[0]["apps"][0]["package"] == "org.telegram.messenger"
    feed = [f["title"] for f in tool(hub, "hub.today")["result"] if f["source"] == "night"]
    assert feed == ["Ночь: 45 мин в телефоне после отбоя, цель 30"]

    # Новый QR — старый телефон отрезан
    tool(hub, "night.pair")
    assert phone(hub, token, [NIGHT]).status_code == 401
    assert phone(hub, token, []).status_code == 401


def test_bad_night_is_rejected(hub: TestClient):
    token = parse_qs(urlparse(tool(hub, "night.pair")["result"]["link"]).query)["token"][0]
    assert phone(hub, token, [{**NIGHT, "date": "вчера"}]).status_code == 422
    assert phone(hub, token, [{**NIGHT, "evening_minutes": -1}]).status_code == 422


def test_summary_shows_which_evenings_slip(hub: TestClient):
    token = parse_qs(urlparse(tool(hub, "night.pair")["result"]["link"]).query)["token"][0]
    app = NIGHT["apps"][0]
    nights = [
        {**NIGHT, "date": "2026-11-02", "evening_minutes": 10, "goal_met": True, "streak": 1, "apps": []},  # пн
        {**NIGHT, "date": "2026-11-03", "evening_minutes": 40, "streak": 0},  # вт
        {**NIGHT, "date": "2026-11-10", "evening_minutes": 60, "streak": 0, "apps": [{**app, "evening_minutes": 50}]},  # вт
    ]
    assert phone(hub, token, nights).json() == {"saved": 3}
    s = tool(hub, "night.summary")["result"]
    assert (s["nights"], s["met"], s["evening_minutes"], s["streak"]) == (3, 1, 37, 0)
    assert s["weekdays"] == [{"day": "пн", "nights": 1, "met": 1, "evening_minutes": 10},
                             {"day": "вт", "nights": 2, "met": 0, "evening_minutes": 50}]
    assert s["apps"] == [{"package": "org.telegram.messenger", "evening_minutes": 80}]
    assert tool(hub, "night.summary", {"days": 1})["result"]["nights"] == 1
