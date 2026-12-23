"""orcestr: серверы, сервисы и тревоги. Действия выполняет orcestr и пишет в свой аудит."""

import re
import time
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..auth import Me, current_user, get_db
from ..clients import Orcestr, ServiceError
from ..config import Settings
from ..db import DB
from ..tools import OWNER, Ctx, FeedItem, Gauge, Registry

ID = "orcestr"
TITLE = "Серверы"


def enabled(settings: Settings) -> bool:
    return settings.orcestr is not None


def connect(settings: Settings) -> Orcestr:
    r = settings.orcestr
    return Orcestr(r.url, r.login, r.password)


class Server(BaseModel):
    id: str
    name: str
    status: str
    error: str | None
    cpu: float | None
    mem_pct: float | None
    disk_pct: float | None
    load1: float | None
    up_at: float | None
    reboot_required: bool
    failed_units: list[str]


class Service(BaseModel):
    server: str
    id: str
    title: str
    status: str
    problems: list[str]


class Container(BaseModel):
    name: str
    state: str
    health: str | None
    restarts: int
    started_at: float | None
    cpu: float | None
    mem: float | None


class Deploy(BaseModel):
    commit: str | None
    subject: str | None
    result: str | None
    run_at: float | None
    failed: str | None
    running: bool
    timer: bool


class ServiceDetail(Service):
    kind: str | None
    repo: str | None
    containers: list[Container]
    deploy: Deploy | None


class Alert(BaseModel):
    key: str
    server: str | None
    service: str | None
    severity: str
    title: str
    detail: str | None
    started_at: float
    muted_until: float | None


class Past(BaseModel):
    severity: str
    title: str
    detail: str | None
    started_at: float
    resolved_at: float | None


class Line(BaseModel):
    at: float | None
    level: str | None
    text: str


class Backup(BaseModel):
    server: str
    job: str
    kind: str
    ok_at: float | None
    size: int | None
    next_at: float | None
    failed: bool
    error: str | None
    running: bool
    # Снимок, который можно скачать (базы, не зеркала)
    download: int | None


class Point(BaseModel):
    t: float
    cpu: float | None
    mem_pct: float | None
    load1: float | None


class ServerRef(BaseModel):
    server: str = Field(title="Сервер")


class ServiceRef(BaseModel):
    server: str = Field(title="Сервер")
    service: str = Field(title="Сервис")


class Range(ServerRef):
    range: Literal["1h", "6h", "24h", "7d"] = Field("24h", title="Период")


class Tail(ServiceRef):
    container: str | None = Field(None, title="Контейнер")
    tail: int = Field(200, ge=1, le=2000, title="Строк")


class DeployTail(ServiceRef):
    tail: int = Field(100, ge=1, le=1000, title="Строк")


class LogQuery(BaseModel):
    server: str = Field(title="Сервер")
    service: str = Field(title="Сервис")
    level: Literal["error", "warning"] = Field("error", title="Уровень")
    limit: int = Field(30, ge=1, le=200, title="Сколько")


class History(BaseModel):
    server: str | None = Field(None, title="Сервер")
    service: str | None = Field(None, title="Сервис")
    limit: int = Field(50, ge=1, le=500, title="Сколько")


class Mute(BaseModel):
    key: str = Field(title="Тревога")
    minutes: int = Field(60, ge=1, le=60 * 24 * 30, title="Минут")


class Unmute(BaseModel):
    key: str = Field(title="Тревога")


class BackupRef(BaseModel):
    server: str = Field(title="Сервер")
    job: str = Field(title="Задание")


class EnvEntry(BaseModel):
    key: str
    # Секреты (TOKEN, PASSWORD, …) — маской: значение видит только человек, кнопкой в вебе
    value: str
    secret: bool


class EnvDefault(BaseModel):
    key: str
    default: str


class Env(BaseModel):
    path: str
    exists: bool
    entries: list[EnvEntry]
    # Есть в .env.example, но не задано — действует значение по умолчанию
    missing: list[EnvDefault]
    # Задано, но в .env.example нет
    extra: list[str]


class Process(BaseModel):
    pid: int
    user: str
    cpu: float
    mem: float
    rss: int
    elapsed: int
    command: str


class Unit(BaseModel):
    unit: str
    active: str
    sub: str
    description: str


class DockerDisk(BaseModel):
    type: str
    count: int
    active: int
    size: str
    reclaimable: str


class Processes(ServerRef):
    sort: Literal["cpu", "mem"] = Field("cpu", title="Сортировка")
    limit: int = Field(20, ge=1, le=200, title="Сколько")


class Units(ServerRef):
    find: str | None = Field(None, max_length=100, title="Найти")


# Как в orcestr (ops.UNIT_NAME): ошибка видна сразу, а не после похода на сервер
UNIT = r"^[A-Za-z0-9@_.:\\-]+\.(service|timer|socket|target|path|mount)$"


class UnitRef(ServerRef):
    unit: str = Field(pattern=UNIT, max_length=200, title="Юнит")


class UnitTail(UnitRef):
    tail: int = Field(100, ge=1, le=2000, title="Строк")


class UnitAction(UnitRef):
    action: Literal["start", "stop", "restart"] = Field("restart", title="Действие")


# Как в orcestr (provision.py): id станет каталогом /opt/<id> и именем таймера <id>-deploy
BOT_ID = r"^[a-z0-9][a-z0-9_-]{1,40}$"
BRANCH = r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$"
GITHUB = r"^(?:git@github\.com:|ssh://git@github\.com/|https://github\.com/)[\w.-]+/[\w.-]+?(?:\.git)?/?$"


class NewBot(ServerRef):
    id: str = Field(pattern=BOT_ID, title="id бота")
    repo: str = Field(pattern=GITHUB, max_length=300, title="Репозиторий")


class NewBotClone(NewBot):
    branch: str = Field("main", pattern=BRANCH, title="Ветка")


class NewBotEnv(ServerRef):
    id: str = Field(pattern=BOT_ID, title="id бота")
    text: str = Field(max_length=64 * 1024, title=".env", json_schema_extra={"writeOnly": True})


class NewBotInstall(ServerRef):
    id: str = Field(pattern=BOT_ID, title="id бота")
    branch: str = Field("main", pattern=BRANCH, title="Ветка")
    health_timeout: int = Field(150, ge=30, le=900, title="Ждать готовности, с")


class DeployKey(BaseModel):
    public_key: str
    # /opt/<id> уже есть и не пуст — клонировать туда не выйдет
    exists: bool
    settings_url: str
    remote: str


class Access(BaseModel):
    ok: bool
    default_branch: str | None
    output: str


class Checkout(BaseModel):
    dir: str
    compose: list[str]
    example: str
    env_exists: bool


KEY = r"^[A-Za-z_][A-Za-z0-9_]*$"


class EnvSet(BaseModel):
    server: str = Field(title="Сервер")
    service: str = Field(title="Сервис")
    key: str = Field(pattern=KEY, max_length=128, title="Переменная")
    value: str = Field(pattern=r"^[^\r\n]*$", max_length=8192, title="Значение", json_schema_extra={"writeOnly": True})


class EnvUnset(BaseModel):
    server: str = Field(title="Сервер")
    service: str = Field(title="Сервис")
    key: str = Field(pattern=KEY, max_length=128, title="Переменная")


def client(ctx: Ctx) -> Orcestr:
    return ctx.services[ID]


async def _state(ctx: Ctx) -> dict[str, Any]:
    return await client(ctx).get("/api/state")


def _find(state: dict[str, Any], server: str, service: str) -> dict[str, Any]:
    for srv in state["servers"]:
        if srv["id"] == server:
            for svc in srv["services"]:
                if svc["id"] == service:
                    return svc
    raise ServiceError(f"нет сервиса {server}/{service}")


def _server(state: dict[str, Any], server: str) -> dict[str, Any]:
    for srv in state["servers"]:
        if srv["id"] == server:
            return srv
    raise ServiceError(f"нет сервера {server}")


def _problems(svc: dict[str, Any]) -> list[str]:
    # Заметки уровня info (например, «в .env нет ключа — действует значение по умолчанию») — не проблемы
    return [p["text"] for p in svc.get("problems", []) if p.get("level") != "info"]


async def _action(ctx: Ctx, server: str, action: str, target: str, danger: bool = False) -> dict:
    # Опасные действия orcestr просит подтвердить вводом имени. Здесь это уже сделано:
    # владелец нажал «Точно?», а запись агента прошла через подтверждение хаба
    body = {"action": action, "target": target} | ({"confirm": target or server} if danger else {})
    res = await client(ctx).post(f"/api/servers/{server}/actions", json=body)
    if not res.get("ok", True):
        raise ServiceError(res.get("output") or res.get("error") or "действие не удалось")
    return {"ok": True, "action": action, "target": target}


def _muted_until(alert: dict[str, Any], mutes: list[dict[str, Any]]) -> float | None:
    """Тишина действует на тревогу, её сервис, сервер или на всё — как в самом orcestr."""
    scopes = {"all", f"alert:{alert['key']}"}
    if alert.get("server"):
        scopes.add(f"server:{alert['server']}")
        if alert.get("service"):
            scopes.add(f"svc:{alert['server']}/{alert['service']}")
    now = time.time()
    until = [m["until"] for m in mutes if m["scope"] in scopes and m["until"] > now]
    return max(until) if until else None


async def _alerts(ctx: Ctx) -> list[Alert]:
    data = await client(ctx).get("/api/alerts", params={"limit": 1})
    return [
        Alert(**{k: a.get(k) for k in Alert.model_fields if k != "muted_until"},
              muted_until=_muted_until(a, data["mutes"]))
        for a in data["open"]
    ]


def _line(r: dict[str, Any]) -> Line:
    return Line(at=r.get("ts"), level=r.get("level"), text=r.get("text") or "")


ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
PLAIN = re.compile(r"[^\s'\"#$\\]*")


def _quote(value: str) -> str:
    """Как записать значение в .env, чтобы compose прочитал его буквально."""
    if PLAIN.fullmatch(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "$$") + '"'


def env_edit(text: str, key: str, value: str | None) -> str:
    """Меняет, добавляет (value) или удаляет (None) KEY=…; комментарии и порядок строк остаются."""
    out, found = [], False
    for line in text.splitlines():
        m = ENV_LINE.match(line)
        if m and m.group(1) == key:
            if value is not None and not found:
                out.append(f"{key}={_quote(value)}")
            found = True  # повторы ключа убираем: иначе непонятно, какое значение действует
            continue
        out.append(line)
    if value is not None and not found:
        out.append(f"{key}={_quote(value)}")
    return "\n".join(out).strip("\n") + "\n"


async def _env_text(ctx: Ctx, server: str, service: str) -> str:
    # Полный текст нужен только здесь, чтобы собрать новый файл; наружу он не уходит
    res = await client(ctx).get(f"/api/servers/{server}/services/{service}/env", params={"reveal": "true"})
    return res.get("text") or ""


async def _env_write(ctx: Ctx, server: str, service: str, text: str) -> dict:
    await client(ctx).request("PUT", f"/api/servers/{server}/services/{service}/env", json={"text": text})
    return {"ok": True}


def register(reg: Registry) -> None:
    @reg.tool("orcestr.servers", "Серверы", "read")
    async def servers(ctx: Ctx) -> list[Server]:
        """Серверы: связь, загрузка CPU, память, диск, нужна ли перезагрузка, упавшие systemd-юниты."""
        out = []
        for srv in (await _state(ctx))["servers"]:
            host = srv.get("host") or {}
            out.append(Server(
                id=srv["id"], name=srv.get("name") or srv["id"], status=srv["status"], error=srv.get("error"),
                cpu=host.get("cpu"), mem_pct=host.get("mem_pct"), disk_pct=host.get("disk_pct"),
                load1=host.get("load1"),
                up_at=time.time() - host["uptime"] if host.get("uptime") else None,
                reboot_required=bool(host.get("reboot_required")),
                failed_units=host.get("failed_units") or [],
            ))
        return out

    @reg.tool("orcestr.metrics", "Метрики сервера", "read")
    async def metrics(ctx: Ctx, args: Range) -> list[Point]:
        """Загрузка сервера за период: CPU и память в процентах, load average."""
        rows = await client(ctx).get("/api/metrics/host", params={"server": args.server, "range": args.range})
        return [
            Point(t=r["t"], cpu=r.get("cpu"), load1=r.get("load1"),
                  mem_pct=round(100 * r["mem_used"] / r["mem_total"], 1) if r.get("mem_total") else None)
            for r in rows
        ]

    @reg.tool("orcestr.services", "Сервисы", "read")
    async def services(ctx: Ctx) -> list[Service]:
        """Все сервисы на всех серверах: статус (ok, warn, degraded, down) и текущие проблемы."""
        state = await _state(ctx)
        return [
            Service(server=srv["id"], id=svc["id"], title=svc["title"], status=svc["status"], problems=_problems(svc))
            for srv in state["servers"]
            for svc in srv["services"]
        ]

    @reg.tool("orcestr.service", "Сервис", "read")
    async def service(ctx: Ctx, args: ServiceRef) -> ServiceDetail:
        """Один сервис целиком: контейнеры (состояние, рестарты, CPU, память), что задеплоено и когда."""
        state = await _state(ctx)
        svc = _find(state, args.server, args.service)
        by_name = {c["name"]: c for c in _server(state, args.server).get("containers", [])}
        containers = []
        for name in svc.get("containers", []):
            c = by_name.get(name, {})
            stats = c.get("stats") or {}
            containers.append(Container(
                name=name, state=c.get("state") or "нет", health=c.get("health"),
                restarts=c.get("restart_count") or 0, started_at=c.get("started_at") if c.get("running") else None,
                cpu=stats.get("cpu"), mem=stats.get("mem"),
            ))
        d = svc.get("deploy")
        deploy = None
        if d:
            head = d.get("head") or {}
            deploy = Deploy(
                commit=(d.get("deployed") or "")[:7] or None,
                subject=head.get("subject") if head.get("commit") == d.get("deployed") else None,
                result=d.get("last_result"), run_at=d.get("last_run"),
                failed=d.get("failed_subject") or ((d.get("failed") or "")[:7] or None),
                running=bool(d.get("running")), timer=bool(d.get("timer_active")),
            )
        return ServiceDetail(
            server=args.server, id=svc["id"], title=svc["title"], status=svc["status"], problems=_problems(svc),
            kind=svc.get("kind"), repo=svc.get("repo"), containers=containers, deploy=deploy,
        )

    @reg.tool("orcestr.alerts", "Тревоги", "read")
    async def alerts(ctx: Ctx) -> list[Alert]:
        """Активные тревоги orcestr: что сломано сейчас, с какого времени и до когда заглушено."""
        return await _alerts(ctx)

    @reg.tool("orcestr.history", "История тревог и деплоев", "read")
    async def history(ctx: Ctx, args: History) -> list[Past]:
        """Прошлые тревоги и деплои, новые сверху. Можно сузить до сервера или сервиса."""
        params = {k: v for k, v in args.model_dump().items() if v is not None}
        rows = (await client(ctx).get("/api/alerts", params=params))["history"]
        return [Past(**{k: r.get(k) for k in Past.model_fields}) for r in rows]

    @reg.tool("orcestr.tail", "Логи контейнера", "read")
    async def tail(ctx: Ctx, args: Tail) -> list[Line]:
        """Последние строки лога контейнера сервиса (по умолчанию — первого)."""
        svc = _find(await _state(ctx), args.server, args.service)
        names = svc.get("containers", [])
        name = args.container or (names[0] if names else None)
        if name not in names:
            raise ServiceError(f"у {args.service} нет контейнера {name}")
        rows = await client(ctx).get(f"/api/servers/{args.server}/logs", params={"container": name, "tail": args.tail})
        return [_line(r) for r in rows]

    @reg.tool("orcestr.deploy_log", "Журнал деплоя", "read")
    async def deploy_log(ctx: Ctx, args: DeployTail) -> list[Line]:
        """Вывод последних запусков деплоя сервиса (journalctl юнита <сервис>-deploy)."""
        rows = await client(ctx).get(
            f"/api/servers/{args.server}/services/{args.service}/deploy-log", params={"tail": args.tail}
        )
        return [_line(r) for r in rows]

    @reg.tool("orcestr.logs", "Ошибки в логах", "read")
    async def logs(ctx: Ctx, args: LogQuery) -> list[Line]:
        """Последние ошибки из логов контейнеров сервиса, с трейсбеками."""
        rows = await client(ctx).get(
            "/api/log-events",
            # В базе orcestr уровни заглавными, как в самих логах: ERROR, WARNING
            params={"server": args.server, "service": args.service, "level": args.level.upper(), "limit": args.limit},
        )
        return [
            Line(at=r.get("ts"), level=r.get("level"), text="\n".join(filter(None, [r.get("message"), r.get("lines")])))
            for r in rows
        ]

    @reg.tool("orcestr.backups", "Бэкапы", "read")
    async def backups(ctx: Ctx) -> list[Backup]:
        """Задания бэкапов: когда последний удачный снимок, его размер, когда следующий, была ли ошибка."""
        out = []
        for j in (await client(ctx).get("/api/backups"))["jobs"]:
            ok, last = j.get("last_ok") or {}, j.get("last_run") or {}
            out.append(Backup(
                server=j["server"], job=j["id"], kind=j["kind"], ok_at=ok.get("ts"), size=ok.get("size"),
                next_at=j.get("next_due"), failed=bool(j.get("last_failed")),
                error=last.get("error") if j.get("last_failed") else None, running=bool(j.get("running")),
                download=ok.get("id") if j["kind"] in ("sqlite", "postgres") else None,
            ))
        return out

    @reg.tool("orcestr.processes", "Процессы сервера", "read")
    async def processes(ctx: Ctx, args: Processes) -> list[Process]:
        """Самые тяжёлые процессы на сервере по CPU или памяти (mem — %, rss — байты, elapsed — секунды)."""
        rows = await client(ctx).get(f"/api/servers/{args.server}/processes")
        rows.sort(key=lambda r: r.get(args.sort) or 0, reverse=True)
        return [
            Process(pid=r["pid"], user=r["user"], cpu=r.get("cpu") or 0, mem=r.get("mem") or 0, rss=r.get("rss") or 0,
                    elapsed=r.get("elapsed") or 0, command=(r.get("args") or r.get("comm") or "")[:300])
            for r in rows[: args.limit]
        ]

    @reg.tool("orcestr.units", "Юниты systemd", "read")
    async def units(ctx: Ctx, args: Units) -> list[Unit]:
        """systemd-сервисы и таймеры сервера: упавшие, работающие и таймеры. find ищет среди всех, включая остановленные."""
        rows = (await client(ctx).get(f"/api/servers/{args.server}/units"))["units"]
        if args.find:
            q = args.find.lower()
            rows = [u for u in rows if q in u["unit"].lower() or q in (u.get("description") or "").lower()]
        else:
            rows = [u for u in rows if u["active"] == "failed" or u["sub"] == "running" or u["unit"].endswith(".timer")]
        rows.sort(key=lambda u: (u["active"] != "failed", u["unit"].endswith(".timer"), u["unit"]))
        return [Unit(unit=u["unit"], active=u["active"], sub=u["sub"], description=u.get("description") or "")
                for u in rows]

    @reg.tool("orcestr.unit_log", "Журнал юнита", "read")
    async def unit_log(ctx: Ctx, args: UnitTail) -> list[Line]:
        """Последние строки journalctl юнита."""
        rows = await client(ctx).get(f"/api/servers/{args.server}/unit-logs", params={"unit": args.unit, "tail": args.tail})
        return [_line(r) for r in rows]

    @reg.tool("orcestr.docker_disk", "Место под Docker", "read")
    async def docker_disk(ctx: Ctx, args: ServerRef) -> list[DockerDisk]:
        """docker system df: сколько занимают образы, контейнеры, тома и кеш сборки и сколько можно освободить."""
        rows = await client(ctx).get(f"/api/servers/{args.server}/docker-df")
        return [
            DockerDisk(type=r["Type"], count=int(r.get("TotalCount") or 0), active=int(r.get("Active") or 0),
                       size=r.get("Size") or "", reclaimable=r.get("Reclaimable") or "")
            for r in rows
        ]

    @reg.tool("orcestr.unit", "Запустить, остановить или перезапустить юнит", "write")
    async def unit(ctx: Ctx, args: UnitAction) -> dict:
        """systemctl start | stop | restart для юнита сервера."""
        return await _action(ctx, args.server, f"unit.{args.action}", args.unit, danger=args.action == "stop")

    @reg.tool("orcestr.prune", "Очистить Docker", "write")
    async def prune(ctx: Ctx, args: ServerRef) -> dict:
        """docker system prune -f: удалить остановленные контейнеры, висящие образы и кеш сборки. Тома не трогает."""
        return await _action(ctx, args.server, "server.docker-prune", "", danger=True)

    @reg.tool("orcestr.reboot", "Перезагрузить сервер", "write")
    async def reboot(ctx: Ctx, args: ServerRef) -> dict:
        """Перезагрузить сервер целиком: все сервисы на нём будут недоступны около минуты."""
        return await _action(ctx, args.server, "server.reboot", "", danger=True)

    # --- новый бот: ключ → (владелец добавляет его в GitHub) → доступ → код → .env → автодеплой ---

    @reg.tool("orcestr.newbot_key", "Новый бот: ключ доступа", "write")
    async def newbot_key(ctx: Ctx, args: NewBot) -> DeployKey:
        """Шаг 1 мастера нового бота: deploy-ключ на сервере только для этого репозитория.
        Его публичную часть владелец добавляет в GitHub → Settings → Deploy keys (без записи)."""
        res = await client(ctx).post(f"/api/servers/{args.server}/newbot/key", json={"id": args.id, "repo": args.repo})
        return DeployKey(**{k: res[k] for k in DeployKey.model_fields})

    @reg.tool("orcestr.newbot_check", "Новый бот: проверить доступ", "read")
    async def newbot_check(ctx: Ctx, args: NewBot) -> Access:
        """Шаг 2: пускает ли GitHub сервер по ключу. Заодно — ветка репозитория по умолчанию."""
        res = await client(ctx).post(f"/api/servers/{args.server}/newbot/check", json={"id": args.id, "repo": args.repo})
        return Access(ok=bool(res.get("ok")), default_branch=res.get("default_branch"), output=res.get("output") or "")

    @reg.tool("orcestr.newbot_clone", "Новый бот: скачать код", "write")
    async def newbot_clone(ctx: Ctx, args: NewBotClone) -> Checkout:
        """Шаг 3: git clone в /opt/<id>. Возвращает найденные compose-файлы и .env.example — шаблон для .env."""
        res = await client(ctx).post(f"/api/servers/{args.server}/newbot/clone", json=args.model_dump(exclude={"server"}))
        return Checkout(**{k: res[k] for k in Checkout.model_fields})

    @reg.tool("orcestr.newbot_env", "Новый бот: записать .env", "write")
    async def newbot_env(ctx: Ctx, args: NewBotEnv) -> dict:
        """Шаг 4: .env бота целиком (права 600). В журнал попадают только имена переменных."""
        await client(ctx).post(f"/api/servers/{args.server}/newbot/env", json={"id": args.id, "text": args.text})
        return {"ok": True}

    @reg.tool("orcestr.newbot_install", "Новый бот: автодеплой", "write")
    async def newbot_install(ctx: Ctx, args: NewBotInstall) -> dict:
        """Шаг 5: таймер <id>-deploy — раз в минуту деплоит новые коммиты ветки с откатом при сбое; первый деплой сразу.
        Ход деплоя — orcestr.unit_log юнита <id>-deploy.service."""
        res = await client(ctx).post(f"/api/servers/{args.server}/newbot/install", json=args.model_dump(exclude={"server"}))
        return {"ok": True, "unit": res.get("unit") or f"{args.id}-deploy.service"}

    @reg.tool("orcestr.restart", "Перезапустить сервис", "write")
    async def restart(ctx: Ctx, args: ServiceRef) -> dict:
        """Перезапустить сервис: docker compose restart, либо единственный контейнер."""
        svc = _find(await _state(ctx), args.server, args.service)
        if svc.get("project") and svc.get("dir"):
            return await _action(ctx, args.server, "compose.restart", svc["id"])
        if len(svc["containers"]) == 1:
            return await _action(ctx, args.server, "container.restart", svc["containers"][0])
        raise ServiceError("непонятно, как перезапустить этот сервис")

    @reg.tool("orcestr.deploy", "Задеплоить сервис", "write")
    async def deploy(ctx: Ctx, args: ServiceRef) -> dict:
        """Задеплоить свежий main. При неудаче orcestr откатывает на прошлую версию."""
        _find(await _state(ctx), args.server, args.service)
        return await _action(ctx, args.server, "deploy.run", args.service)

    @reg.tool("orcestr.mute", "Заглушить тревогу", "write")
    async def mute(ctx: Ctx, args: Mute) -> dict:
        """Не присылать эту тревогу в Telegram и не показывать в «Сегодня» заданное число минут."""
        await client(ctx).post("/api/mutes", json={"scope": f"alert:{args.key}", "minutes": args.minutes})
        return {"ok": True}

    @reg.tool("orcestr.unmute", "Вернуть тревогу", "write")
    async def unmute(ctx: Ctx, args: Unmute) -> dict:
        """Снять тишину с тревоги раньше срока."""
        await client(ctx).request("DELETE", "/api/mutes", params={"scope": f"alert:{args.key}"})
        return {"ok": True}

    @reg.tool("orcestr.backup", "Сделать бэкап", "write")
    async def backup(ctx: Ctx, args: BackupRef) -> dict:
        """Снять бэкап по заданию прямо сейчас, не дожидаясь расписания."""
        res = await client(ctx).post("/api/backups/run", json={"server": args.server, "job": args.job})
        if not res.get("ok", True):
            raise ServiceError(res.get("summary") or res.get("error") or "бэкап не удался")
        return res

    @reg.tool("orcestr.env", "Переменные .env", "read")
    async def env(ctx: Ctx, args: ServiceRef) -> Env:
        """Переменные .env сервиса. Секреты — маской. Плюс что есть в .env.example, но не задано."""
        state = await _state(ctx)
        check = _find(state, args.server, args.service).get("env_check") or {}
        res = await client(ctx).get(f"/api/servers/{args.server}/services/{args.service}/env")
        return Env(
            path=res["path"], exists=res["exists"],
            entries=[EnvEntry(**{k: e[k] for k in EnvEntry.model_fields}) for e in res["entries"]],
            missing=[EnvDefault(key=m["key"], default=m.get("default") or "") for m in check.get("missing", [])],
            extra=check.get("extra", []),
        )

    @reg.tool("orcestr.env_set", "Задать переменную .env", "write")
    async def env_set(ctx: Ctx, args: EnvSet) -> dict:
        """Задать или изменить одну переменную в .env сервиса. orcestr сохраняет копию прошлого файла.
        Сервис увидит новое значение после orcestr.apply."""
        text = await _env_text(ctx, args.server, args.service)
        return await _env_write(ctx, args.server, args.service, env_edit(text, args.key, args.value))

    @reg.tool("orcestr.env_unset", "Убрать переменную .env", "write")
    async def env_unset(ctx: Ctx, args: EnvUnset) -> dict:
        """Удалить переменную из .env сервиса (останется значение по умолчанию). Действует после orcestr.apply."""
        text = await _env_text(ctx, args.server, args.service)
        return await _env_write(ctx, args.server, args.service, env_edit(text, args.key, None))

    @reg.tool("orcestr.apply", "Применить .env", "write")
    async def apply(ctx: Ctx, args: ServiceRef) -> dict:
        """docker compose up -d: пересоздать контейнеры сервиса, чтобы они прочитали новый .env.
        Обычный рестарт .env не перечитывает."""
        svc = _find(await _state(ctx), args.server, args.service)
        if not (svc.get("project") and svc.get("dir")):
            raise ServiceError("сервис не из docker compose — применить .env нечем")
        return await _action(ctx, args.server, "compose.up", svc["id"])

    @reg.gauge(ID)
    async def gauges(ctx: Ctx) -> list[Gauge]:
        alerts = [a for a in await _alerts(ctx) if a.muted_until is None]
        return [Gauge(key="orcestr.alerts", title="Тревог на серверах", value=len(alerts), better="down")]

    @reg.feed(ID)
    async def feed(ctx: Ctx) -> list[FeedItem]:
        return [
            FeedItem(
                source=ID,
                level="critical" if a.severity == "critical" else "warning",
                title=a.title,
                detail=a.detail or "",
                at=a.started_at,
                href=f"/orcestr/{a.server}/{a.service}" if a.server and a.service else "/orcestr",
            )
            for a in await _alerts(ctx)
            if a.muted_until is None
        ]


# Файл — не инструмент: агенту снимок базы ни к чему, а человеку нужна ссылка «скачать».
router = APIRouter(prefix="/api/orcestr")


@router.get("/backups/{run_id}", include_in_schema=False)
async def download(run_id: int, request: Request, db: DB = Depends(get_db), _: Me = Depends(current_user)):
    """Снимок базы из orcestr потоком, без копии на диске хаба. В аудит — как любое не-чтение."""
    orc: Orcestr = request.app.state.services[ID]
    try:
        upstream = await orc.stream(f"/api/backups/{run_id}/download")
    except ServiceError as e:
        raise HTTPException(502, str(e)) from None
    await db.audit(OWNER, "orcestr.download", {"run": run_id}, "done")
    headers = {k: v for k, v in upstream.headers.items() if k in ("content-type", "content-length", "content-disposition")}

    async def body():
        try:
            async for chunk in upstream.aiter_bytes():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(body(), headers=headers)


@router.get("/env/{server}/{service}", include_in_schema=False)
async def reveal(server: str, service: str, request: Request, db: DB = Depends(get_db), _: Me = Depends(current_user)):
    """Значения .env без маски — только человеку в вебе, не инструментом: агенту секреты не показываем."""
    orc: Orcestr = request.app.state.services[ID]
    try:
        res = await orc.get(f"/api/servers/{server}/services/{service}/env", params={"reveal": "true"})
    except ServiceError as e:
        raise HTTPException(502, str(e)) from None
    await db.audit(OWNER, "orcestr.env_reveal", {"server": server, "service": service}, "done")
    return {e["key"]: e["value"] for e in res["entries"]}
