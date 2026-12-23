"""Речь → текст. Сначала узел на ПК (faster-whisper, бесплатно и без отправки звука наружу),
если ПК выключен или whisper там упал — облачный whisper на том же ключе, что и агент (cloud.ru).

Голос из веба (webm/opus) и Telegram (ogg/opus) оба сервиса принимают как есть.
"""

import base64
import logging
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .auth import Me, current_user
from .clients import ServiceError
from .config import LLMSettings

log = logging.getLogger(__name__)

MAX_BYTES = 20 * 2**20
NODE_TIMEOUT = 300


class SpeechError(Exception):
    pass


class Transcript(BaseModel):
    text: str
    # Кто расшифровал: «ПК · cuda» или облачная модель
    via: str


class Cloud:
    def __init__(self, settings: LLMSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.model = settings.speech_model
        self.http = httpx.AsyncClient(
            base_url=settings.url.rstrip("/"),
            headers={"Authorization": f"Bearer {settings.key}"},
            timeout=httpx.Timeout(180, connect=10),
            transport=transport,
        )

    async def close(self) -> None:
        await self.http.aclose()

    async def transcribe(self, audio: bytes, mime: str, language: str | None) -> str:
        ext = "ogg" if "ogg" in mime else "webm" if "webm" in mime else "mp4" if "mp4" in mime else "wav"
        data = {"model": self.model, **({"language": language} if language else {})}
        try:
            r = await self.http.post("/audio/transcriptions", data=data, files={"file": (f"voice.{ext}", audio, mime)})
        except httpx.HTTPError as e:
            raise SpeechError(f"облачный whisper недоступен: {e!r}") from e
        if r.is_error:
            raise SpeechError(f"облачный whisper ответил {r.status_code}: {r.text[:300]}")
        return (r.json().get("text") or "").strip()


async def transcribe(services: dict[str, Any], audio: bytes, mime: str, language: str | None = "ru") -> Transcript:
    broker = services.get("node")
    problem = ""
    if broker is not None and broker.online:
        try:
            res = await broker.call(
                "whisper.transcribe", {"audio": base64.b64encode(audio).decode(), "language": language}, NODE_TIMEOUT
            )
            return Transcript(text=res["text"], via=f"ПК · {res.get('device', '?')}")
        except ServiceError as e:
            problem = str(e)
            log.warning("whisper на ПК: %s — пробую облако", e)
    cloud: Cloud | None = services.get("speech")
    if cloud is None:
        raise SpeechError(problem or "расшифровать некому: ПК не в сети, а облачного whisper нет (LLM_API_KEY)")
    return Transcript(text=await cloud.transcribe(audio, mime, language), via=cloud.model)


router = APIRouter(prefix="/api", tags=["speech"])


@router.post("/speech", response_model=Transcript)
async def speech(request: Request, _: Me = Depends(current_user)) -> Transcript:
    """Тело — сам звук (Content-Type: audio/webm, audio/ogg…), ответ — текст. Ничего не сохраняется."""
    mime = request.headers.get("content-type", "audio/webm").split(";")[0]
    if not mime.startswith(("audio/", "video/")):
        raise HTTPException(415, "нужен звук")
    audio = bytearray()
    async for chunk in request.stream():
        audio += chunk
        if len(audio) > MAX_BYTES:
            raise HTTPException(413, "больше 20 МБ")
    if not audio:
        raise HTTPException(422, "пустая запись")
    try:
        return await transcribe(request.app.state.services, bytes(audio), mime)
    except SpeechError as e:
        raise HTTPException(502, str(e)) from None
