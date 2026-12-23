"""Настройки из переменных окружения. Всё необязательное имеет рабочее значение по умолчанию."""

import os
from dataclasses import dataclass
from pathlib import Path


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Remote:
    url: str
    login: str
    password: str
    # Полный интерфейс проекта для человека (пока его экраны переносятся в хаб)
    web: str | None = None

    @classmethod
    def from_env(cls, prefix: str) -> "Remote | None":
        url = os.environ.get(f"{prefix}_URL")
        if not url:
            return None
        return cls(
            url, os.environ.get(f"{prefix}_LOGIN", ""), os.environ.get(f"{prefix}_PASSWORD", ""),
            os.environ.get(f"{prefix}_WEB") or None,
        )


@dataclass(frozen=True)
class BotAPI:
    """JSON-API бота для хаба: адрес в сети compose и общий с ботом токен."""

    url: str
    token: str

    @classmethod
    def from_env(cls, prefix: str) -> "BotAPI | None":
        url, token = os.environ.get(f"{prefix}_URL"), os.environ.get(f"{prefix}_TOKEN")
        return cls(url, token) if url and token else None


@dataclass(frozen=True)
class LLMSettings:
    url: str
    key: str
    model: str
    thinking: bool = False
    # Облачный whisper — запасной, когда ПК выключен
    speech_model: str = "openai/whisper-large-v3"

    @classmethod
    def from_env(cls) -> "LLMSettings | None":
        key = os.environ.get("LLM_API_KEY")
        if not key:
            return None
        return cls(
            url=os.environ.get("LLM_BASE_URL", "https://foundation-models.api.cloud.ru/v1"),
            key=key,
            model=os.environ.get("LLM_MODEL", "deepseek-ai/DeepSeek-V4-Flash"),
            thinking=_bool(os.environ.get("LLM_THINKING"), False),
            speech_model=os.environ.get("SPEECH_MODEL") or "openai/whisper-large-v3",
        )


def _clock(value: str) -> int | None:
    """«09:00» → минуты от полуночи; всё остальное (off, пусто) — выключено."""
    h, _, m = value.strip().partition(":")
    if h.isdigit() and m.isdigit() and int(h) < 24 and int(m) < 60:
        return int(h) * 60 + int(m)
    return None


DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _weekly(value: str) -> tuple[int, int] | None:
    """«sun 20:00» → (6, 1200): день недели с понедельника и минуты от полуночи; off — выключено."""
    day, _, clock = value.strip().lower().partition(" ")
    minutes = _clock(clock)
    return (DAYS.index(day), minutes) if day in DAYS and minutes is not None else None


@dataclass(frozen=True)
class TelegramSettings:
    token: str
    owner_id: int
    proxy: str | None = None
    # Ссылки ↗ в тревогах
    public_url: str | None = None
    # Источники «Сегодня», о которых бот не напоминает (их тревоги уже шлёт свой бот, например orcestr)
    quiet: frozenset[str] = frozenset()
    # Утренняя сводка: минуты от полуночи по часам tz; None — не присылать
    digest: int | None = None
    tz: str = "Europe/Moscow"

    @classmethod
    def from_env(cls) -> "TelegramSettings | None":
        token, owner = os.environ.get("HUB_TG_TOKEN"), (os.environ.get("HUB_TG_OWNER_ID") or "").strip()
        if not token or not owner.lstrip("-").isdigit():
            return None
        quiet = frozenset(s.strip() for s in os.environ.get("HUB_TG_QUIET", "").split(",") if s.strip())
        return cls(token, int(owner), os.environ.get("HUB_TG_PROXY") or None,
                   (os.environ.get("HUB_PUBLIC_URL") or "").rstrip("/") or None, quiet,
                   _clock(os.environ.get("HUB_TG_DIGEST", "09:00")), os.environ.get("HUB_TZ") or "Europe/Moscow")


@dataclass(frozen=True)
class Settings:
    data: Path
    host: str
    port: int
    web_dist: Path | None
    # Cookie только по HTTPS. Локально (http://127.0.0.1) выключается.
    secure_cookie: bool
    owner_login: str | None
    owner_password: str | None
    # Единый вход: cookie на весь домен (example.com), чтобы Caddy пускал на соседние сайты
    # только вошедших в хаб (forward_auth → /api/auth/check). Без него — cookie только для хаба
    cookie_domain: str | None = None
    # Куда отправлять на вход с соседних сайтов, например https://hub.example.com
    public_url: str | None = None
    # Проекты. Модуль включается, когда задан его адрес
    newera: Remote | None = None
    orcestr: Remote | None = None
    # Боты: кружочки (tgbotvieomassange admin/api.py) и пересказ чата (summarizetgbot bot/api.py)
    circles: BotAPI | None = None
    summary: BotAPI | None = None
    # Агент. Без ключа его нет
    llm: LLMSettings | None = None
    # Узел на ПК: sha256 его токена (сам токен — только на ПК). Без него узла нет
    node_token_sha256: str | None = None
    # MCP (/mcp): sha256 bearer-токена клиента. Без него /mcp отвечает 401
    mcp_token_sha256: str | None = None
    # Бот хаба в Telegram. Без токена и владельца его нет
    telegram: TelegramSettings | None = None
    # Память: день замеров и недельный обзор — по этим часам
    tz: str = "Europe/Moscow"
    # Недельный обзор: (день недели с понедельника, минуты от полуночи); None — не писать
    review: tuple[int, int] | None = (6, 20 * 60)

    @property
    def db_path(self) -> Path:
        return self.data / "hub.db"

    @classmethod
    def from_env(cls) -> "Settings":
        web = os.environ.get("HUB_WEB_DIST")
        return cls(
            data=Path(os.environ.get("HUB_DATA", "data")),
            host=os.environ.get("HUB_HOST", "127.0.0.1"),
            port=int(os.environ.get("HUB_PORT", "8100")),
            web_dist=Path(web) if web else None,
            secure_cookie=_bool(os.environ.get("HUB_SECURE_COOKIE"), True),
            owner_login=os.environ.get("HUB_OWNER_LOGIN") or None,
            owner_password=os.environ.get("HUB_OWNER_PASSWORD") or None,
            cookie_domain=os.environ.get("HUB_COOKIE_DOMAIN") or None,
            public_url=(os.environ.get("HUB_PUBLIC_URL") or "").rstrip("/") or None,
            newera=Remote.from_env("NEWERA"),
            orcestr=Remote.from_env("ORCESTR"),
            circles=BotAPI.from_env("CIRCLES"),
            summary=BotAPI.from_env("SUMMARY"),
            llm=LLMSettings.from_env(),
            node_token_sha256=(os.environ.get("HUB_NODE_TOKEN_SHA256") or "").strip().lower() or None,
            mcp_token_sha256=(os.environ.get("HUB_MCP_TOKEN_SHA256") or "").strip().lower() or None,
            telegram=TelegramSettings.from_env(),
            tz=os.environ.get("HUB_TZ") or "Europe/Moscow",
            review=_weekly(os.environ.get("HUB_REVIEW", "sun 20:00")),
        )
