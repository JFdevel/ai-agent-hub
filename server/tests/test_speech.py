"""Голос → текст: ПК, если он в сети, иначе облачный whisper. Ни ПК, ни облака — понятная ошибка."""

import base64
import hashlib
import threading
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from hub import speech
from hub.app import create_app
from hub.config import LLMSettings, Settings
from hub.modules import node
from test_modules import PASSWORD
from test_study import NODE, TOKEN

AUDIO = b"OggS-fake-voice"


def cloud(seen: list) -> speech.Cloud:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.headers["authorization"], request.content))
        return httpx.Response(200, json={"text": " из облака "})

    return speech.Cloud(LLMSettings(url="https://llm.test/v1", key="k", model="m"), transport=httpx.MockTransport(handle))


def make(tmp_path: Path, services: dict) -> TestClient:
    settings = Settings(
        data=tmp_path, host="127.0.0.1", port=0, web_dist=None, secure_cookie=False,
        owner_login="me", owner_password=PASSWORD, node_token_sha256=hashlib.sha256(TOKEN.encode()).hexdigest(),
    )
    return TestClient(create_app(settings, services=services), headers={"X-Hub": "1"})


def login(c: TestClient) -> None:
    assert c.post("/api/login", json={"login": "me", "password": PASSWORD}).status_code == 200


def say(c: TestClient, body: bytes = AUDIO, mime: str = "audio/ogg") -> httpx.Response:
    return c.post("/api/speech", content=body, headers={"Content-Type": mime})


def test_offline_pc_falls_back_to_cloud(tmp_path: Path):
    seen: list = []
    with make(tmp_path, {"node": node.Broker(), "speech": cloud(seen)}) as c:
        assert say(c).status_code == 401
        login(c)
        r = say(c)
        assert r.json() == {"text": "из облака", "via": "openai/whisper-large-v3"}
        path, auth, body = seen[0]
        assert (path, auth) == ("/v1/audio/transcriptions", "Bearer k")
        assert AUDIO in body and b'filename="voice.ogg"' in body
        assert say(c, b"", "audio/ogg").status_code == 422
        assert say(c, b"x", "text/plain").status_code == 415


def test_pc_transcribes_when_online(tmp_path: Path):
    seen: list = []
    with make(tmp_path, {"node": node.Broker(), "speech": cloud(seen)}) as c:
        login(c)
        calls: list = []

        def pc():
            while not calls:
                for call in c.get("/api/node/calls?wait=5", headers=NODE).json():
                    calls.append(call)
                    c.post(f"/api/node/calls/{call['id']}", headers=NODE,
                           json={"result": {"text": "с ПК", "device": "cuda", "segments": []}})

        t = threading.Thread(target=pc, daemon=True)
        t.start()
        for _ in range(100):
            if c.post("/api/tools/node.status", json={}).json()["result"]["live"]:
                break
        r = say(c, mime="audio/webm")
        t.join(10)
        assert r.json() == {"text": "с ПК", "via": "ПК · cuda"}
        assert calls[0]["method"] == "whisper.transcribe"
        assert base64.b64decode(calls[0]["params"]["audio"]) == AUDIO
        assert seen == []


def test_nobody_to_transcribe(tmp_path: Path):
    with make(tmp_path, {"node": node.Broker()}) as c:
        login(c)
        r = say(c)
        assert r.status_code == 502 and "ПК не в сети" in r.json()["detail"]


@pytest.mark.parametrize("mime,name", [("audio/webm", "voice.webm"), ("audio/mp4", "voice.mp4"), ("audio/wav", "voice.wav")])
def test_cloud_file_name_follows_type(tmp_path: Path, mime: str, name: str):
    seen: list = []
    with make(tmp_path, {"speech": cloud(seen)}) as c:
        login(c)
        assert say(c, mime=mime).status_code == 200
        assert f'filename="{name}"'.encode() in seen[0][2]
