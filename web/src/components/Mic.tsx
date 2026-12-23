import { useRef, useState } from "react";
import { ApiError } from "../api/client";

type State = "idle" | "rec" | "busy";

async function transcribe(blob: Blob): Promise<string> {
  const r = await fetch("/api/speech", { method: "POST", body: blob, headers: { "Content-Type": blob.type, "X-Hub": "1" } });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new ApiError(r.status, body.detail);
  return body.text as string;
}

/** Голос → текст: нажал — говоришь, нажал ещё раз — расшифровка (ПК, если он в сети, иначе облако). */
export function Mic({ onText }: { onText: (text: string) => void }) {
  const [state, setState] = useState<State>("idle");
  const [error, setError] = useState<string | null>(null);
  const rec = useRef<MediaRecorder | null>(null);

  const start = async () => {
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const chunks: Blob[] = [];
      const r = new MediaRecorder(stream);
      r.ondataavailable = (e) => chunks.push(e.data);
      r.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        setState("busy");
        try {
          const text = (await transcribe(new Blob(chunks, { type: r.mimeType }))).trim();
          if (text) onText(text);
          else setError("Ничего не расслышал");
        } catch (e) {
          setError(e instanceof Error ? e.message : String(e));
        } finally {
          setState("idle");
        }
      };
      r.start();
      rec.current = r;
      setState("rec");
    } catch {
      setError("Нет доступа к микрофону");
    }
  };

  return (
    <>
      <button
        type="button"
        className={`mic ${state}`}
        disabled={state === "busy"}
        onClick={() => (state === "rec" ? rec.current?.stop() : void start())}
        aria-label={state === "rec" ? "Остановить запись" : "Сказать голосом"}
        title={error ?? (state === "rec" ? "Остановить" : "Голосом")}
      >
        {state === "busy" ? "…" : state === "rec" ? "■" : "🎙"}
      </button>
      {error && <span className="error small">{error}</span>}
    </>
  );
}
