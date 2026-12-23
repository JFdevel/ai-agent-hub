import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, runTool, type Outcome, type ToolInfo } from "../api/client";
import { keys, useAgent, useTools } from "../api/queries";
import { AgentChat } from "./Agent";
import { Mic } from "./Mic";
import { hasFields, ToolForm } from "./ToolForm";
import { Value } from "./Value";

export function usePalette() {
  const [isOpen, setOpen] = useState(false);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  return { isOpen, open: () => setOpen(true), close: () => setOpen(false) };
}

/** ⌘K: все инструменты реестра и вопрос агенту. Без аргументов — сразу, с аргументами — форма. */
export function Palette({ onClose }: { onClose: () => void }) {
  const tools = useTools();
  const agent = useAgent();
  const qc = useQueryClient();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [tool, setTool] = useState<ToolInfo | null>(null);
  const [question, setQuestion] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (tools.data ?? []).filter((t) => !q || t.title.toLowerCase().includes(q) || t.name.includes(q));
  }, [tools.data, query]);

  // Последний пункт — вопрос агенту: если команда не нашлась, он же первый
  const canAsk = Boolean(agent.data) && query.trim().length > 0;
  const count = matches.length + (canAsk ? 1 : 0);
  const open = tool !== null || question !== null;

  useEffect(() => setActive(0), [query]);

  const run = async (t: ToolInfo, args: Record<string, unknown> = {}) => {
    setBusy(true);
    try {
      const out = await runTool(t.name, args);
      setOutcome(out);
      if (t.kind === "write") await qc.invalidateQueries({ queryKey: keys.data });
    } catch (e) {
      const detail = e instanceof ApiError && Array.isArray(e.detail) ? "Проверьте поля" : String(e);
      setOutcome({ status: "error", error: detail });
    } finally {
      setBusy(false);
    }
  };

  const choose = (t: ToolInfo) => {
    setTool(t);
    setOutcome(null);
    if (!hasFields(t)) void run(t);
  };

  const pick = (i: number) => {
    const t = matches[i];
    if (t) choose(t);
    else if (canAsk) setQuestion(query.trim());
  };

  const back = () => {
    setTool(null);
    setQuestion(null);
    setOutcome(null);
    input.current?.focus();
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      if (open) back();
      else onClose();
    } else if (!open && e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => Math.min(i + 1, count - 1));
    } else if (!open && e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (!open && e.key === "Enter" && active < count) {
      e.preventDefault();
      pick(active);
    }
  };

  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="palette" onMouseDown={(e) => e.stopPropagation()} onKeyDown={onKey}>
        {question !== null ? (
          <AgentChat question={question} onBack={back} />
        ) : tool ? (
          <div className="palette-tool">
            <header>
              <button className="link" onClick={back} aria-label="Назад">
                ←
              </button>
              <strong>{tool.title}</strong>
            </header>
            {hasFields(tool) && <ToolForm tool={tool} busy={busy} onSubmit={(args) => run(tool, args)} />}
            {busy && !hasFields(tool) && <p className="muted">…</p>}
            {outcome && <OutcomeView outcome={outcome} />}
          </div>
        ) : (
          <>
            <div className="palette-input">
              <input
                ref={input}
                autoFocus
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder={agent.data ? "Команда или вопрос" : "Команда"}
                aria-label="Команда"
              />
              {/* Сказанное голосом — сразу вопрос агенту: «новая идея: …», «что с ботами» */}
              <Mic onText={(t) => (agent.data ? setQuestion(t) : setQuery(t))} />
            </div>
            <ul role="listbox">
              {matches.map((t, i) => (
                <li
                  key={t.name}
                  role="option"
                  aria-selected={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => choose(t)}
                >
                  <span>{t.title}</span>
                  <span className="muted mono">{t.name}</span>
                </li>
              ))}
              {canAsk && (
                <li
                  role="option"
                  aria-selected={active === matches.length}
                  onMouseEnter={() => setActive(matches.length)}
                  onClick={() => pick(matches.length)}
                >
                  <span>Спросить агента</span>
                  <span className="muted">{query.trim()}</span>
                </li>
              )}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}

function OutcomeView({ outcome }: { outcome: Outcome }) {
  if (outcome.status === "error") return <p className="error">{outcome.error}</p>;
  if (outcome.status === "pending") return <p className="muted">Ждёт подтверждения</p>;
  if (outcome.result === null || outcome.result === undefined) return <p className="muted">Готово</p>;
  return (
    <div className="result">
      <Value value={outcome.result} />
    </div>
  );
}
