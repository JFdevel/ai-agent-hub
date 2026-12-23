import { useState } from "react";
import { useRead, useWrite } from "../api/queries";
import { Title } from "../components/Title";
import { ago } from "../lib/format";

type App = { package: string; category: string; evening_minutes: number; total_minutes: number };
type NightRow = {
  date: string;
  total_minutes: number;
  evening_minutes: number;
  goal_minutes: number | null;
  goal_met: boolean;
  streak: number;
  xp: number;
  freeze_used: boolean;
  apps: App[];
  received_at: number;
};
type Status = { paired: boolean; paired_at: number | null; last_at: number | null };
type Pairing = { link: string; qr: string };

const short = (pkg: string) => pkg.split(".").at(-1) ?? pkg;

export function Night() {
  const status = useRead<Status>("night.status");
  const nights = useRead<NightRow[]>("night.nights", { days: 28 });
  const [open, setOpen] = useState<string | null>(null);
  const shown = [...(nights.data ?? [])].reverse();
  const top = Math.max(30, ...shown.map((n) => Math.max(n.evening_minutes, n.goal_minutes ?? 0)));
  const last = nights.data?.[0];
  const picked = nights.data?.find((n) => n.date === open) ?? last;

  return (
    <section>
      <Title module="night">Ночник</Title>
      {status.data && (
        <p className="muted small">
          {status.data.last_at ? `Телефон присылал ${ago(status.data.last_at)}` : status.data.paired ? "Телефон привязан, итогов ещё не было" : "Телефон не привязан"}
          {last && ` · стрик ${last.streak}`}
        </p>
      )}

      {shown.length > 0 && (
        <div className="nights" role="list">
          {shown.map((n) => (
            <button
              key={n.date}
              role="listitem"
              className={`night ${n.goal_met ? "met" : "missed"} ${picked?.date === n.date ? "active" : ""}`}
              onClick={() => setOpen(n.date)}
              title={`${n.date}: ${n.evening_minutes} мин после отбоя${n.goal_minutes !== null ? `, цель ${n.goal_minutes}` : ""}`}
            >
              <span className="bar" style={{ height: `${(n.evening_minutes / top) * 100}%` }} />
              {n.goal_minutes !== null && <span className="goal" style={{ bottom: `${(n.goal_minutes / top) * 100}%` }} />}
            </button>
          ))}
        </div>
      )}

      {picked && (
        <div className="group">
          <h2>
            {picked.date} · {picked.evening_minutes} мин после отбоя
            {picked.goal_minutes !== null && <span className="muted"> из {picked.goal_minutes}</span>}
          </h2>
          <p className="muted small">
            {picked.goal_met ? "Уложился" : "Не уложился"}
            {picked.freeze_used && " · заморозка"} · за сутки {picked.total_minutes} мин
          </p>
          <ul className="list">
            {picked.apps
              .filter((a) => a.evening_minutes > 0)
              .map((a) => (
                <li key={a.package}>
                  <span className="grow">
                    {short(a.package)} <span className="muted small">· {a.package}</span>
                  </span>
                  <span className="muted small">{a.evening_minutes} мин</span>
                </li>
              ))}
          </ul>
        </div>
      )}

      <Pair paired={status.data?.paired ?? false} />
    </section>
  );
}

function Pair({ paired }: { paired: boolean }) {
  const pair = useWrite("night.pair");
  const result = pair.data?.result as Pairing | undefined;
  return (
    <div className="group">
      <h2>{paired ? "Другой телефон" : "Привязать телефон"}</h2>
      {result ? (
        <div className="pairing">
          <img src={result.qr} alt="QR для Ночника" width={220} height={220} />
          <p className="muted small">Камерой телефона — откроется Ночник и спросит, отправлять ли итоги.</p>
          <a className="small" href={result.link}>
            Открыть на этом телефоне
          </a>
        </div>
      ) : paired ? (
        <button disabled={pair.isPending} onClick={() => pair.mutate({})}>
          Новый QR
        </button>
      ) : (
        <button className="primary" disabled={pair.isPending} onClick={() => pair.mutate({})}>
          Показать QR
        </button>
      )}
      {paired && !result && <p className="muted small">Новый QR отвяжет прежний телефон.</p>}
      {pair.error && <p className="error small">{pair.error.message}</p>}
    </div>
  );
}
