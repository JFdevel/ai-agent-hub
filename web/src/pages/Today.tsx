import { Link } from "react-router";
import { useDecide, usePending, useToday, useTools } from "../api/queries";
import { ago, formatArgs } from "../lib/format";

export function Today() {
  const pending = usePending();
  const today = useToday();
  const tools = useTools();
  const decide = useDecide();
  const title = (name: string) => tools.data?.find((t) => t.name === name)?.title ?? name;
  const empty = pending.data?.length === 0 && today.data?.length === 0;

  return (
    <section>
      <h1>Сегодня</h1>
      {empty && <p className="muted empty">Пусто</p>}
      <ul className="list">
        {pending.data?.map((c) => (
          <li key={c.id}>
            <span className="dot pending" />
            <div className="grow">
              <div>{title(c.tool)}</div>
              <div className="muted small">
                {formatArgs(c.args)}
                {Object.keys(c.args).length > 0 && " · "}
                {c.actor} · {ago(c.created_at)}
              </div>
            </div>
            <button className="primary" disabled={decide.isPending} onClick={() => decide.mutate({ id: c.id, approve: true })}>
              Подтвердить
            </button>
            <button disabled={decide.isPending} onClick={() => decide.mutate({ id: c.id, approve: false })}>
              Отклонить
            </button>
          </li>
        ))}
        {today.data?.map((item, i) => {
          const body = (
            <>
              <span className={`dot ${item.level}`} />
              <div className="grow">
                <div>{item.title}</div>
                {item.detail && <div className="muted small">{item.detail}</div>}
              </div>
              {item.at !== null && <span className="muted small time">{ago(item.at)}</span>}
            </>
          );
          return <li key={`${item.source}-${i}`}>{item.href ? <Link to={item.href}>{body}</Link> : body}</li>;
        })}
      </ul>
    </section>
  );
}
