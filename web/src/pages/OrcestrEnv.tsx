import { useState } from "react";
import type { Env } from "../api/orcestr";
import { useRead, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";

const KEY = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** .env сервиса: правка по одной переменной. Контейнеры видят изменения после «Применить» (compose up -d). */
export function EnvEditor({ server, service }: { server: string; service: string }) {
  const ref = { server, service };
  const env = useRead<Env>("orcestr.env", ref);
  const set = useWrite("orcestr.env_set");
  const unset = useWrite("orcestr.env_unset");
  const apply = useWrite("orcestr.apply");
  const [changed, setChanged] = useState(false);
  const [shown, setShown] = useState<Record<string, string> | null>(null);
  const [revealError, setRevealError] = useState<string | null>(null);

  // У сервиса нет .env (или orcestr не знает, где он) — блока нет
  if (!env.data) return null;
  const { entries, missing, extra } = env.data;
  const error = set.error ?? unset.error ?? apply.error;

  const save = (key: string, value: string) =>
    set.mutate(
      { ...ref, key, value },
      {
        onSuccess: () => {
          setChanged(true);
          if (shown) setShown({ ...shown, [key]: value });
        },
      },
    );
  const remove = (key: string) => unset.mutate({ ...ref, key }, { onSuccess: () => setChanged(true) });

  const reveal = async () => {
    if (shown) return setShown(null);
    const r = await fetch(`/api/orcestr/env/${server}/${service}`);
    if (r.ok) {
      setShown(await r.json());
      setRevealError(null);
    } else {
      setRevealError((await r.json().catch(() => null))?.detail ?? `HTTP ${r.status}`);
    }
  };

  return (
    <div className="group">
      <h2 className="row">
        .env
        {entries.some((e) => e.secret) && (
          <button className="link small" onClick={reveal}>
            {shown ? "Скрыть" : "Показать"}
          </button>
        )}
        {changed && (
          <span className="push">
            <ConfirmButton disabled={apply.isPending} onConfirm={() => apply.mutate(ref, { onSuccess: () => setChanged(false) })}>
              {apply.isPending ? "…" : "Применить"}
            </ConfirmButton>
          </span>
        )}
      </h2>
      {(error || revealError) && <p className="error small">{error?.message ?? revealError}</p>}
      <ul className="list env">
        {entries.map((e) => (
          <EnvRow
            key={e.key}
            name={e.key}
            value={shown?.[e.key] ?? e.value}
            editable={!e.secret || shown !== null}
            odd={extra.includes(e.key)}
            busy={set.isPending || unset.isPending}
            onSave={(v) => save(e.key, v)}
            onRemove={() => remove(e.key)}
          />
        ))}
        {missing.map((m) => (
          <EnvRow
            key={m.key}
            name={m.key}
            value={m.default}
            editable
            fallback
            busy={set.isPending}
            onSave={(v) => save(m.key, v)}
          />
        ))}
      </ul>
      <NewVar onAdd={save} busy={set.isPending} />
    </div>
  );
}

function EnvRow(props: {
  name: string;
  value: string;
  editable: boolean;
  odd?: boolean;
  fallback?: boolean;
  busy: boolean;
  onSave: (value: string) => void;
  onRemove?: () => void;
}) {
  const { name, value, editable, odd, fallback, busy, onSave, onRemove } = props;
  const [editing, setEditing] = useState(false);
  // Секрет под маской правится с пустого поля: маску в значение не превращаем
  const [text, setText] = useState("");

  const start = () => {
    setText(editable ? value : "");
    setEditing(true);
  };
  const save = () => {
    setEditing(false);
    // Значение по умолчанию можно записать явно; пустое поле под маской — не «стереть секрет»
    if (fallback || (editable ? text !== value : text !== "")) onSave(text);
  };

  return (
    <li>
      <span className={`key mono ${odd ? "warn" : ""} ${fallback ? "muted" : ""}`} title={odd ? "Нет в .env.example" : undefined}>
        {name}
      </span>
      <div className="grow">
        {editing ? (
          <input
            autoFocus
            className="inline mono"
            value={text}
            placeholder={editable ? undefined : "Новое значение"}
            onChange={(e) => setText(e.target.value)}
            onBlur={() => setEditing(false)}
            onKeyDown={(e) => {
              if (e.key === "Enter") save();
              if (e.key === "Escape") setEditing(false);
            }}
            aria-label={name}
          />
        ) : (
          <button className={`link left mono ${fallback ? "" : "value"}`} disabled={busy} onClick={start} title={fallback ? "По умолчанию" : undefined}>
            {value || " "}
          </button>
        )}
      </div>
      {onRemove && (
        <span className="on-hover">
          <ConfirmButton disabled={busy} onConfirm={onRemove}>
            Удалить
          </ConfirmButton>
        </span>
      )}
    </li>
  );
}

function NewVar({ onAdd, busy }: { onAdd: (key: string, value: string) => void; busy: boolean }) {
  const [text, setText] = useState("");
  const eq = text.indexOf("=");
  const key = (eq < 0 ? text : text.slice(0, eq)).trim();
  const valid = eq > 0 && KEY.test(key);

  return (
    <form
      className="add"
      onSubmit={(e) => {
        e.preventDefault();
        if (!valid || busy) return;
        onAdd(key, text.slice(eq + 1));
        setText("");
      }}
    >
      <input
        className={`mono ${text && !valid ? "invalid" : ""}`}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="KEY=значение"
        aria-label="Новая переменная"
      />
    </form>
  );
}
