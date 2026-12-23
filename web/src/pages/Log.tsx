import { useAudit, useTools } from "../api/queries";
import { ago, formatArgs } from "../lib/format";

const STATUS: Record<string, string> = {
  done: "Выполнено",
  pending: "Ждёт",
  rejected: "Отклонено",
  error: "Ошибка",
};

export function Log() {
  const audit = useAudit();
  const tools = useTools();
  const title = (name: string) => tools.data?.find((t) => t.name === name)?.title ?? name;

  return (
    <section>
      <h1>Журнал</h1>
      {audit.data?.length === 0 && <p className="muted empty">Пусто</p>}
      <ul className="list">
        {audit.data?.map((e) => (
          <li key={e.id}>
            <span className={`dot ${e.status}`} title={STATUS[e.status] ?? e.status} />
            <div className="grow">
              <div>{title(e.tool)}</div>
              <div className="muted small">{e.error ?? formatArgs(e.args)}</div>
            </div>
            <span className="muted small">{e.actor}</span>
            <span className="muted small time">{ago(e.at)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
