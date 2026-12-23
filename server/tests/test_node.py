"""Узел на ПК: токен, снимки, отчёт и сам node/hubnode.py против хаба."""

import base64
import gzip
import hashlib
import importlib.util
import io
import json
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hub.app import create_app
from hub.clients import Orcestr
from hub.config import Remote, Settings
from hub.modules import node
from test_modules import BACKUPS, PASSWORD, FakeOrcestr

TOKEN = "node-token-for-tests"
SNAPSHOT = gzip.compress(b"SQLite format 3\0" + b"x" * 100)
JOBS = {"jobs": [
    {**BACKUPS["jobs"][0], "last_ok": {"id": 14, "ts": 1_700_000_000.0, "size": len(SNAPSHOT),
                                       "path": "/app/data/backups/tgbots/tgbot-db/tgbot-db-20231114-221320.db.gz"}},
    BACKUPS["jobs"][1],  # зеркало: скачать нельзя — узлу его не показываем
]}


class Orc(FakeOrcestr):
    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/backups" and req.headers.get("cookie"):
            return httpx.Response(200, json=JOBS)
        if req.url.path == "/api/backups/14/download" and req.headers.get("cookie"):
            return httpx.Response(200, content=SNAPSHOT, headers={"content-type": "application/gzip"})
        return super().__call__(req)


def make(tmp_path: Path, token_hash: str | None) -> TestClient:
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, orcestr=Remote("http://fake", "hub", "pw"),
        node_token_sha256=token_hash,
    )
    services = {"orcestr": Orcestr("http://o", "hub", "pw", transport=httpx.MockTransport(Orc())), "node": node.Broker()}
    return TestClient(create_app(settings, services=services), headers={"X-Hub": "1"})


@pytest.fixture
def hub(tmp_path: Path):
    with make(tmp_path, hashlib.sha256(TOKEN.encode()).hexdigest()) as c:
        yield c


def bearer(token: str = TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


def owner(c: TestClient) -> None:
    assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200


def test_node_needs_its_token(hub: TestClient, tmp_path: Path):
    assert hub.get("/api/node/backups").status_code == 401
    assert hub.get("/api/node/backups", headers=bearer("wrong")).status_code == 401
    # Сессия владельца — не токен узла
    owner(hub)
    assert hub.get("/api/node/backups").status_code == 401
    with make(tmp_path / "off", None) as off:
        assert off.get("/api/node/backups", headers=bearer()).status_code == 404


def test_node_lists_downloads_and_reports(hub: TestClient):
    snaps = hub.get("/api/node/backups", headers=bearer()).json()
    assert snaps == [{"run": 14, "server": "tgbots", "job": "tgbot-db", "kind": "sqlite",
                      "file": "tgbot-db-20231114-221320.db.gz", "size": len(SNAPSHOT), "at": 1_700_000_000.0}]
    assert hub.get("/api/node/backups/14", headers=bearer()).content == SNAPSHOT

    copy = {"server": "tgbots", "job": "tgbot-db", "file": "x.db.gz", "size": 1, "at": 1.0}
    r = hub.post("/api/node/report", headers=bearer(), json={"version": "1", "host": "PC", "free": 10, "copies": [copy]})
    assert r.status_code == 200
    owner(hub)
    s = hub.post("/api/tools/node.status", json={}).json()["result"]
    assert (s["online"], s["host"], s["copies"]) == (True, "PC", [copy])
    audit = hub.post("/api/tools/hub.audit", json={}).json()["result"]
    assert ("node", "orcestr.download") in {(e["actor"], e["tool"]) for e in audit}


def test_feed_warns_about_errors_and_silence(hub: TestClient, monkeypatch):
    hub.post("/api/node/report", headers=bearer(), json={"version": "1", "host": "PC", "copies": [], "errors": ["диск"]})
    owner(hub)

    def node_feed() -> list[str]:
        feed = hub.post("/api/tools/hub.today", json={}).json()["result"]
        return [f["title"] for f in feed if f["source"] == "node"]

    assert node_feed() == ["Узел на ПК: ошибка копирования"]
    # Порог «давно» меньше нуля — любой отчёт уже старый
    monkeypatch.setattr(node, "STALE", -1)
    assert node_feed() == ["Узел на ПК давно не выходил на связь"]


def load_node(monkeypatch, tmp_path: Path, hub: TestClient):
    spec = importlib.util.spec_from_file_location("hubnode", Path(__file__).parents[2] / "node" / "hubnode.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "HOME", tmp_path / "home")
    monkeypatch.setattr(mod, "CONFIG", tmp_path / "home" / "config.json")

    def request(self, path: str, body: dict | None = None, timeout: float = 60):
        headers = {"Authorization": f"Bearer {self.token}", "X-Hub": "1"}
        r = hub.post(path, json=body, headers=headers) if body is not None else hub.get(path, headers=headers)
        assert r.status_code == 200, r.text
        return io.BytesIO(r.content)

    monkeypatch.setattr(mod.Hub, "request", request)
    return mod


def test_hubnode_sync_end_to_end(monkeypatch, tmp_path: Path, hub: TestClient, capsys):
    mod = load_node(monkeypatch, tmp_path, hub)
    mod.HOME.mkdir()
    store = tmp_path / "backups"
    mod.CONFIG.write_text(json.dumps({"url": "http://hub", "token": TOKEN, "dir": str(store), "keep": 2}))
    folder = store / "tgbots" / "tgbot-db"
    folder.mkdir(parents=True)
    for name in ("tgbot-db-20231101-000000.db.gz", "tgbot-db-20231102-000000.db.gz"):
        (folder / name).write_bytes(b"old")

    assert mod.sync() == 0
    files = sorted(p.name for p in folder.iterdir())
    # Новый скачан, самый старый удалён (keep=2), зеркала нет
    assert files == ["tgbot-db-20231102-000000.db.gz", "tgbot-db-20231114-221320.db.gz"]
    got = folder / "tgbot-db-20231114-221320.db.gz"
    assert got.read_bytes() == SNAPSHOT and got.stat().st_mtime == 1_700_000_000.0
    assert not (store / "tgbots" / "tgbot-media").exists()

    # Повторный sync ничего не качает
    capsys.readouterr()
    assert mod.sync() == 0
    assert "+ " not in capsys.readouterr().out

    owner(hub)
    s = hub.post("/api/tools/node.status", json={}).json()["result"]
    assert [(c["job"], c["file"], c["at"]) for c in s["copies"]] == [
        ("tgbot-db", "tgbot-db-20231114-221320.db.gz", 1_700_000_000.0)]


def test_hubnode_rejects_broken_download(monkeypatch, tmp_path: Path, hub: TestClient):
    mod = load_node(monkeypatch, tmp_path, hub)
    mod.HOME.mkdir()
    mod.CONFIG.write_text(json.dumps({"url": "http://hub", "token": TOKEN, "dir": str(tmp_path / "b")}))
    # Тот же размер, испорчен хвост gzip: проверка размера пропустит, чтение до конца — нет
    monkeypatch.setattr(sys.modules[__name__], "SNAPSHOT", SNAPSHOT[:-5] + b"\0" * 5)
    assert mod.sync() == 1
    assert list((tmp_path / "b" / "tgbots" / "tgbot-db").iterdir()) == []
    owner(hub)
    assert hub.post("/api/tools/node.status", json={}).json()["result"]["errors"][0].startswith("tgbots/tgbot-db:")


def test_init_prints_only_hash(monkeypatch, tmp_path: Path, hub: TestClient, capsys):
    mod = load_node(monkeypatch, tmp_path, hub)
    mod.init("https://hub.example/")
    cfg = json.loads(mod.CONFIG.read_text())
    out = capsys.readouterr().out.strip()
    assert cfg["url"] == "https://hub.example" and cfg["token"] not in out
    assert out == f"HUB_NODE_TOKEN_SHA256={hashlib.sha256(cfg['token'].encode()).hexdigest()}"


def test_hubnode_runs_mgtu_in_its_own_python(monkeypatch, tmp_path: Path, hub: TestClient):
    mod = load_node(monkeypatch, tmp_path, hub)
    mgtu = tmp_path / "mgtu"
    mgtu.mkdir()
    (mgtu / "hub_api.py").write_text(
        "import json, sys\n"
        "sys.stdout.reconfigure(encoding='utf-8')\n"
        "m, a = sys.argv[1], json.loads(sys.argv[2])\n"
        "if m == 'boom': raise SystemExit('сломался')\n"
        "print(json.dumps({'result': {'m': m, 'a': a}} if m != 'bad' else {'error': 'нельзя'}, ensure_ascii=False))\n",
        encoding="utf-8")
    cfg = {"mgtu": {"dir": str(mgtu), "python": sys.executable}}
    call = {"id": "1", "params": {"id": "Физика"}, "timeout": 30}
    assert mod.execute(cfg, {**call, "method": "mgtu.item"}) == ({"m": "item", "a": {"id": "Физика"}}, None)
    assert mod.execute(cfg, {**call, "method": "mgtu.bad"}) == (None, "нельзя")
    assert mod.execute(cfg, {**call, "method": "mgtu.boom"})[1] == "mgtu упал: сломался"
    assert mod.execute(cfg, {**call, "method": "ollama.chat"}) == (None, "узел не умеет ollama.chat")
    assert mod.execute({}, {**call, "method": "mgtu.item"})[1].startswith("mgtu не подключён")


def test_hubnode_whisper_keeps_one_worker(monkeypatch, tmp_path: Path, hub: TestClient):
    """Настоящий whisper_worker.py, только faster_whisper подменён: модель грузится один раз на много вызовов."""
    mod = load_node(monkeypatch, tmp_path, hub)
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "faster_whisper.py").write_text(
        "import types\n"
        "LOADS = []\n"
        "class WhisperModel:\n"
        "    def __init__(self, size, device, compute_type):\n"
        "        self.size = size\n"
        "    def transcribe(self, audio, language=None, **kw):\n"
        "        data = audio.read()\n"
        "        if data == b'bad':\n"
        "            raise ValueError('не звук')\n"
        "        seg = types.SimpleNamespace(start=0.0, end=1.5, text=' ' + data.decode() + ' ')\n"
        "        return iter([seg]), types.SimpleNamespace(language=language or 'ru', duration=1.5)\n",
        encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(stub))
    w = mod.Whisper()
    cfg = {"whisper": {"python": sys.executable, "device": "cpu"}}
    say = lambda data: w(cfg, "transcribe", {"audio": base64.b64encode(data).decode(), "language": "ru"}, 30)  # noqa: E731
    text, err = say("привет".encode())
    assert err is None and text["text"] == "привет" and text["device"] == "cpu"
    first = w.proc.pid
    assert say(b"bad") == (None, "ValueError: не звук")
    assert say(b"again")[0]["text"] == "again" and w.proc.pid == first
    assert w(cfg, "chat", {}, 5) == (None, "whisper не умеет chat")
    w._stop()
