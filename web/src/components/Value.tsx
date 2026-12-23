import { ago } from "../lib/format";

/** Любой результат инструмента: список объектов — таблицей, объект — парами, остальное — текстом. */
export function Value({ value }: { value: unknown }) {
  if (Array.isArray(value)) {
    if (value.length === 0) return <p className="muted">Пусто</p>;
    if (value.every(isObject)) {
      const cols = [...new Set(value.flatMap((row) => Object.keys(row)))].slice(0, 6);
      return (
        <table>
          <thead>
            <tr>
              {cols.map((c) => (
                <th key={c}>{c}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {value.map((row, i) => (
              <tr key={i}>
                {cols.map((c) => (
                  <td key={c}>{text(row[c], c)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    return <p>{value.map((v) => text(v)).join(", ")}</p>;
  }
  if (isObject(value)) {
    return (
      <dl>
        {Object.entries(value).map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{text(v, k)}</dd>
          </div>
        ))}
      </dl>
    );
  }
  return <p>{text(value)}</p>;
}

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

// Время в хабе — unix-секунды в полях `at` и `*_at`
const isTime = (key?: string) => key === "at" || key?.endsWith("_at");

function text(v: unknown, key?: string): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number" && isTime(key)) return ago(v);
  return typeof v === "object" ? JSON.stringify(v) : String(v);
}
