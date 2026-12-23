import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { askAgent, type Answer, type Step } from "../api/client";
import { keys, useDecide, useTools } from "../api/queries";
import { formatArgs } from "../lib/format";
import { Mic } from "./Mic";

type Turn = { question: string; answer?: Answer; error?: string };

/** Разговор с агентом внутри палитры. Его записи — подтверждения: решаются прямо здесь. */
export function AgentChat({ question, onBack }: { question: string; onBack: () => void }) {
  const qc = useQueryClient();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const history = useRef<Record<string, unknown>[]>([]);
  const started = useRef(false);
  const box = useRef<HTMLDivElement>(null);

  const send = async (q: string) => {
    setTurns((t) => [...t, { question: q }]);
    setBusy(true);
    const done = (turn: Turn) => setTurns((t) => [...t.slice(0, -1), turn]);
    try {
      const answer = await askAgent([...history.current, { role: "user", content: q }]);
      history.current = answer.messages;
      done({ question: q, answer });
      // Агент мог что-то прочитать заново или предложить запись — обновляем экран и «Сегодня»
      await qc.invalidateQueries({ queryKey: keys.data });
    } catch (e) {
      done({ question: q, error: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    // StrictMode в разработке вызывает эффект дважды — вопрос уходит один раз
    if (started.current) return;
    started.current = true;
    void send(question);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  useLayoutEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [turns, busy]);

  return (
    <div className="palette-tool agent">
      <header>
        <button className="link" onClick={onBack} aria-label="Назад">
          ←
        </button>
        <strong>Агент</strong>
      </header>
      <div className="chat" ref={box}>
        {turns.map((t, i) => (
          <div key={i} className="turn">
            <div className="question">{t.question}</div>
            {t.answer?.steps.map((s, j) => (
              <StepRow key={j} step={s} />
            ))}
            {t.answer && (
              <div className="reply">
                <Rich text={t.answer.reply} />
              </div>
            )}
            {t.error && <p className="error">{t.error}</p>}
          </div>
        ))}
        {busy && <p className="muted">…</p>}
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim() || busy) return;
          void send(text.trim());
          setText("");
        }}
      >
        <input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="Ещё вопрос" aria-label="Вопрос агенту" />
        <Mic onText={(t) => !busy && void send(t)} />
      </form>
    </div>
  );
}

function StepRow({ step: s }: { step: Step }) {
  const tools = useTools();
  const decide = useDecide();
  const [decided, setDecided] = useState<"approved" | "rejected" | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const title = tools.data?.find((t) => t.name === s.tool)?.title ?? s.tool;
  const args = formatArgs(s.args);
  const dot = s.status === "error" || failed ? "error" : s.status === "pending" && !decided ? "pending" : "done";

  const answer = (approve: boolean) =>
    decide.mutate(
      { id: s.confirmation!, approve },
      {
        onSuccess: (out) => {
          setDecided(approve ? "approved" : "rejected");
          if (out.status === "error") setFailed(out.error ?? "не выполнилось");
        },
      },
    );

  return (
    <div className="step">
      <span className={`dot ${decided === "rejected" ? "" : dot}`} />
      <span className="grow">
        {title}
        {args && <span className="muted"> · {args}</span>}
        {s.error && <span className="error"> · {s.error}</span>}
        {(decide.error || failed) && <span className="error"> · {decide.error?.message ?? failed}</span>}
      </span>
      {s.status === "pending" && !decided && (
        <>
          <button className="primary" disabled={decide.isPending} onClick={() => answer(true)}>
            Подтвердить
          </button>
          <button disabled={decide.isPending} onClick={() => answer(false)}>
            Отклонить
          </button>
        </>
      )}
      {decided && <span className="muted small">{decided === "approved" ? "Подтверждено" : "Отклонено"}</span>}
    </div>
  );
}

/** Модели всё равно пишут немного Markdown: **жирный**, `код`, заголовки «#». Остальное — как есть. */
function Rich({ text }: { text: string }) {
  return text.split("\n").map((line, i) => {
    const heading = /^#{1,6}\s+/.test(line);
    const parts = line.replace(/^#{1,6}\s+/, "").split(/(\*\*[^*]+\*\*|`[^`]+`)/);
    const body = parts.map((p, j) =>
      p.startsWith("**") && p.endsWith("**") && p.length > 4 ? (
        <strong key={j}>{p.slice(2, -2)}</strong>
      ) : p.startsWith("`") && p.endsWith("`") && p.length > 2 ? (
        <code key={j}>{p.slice(1, -1)}</code>
      ) : (
        p
      ),
    );
    // Пустая строка остаётся отступом между абзацами
    return <div key={i}>{heading ? <strong>{body}</strong> : line ? body : "\u00a0"}</div>;
  });
}
