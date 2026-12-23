import { useState } from "react";
import type { ToolInfo } from "../api/client";

type Prop = { type?: string; title?: string; default?: unknown; enum?: unknown[] };
type Schema = { properties?: Record<string, Prop>; required?: string[] };

const schemaOf = (tool: ToolInfo) => tool.input as Schema;

export function hasFields(tool: ToolInfo): boolean {
  return Object.keys(schemaOf(tool).properties ?? {}).length > 0;
}

/** Форма из JSON Schema аргументов инструмента: строки, числа, флаги и списки значений. */
export function ToolForm({
  tool,
  busy,
  onSubmit,
}: {
  tool: ToolInfo;
  busy: boolean;
  onSubmit: (args: Record<string, unknown>) => void;
}) {
  const { properties = {}, required = [] } = schemaOf(tool);
  const [values, setValues] = useState<Record<string, unknown>>(() =>
    Object.fromEntries(Object.entries(properties).map(([k, p]) => [k, p.default ?? (p.type === "boolean" ? false : "")])),
  );

  const set = (key: string, value: unknown) => setValues((v) => ({ ...v, [key]: value }));

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const args: Record<string, unknown> = {};
    for (const [key, prop] of Object.entries(properties)) {
      const v = values[key];
      if (v === "" && !required.includes(key)) continue;
      args[key] = prop.type === "integer" || prop.type === "number" ? Number(v) : v;
    }
    onSubmit(args);
  };

  return (
    <form className="form" onSubmit={submit}>
      {Object.entries(properties).map(([key, prop], i) => (
        <label key={key} className={prop.type === "boolean" ? "check" : undefined}>
          <span>{prop.title ?? key}</span>
          {prop.enum ? (
            <select value={String(values[key])} onChange={(e) => set(key, e.target.value)}>
              {prop.enum.map((opt) => (
                <option key={String(opt)}>{String(opt)}</option>
              ))}
            </select>
          ) : prop.type === "boolean" ? (
            <input type="checkbox" checked={Boolean(values[key])} onChange={(e) => set(key, e.target.checked)} />
          ) : (
            <input
              autoFocus={i === 0}
              type={prop.type === "integer" || prop.type === "number" ? "number" : "text"}
              required={required.includes(key)}
              value={String(values[key] ?? "")}
              onChange={(e) => set(key, e.target.value)}
            />
          )}
        </label>
      ))}
      <button className="primary" disabled={busy}>
        {tool.kind === "write" ? "Выполнить" : "Показать"}
      </button>
    </form>
  );
}
