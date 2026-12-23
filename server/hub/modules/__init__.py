"""Модули хаба. Каждый объявляет:

- enabled(settings) — включён ли (обычно: задан ли адрес проекта);
- register(reg) — свои инструменты и ленту «Сегодня»;
- необязательно ID, TITLE — раздел в сайдбаре, и connect(settings) — клиент проекта в ctx.services[ID];
- необязательно router — HTTP-маршруты сверх инструментов (то, что не JSON: например, скачать файл).

Новый проект = новый файл здесь + строка в MODULES.
"""

from typing import Any

from ..config import Settings
from ..tools import Registry
from . import bots, core, newera, night, node, orcestr, study, week

# Порядок — порядок разделов в сайдбаре
MODULES = [core, week, newera, study, bots, night, orcestr, node]


def enabled(settings: Settings) -> list[Any]:
    return [m for m in MODULES if m.enabled(settings)]


def build_registry(settings: Settings) -> Registry:
    reg = Registry()
    for module in enabled(settings):
        module.register(reg)
    return reg


def build_services(settings: Settings) -> dict[str, Any]:
    return {m.ID: m.connect(settings) for m in enabled(settings) if hasattr(m, "connect")}


def routers(settings: Settings) -> list[Any]:
    return [m.router for m in enabled(settings) if hasattr(m, "router")]


def sections(settings: Settings) -> list[dict[str, str | None]]:
    def web(m: Any) -> str | None:
        remote = getattr(settings, m.ID, None)
        return remote.web if remote else None

    return [{"id": m.ID, "title": m.TITLE, "url": web(m)} for m in enabled(settings) if hasattr(m, "TITLE")]
