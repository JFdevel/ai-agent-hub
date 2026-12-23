"""Узел хаба на ПК: копия бэкапов баз вне сервера и вызовы хаба к тому, что живёт только на ПК (mgtu, whisper).

    python hubnode.py init https://hub.example.com   # токен и настройки; печатает строку для .env сервера
    python hubnode.py sync                            # один раз: забрать новые снимки, отчитаться хабу
    python hubnode.py run                             # постоянно: ждать вызовов хаба, бэкапы — раз в час

Только стандартная библиотека: ставить ничего не нужно. Портов не открывает — сам ходит в хаб.
Настройки — %LOCALAPPDATA%\\hubnode\\config.json (токен — только там), снимки — <dir>/<сервер>/<задание>/.
mgtu — "mgtu": {"dir": "C:/…/mgtu"} в настройках: вызывается его собственным .venv (hub_api.py).
whisper — "whisper": {"python": "…/v2t/venv/Scripts/python.exe", "model": "large-v3", "device": "auto"} (всё необязательно).
"""

import gzip
import hashlib
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "3"
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "hubnode"
CONFIG = HOME / "config.json"
DEFAULTS = {"dir": str(Path.home() / "Backups" / "hub"), "keep": 14}
CHUNK = 1 << 20
POLL = 25  # столько хаб держит запрос вызовов, если их нет
BACKUP_EVERY = 3600


def load() -> dict:
    if not CONFIG.exists():
        sys.exit(f"нет {CONFIG}: сначала python hubnode.py init <адрес хаба>")
    return {**DEFAULTS, **json.loads(CONFIG.read_text(encoding="utf-8"))}


def init(url: str) -> None:
    if CONFIG.exists():
        sys.exit(f"{CONFIG} уже есть: новый токен — удалите файл и повторите")
    token = secrets.token_urlsafe(32)
    HOME.mkdir(parents=True, exist_ok=True)
    CONFIG.write_text(json.dumps({"url": url.rstrip("/"), "token": token, **DEFAULTS}, indent=2), encoding="utf-8")
    # Сам токен не печатаем: серверу хватает хеша
    print(f"HUB_NODE_TOKEN_SHA256={hashlib.sha256(token.encode()).hexdigest()}")


class Hub:
    def __init__(self, cfg: dict):
        self.url, self.token = cfg["url"], cfg["token"]

    def request(self, path: str, body: dict | None = None, timeout: float = 60):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method="POST" if data else "GET", headers={
            "Authorization": f"Bearer {self.token}", "X-Hub": "1", "Content-Type": "application/json",
            "User-Agent": f"hubnode/{VERSION}",
        })
        return urllib.request.urlopen(req, timeout=timeout)

    def json(self, path: str, body: dict | None = None, timeout: float = 60):
        with self.request(path, body, timeout) as r:
            return json.load(r)


def fetch(hub: Hub, snap: dict, dest: Path) -> None:
    """Качаем в .part и переименовываем, только если размер сошёлся и gzip читается до конца."""
    part = dest.with_name(dest.name + ".part")
    with hub.request(f"/api/node/backups/{snap['run']}") as r, part.open("wb") as fh:
        shutil.copyfileobj(r, fh, CHUNK)
    try:
        size = part.stat().st_size
        if snap.get("size") is not None and size != snap["size"]:
            raise ValueError(f"размер {size} вместо {snap['size']}")
        if dest.suffix == ".gz":
            with gzip.open(part, "rb") as g:
                while g.read(CHUNK):
                    pass
    except Exception:
        part.unlink(missing_ok=True)
        raise
    part.replace(dest)
    # Время файла — время снимка на сервере: по нему хаб судит, насколько свежа копия
    os.utime(dest, (snap["at"], snap["at"]))


def sync() -> int:
    cfg = load()
    hub, root, keep = Hub(cfg), Path(cfg["dir"]), int(cfg["keep"])
    errors: list[str] = []
    try:
        snaps = hub.json("/api/node/backups")
    except urllib.error.HTTPError as e:
        sys.exit(f"хаб ответил {e.code}: {e.read()[:200].decode(errors='replace')}")
    except urllib.error.URLError as e:
        sys.exit(f"хаб недоступен: {e.reason}")

    for s in snaps:
        folder = root / s["server"] / s["job"]
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / Path(s["file"]).name  # имя от сервера — только последний компонент
        if not dest.exists():
            try:
                fetch(hub, s, dest)
                print(f"+ {s['server']}/{s['job']}/{dest.name} ({dest.stat().st_size} Б)")
            except Exception as e:
                errors.append(f"{s['server']}/{s['job']}: {e}")
                print(f"! {errors[-1]}", file=sys.stderr)
        # Имена снимков начинаются с задания и содержат время — по имени и сортируем
        old = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.endswith(".part"))[:-keep]
        for p in old:
            p.unlink()

    copies = []
    for s in snaps:
        folder = root / s["server"] / s["job"]
        files = sorted(p for p in folder.iterdir() if p.is_file() and not p.name.endswith(".part"))
        if files:
            last = files[-1]
            copies.append({"server": s["server"], "job": s["job"], "file": last.name,
                           "size": last.stat().st_size, "at": last.stat().st_mtime})
    root.mkdir(parents=True, exist_ok=True)
    hub.json("/api/node/report", {"version": VERSION, "host": platform.node(), "free": shutil.disk_usage(root).free,
                                  "copies": copies, "errors": errors})
    print(f"копий {len(copies)}, ошибок {len(errors)}: {root}")
    return 1 if errors else 0


def mgtu(cfg: dict, method: str, params: dict, timeout: float) -> tuple[object, str | None]:
    """Трекер долгов МГТУ своим интерпретатором: у него Playwright и httpx, у узла — ничего."""
    m = cfg.get("mgtu")
    if not m:
        return None, 'mgtu не подключён к узлу: в config.json нет "mgtu": {"dir": "…"}'
    root = Path(m["dir"])
    python = Path(m.get("python") or root / ".venv" / "Scripts" / "python.exe")
    try:
        p = subprocess.run(
            [str(python), str(root / "hub_api.py"), method, json.dumps(params, ensure_ascii=False)],
            cwd=root, capture_output=True, timeout=timeout, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            # Без мигающей консоли под pyw; окно входа в LMS (Playwright) всё равно откроется
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return None, f"mgtu не ответил за {int(timeout)} с"
    try:
        out = json.loads(p.stdout.decode("utf-8"))
    except ValueError:
        return None, "mgtu упал: " + p.stderr.decode("utf-8", "replace").strip()[-500:]
    return out.get("result"), out.get("error")


class Whisper:
    """Расшифровка речи: whisper_worker.py питоном с faster-whisper (venv v2t). Модель грузится один раз
    и держится, пока идут вызовы; IDLE секунд тишины — процесс закрывается и отдаёт память видеокарты."""

    IDLE = 600

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.device = ""
        self.lock = threading.Lock()
        self.used = 0.0
        threading.Thread(target=self._reaper, daemon=True).start()

    def _start(self, w: dict) -> None:
        python = w.get("python") or str(Path.home() / "Desktop" / "v2t" / "venv" / "Scripts" / "python.exe")
        self.proc = subprocess.Popen(
            [python, str(Path(__file__).with_name("whisper_worker.py")), w.get("model", "large-v3"), w.get("device", "auto")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"}, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        ready = self.proc.stdout.readline()
        if not ready:
            self._stop()
            raise RuntimeError(f"whisper не запустился: {python}")
        self.device = json.loads(ready)["ready"]

    def _stop(self) -> None:
        if self.proc:
            self.proc.kill()
            self.proc = None

    def _reaper(self) -> None:
        while True:
            time.sleep(30)
            with self.lock:
                if self.proc and time.time() - self.used > self.IDLE:
                    self._stop()

    def __call__(self, cfg: dict, method: str, params: dict, timeout: float) -> tuple[object, str | None]:
        if method != "transcribe":
            return None, f"whisper не умеет {method}"
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start(cfg.get("whisper") or {})
            self.proc.stdin.write(json.dumps({"audio": params["audio"], "language": params.get("language")}) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
            self.used = time.time()
            if not line:
                self._stop()
                return None, "whisper упал"
        out = json.loads(line)
        if "result" in out:
            out["result"]["device"] = self.device
        return out.get("result"), out.get("error")


EXECUTORS = {"mgtu": mgtu, "whisper": Whisper()}


def execute(cfg: dict, call: dict) -> tuple[object, str | None]:
    area, _, method = call["method"].partition(".")
    fn = EXECUTORS.get(area)
    if fn is None:
        return None, f"узел не умеет {call['method']}"
    try:
        return fn(cfg, method, call.get("params") or {}, float(call.get("timeout") or 60))
    except Exception as e:  # исполнитель не должен ронять узел
        return None, f"{type(e).__name__}: {e}"


def answer(hub: Hub, cfg: dict, call: dict) -> None:
    result, error = execute(cfg, call)
    try:
        hub.json(f"/api/node/calls/{call['id']}", {"result": result, "error": error})
    except Exception as e:
        print(f"! ответ на {call['method']}: {e}", file=sys.stderr)
    print(f"{'!' if error else '·'} {call['method']}{': ' + error if error else ''}")


def backups_forever() -> None:
    while True:
        try:
            sync()
        except BaseException as e:  # sync() выходит через sys.exit, когда хаб недоступен
            print(f"! бэкапы: {e}", file=sys.stderr)
        time.sleep(BACKUP_EVERY)


def run() -> None:
    cfg = load()
    hub = Hub(cfg)
    threading.Thread(target=backups_forever, daemon=True).start()
    delay = 1.0
    while True:
        try:
            calls = hub.json(f"/api/node/calls?wait={POLL}", timeout=POLL + 15)
            delay = 1.0
        except Exception as e:  # сеть, перезапуск хаба: ждём и пробуем снова, всё реже
            print(f"! хаб: {e}", file=sys.stderr)
            time.sleep(delay)
            delay = min(delay * 2, 60)
            continue
        for call in calls:
            threading.Thread(target=answer, args=(hub, cfg, call), daemon=True).start()


if __name__ == "__main__":
    # Консоль Windows — cp1251: символ, которого в ней нет, не должен ронять синхронизацию.
    # Под pyw (задача Windows) потоков нет вовсе — print тогда молчит сам
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(errors="replace")
    match sys.argv[1:]:
        case ["init", url]:
            init(url)
        case ["sync"]:
            sys.exit(sync())
        case ["run"]:
            run()
        case _:
            sys.exit(__doc__)
