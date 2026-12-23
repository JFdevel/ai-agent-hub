"""Расшифровка речи для узла хаба: faster-whisper из venv v2t (у узла самого — только стандартная библиотека).

Узел запускает этот файл питоном v2t и держит процесс, пока идут вызовы: модель грузится один раз.
Протокол — строки JSON. Первая строка ответа — {"ready": "cuda" | "cpu", "model": …}, дальше на каждый
запрос {"audio": base64, "language": "ru" | null} — {"result": {...}} или {"error": "..."}.

    python whisper_worker.py [модель] [auto|cuda|cpu]
"""

import base64
import io
import json
import os
import sys
from pathlib import Path

# cuBLAS и cuDNN из pip (nvidia-cublas-cu12, nvidia-cudnn-cu12) лежат в site-packages/nvidia/*/bin:
# Windows их сам не найдёт
for _bin in Path(sys.prefix, "Lib", "site-packages", "nvidia").glob("*/bin"):
    os.add_dll_directory(str(_bin))
    os.environ["PATH"] = f"{_bin}{os.pathsep}{os.environ['PATH']}"

from faster_whisper import WhisperModel  # noqa: E402


def load(size: str, device: str) -> tuple[WhisperModel, str]:
    if device in ("auto", "cuda"):
        try:
            model = WhisperModel(size, device="cuda", compute_type="float16")
            # Без cuBLAS/cuDNN модель грузится, а падает на первой расшифровке — проверяем сразу
            import numpy as np

            list(model.transcribe(np.zeros(16000, dtype=np.float32), language="ru")[0])
            return model, "cuda"
        except Exception as e:
            if device == "cuda":
                raise
            print(f"cuda не вышло, будет cpu: {e}", file=sys.stderr, flush=True)
    return WhisperModel(size, device="cpu", compute_type="int8"), "cpu"


def transcribe(model: WhisperModel, audio: bytes, language: str | None) -> dict:
    segments, info = model.transcribe(io.BytesIO(audio), language=language, beam_size=5, vad_filter=True)
    parts = [{"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()} for s in segments]
    return {
        "text": " ".join(p["text"] for p in parts).strip(),
        "language": info.language,
        "duration": round(info.duration, 2),
        "segments": parts,
    }


def main() -> None:
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    size = sys.argv[1] if len(sys.argv) > 1 else "large-v3"
    model, device = load(size, sys.argv[2] if len(sys.argv) > 2 else "auto")
    out = sys.stdout
    out.write(json.dumps({"ready": device, "model": size}) + "\n")
    out.flush()
    for line in sys.stdin:
        try:
            req = json.loads(line)
            reply = {"result": transcribe(model, base64.b64decode(req["audio"]), req.get("language"))}
        except Exception as e:  # плохой файл — ответ с ошибкой, а не смерть процесса
            reply = {"error": f"{type(e).__name__}: {e}"}
        out.write(json.dumps(reply, ensure_ascii=False) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
