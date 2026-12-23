import { Link } from "react-router";
import { DOT, type Alert, type Backup, type NodeCopy, type NodeStatus, type Point, type Server, type Service } from "../api/orcestr";
import { useRead, useTools, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { Spark } from "../components/Spark";
import { Title } from "../components/Title";
import { ago, bytes, duration, pct } from "../lib/format";

const clock = new Intl.DateTimeFormat("ru", { hour: "2-digit", minute: "2-digit" });

export function Orcestr() {
  const servers = useRead<Server[]>("orcestr.servers", undefined, 15_000);
  const services = useRead<Service[]>("orcestr.services", undefined, 15_000);
  const alerts = useRead<Alert[]>("orcestr.alerts", undefined, 15_000);
  const backups = useRead<Backup[]>("orcestr.backups", undefined, 60_000);
  // Узел на ПК есть, только если хабу задан его токен — тогда есть и инструмент
  const tools = useTools();
  const hasNode = !!tools.data?.some((t) => t.name === "node.status");
  const node = useRead<NodeStatus>("node.status", undefined, 60_000, hasNode);
  const error = servers.error ?? services.error;

  return (
    <section>
      <Title module="orcestr">Серверы</Title>
      {error && <p className="error">{String(error.message)}</p>}

      {alerts.data && alerts.data.length > 0 && (
        <div className="group">
          <h2>Тревоги</h2>
          <ul className="list">
            {alerts.data.map((a) => (
              <AlertRow key={a.key} alert={a} />
            ))}
          </ul>
        </div>
      )}

      {servers.data?.map((srv) => (
        <div key={srv.id} className="group">
          <ServerHead server={srv} link />
          <ul className="list">
            {services.data
              ?.filter((s) => s.server === srv.id)
              .map((s) => (
                <ServiceRow key={s.id} service={s} />
              ))}
          </ul>
        </div>
      ))}

      {backups.data && backups.data.length > 0 && (
        <div className="group">
          <h2 className="row">
            Бэкапы
            {node.data && <NodeLine node={node.data} />}
          </h2>
          <ul className="list">
            {backups.data.map((b) => (
              <BackupRow
                key={`${b.server}/${b.job}`}
                backup={b}
                copy={node.data ? (node.data.copies.find((c) => c.server === b.server && c.job === b.job) ?? null) : undefined}
              />
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/** Шапка сервера: связь, метрики со спарклайнами, упавшие юниты. Без link имя не показывается — оно уже в заголовке. */
export function ServerHead({ server: s, link = false }: { server: Server; link?: boolean }) {
  const metrics = useRead<Point[]>("orcestr.metrics", { server: s.id, range: "24h" }, 60_000);
  const series = metrics.data ?? [];
  const notes = [
    s.up_at !== null && `работает ${duration(Date.now() / 1000 - s.up_at)}`,
    s.failed_units.length > 0 && `упали юниты: ${s.failed_units.join(", ")}`,
  ].filter(Boolean);

  return (
    <div className="server">
      {link && (
        <h2>
          <span className={`dot ${DOT[s.status] ?? ""}`} title={s.status} />
          <Link to={`/orcestr/${s.id}`}>{s.name}</Link>
        </h2>
      )}
      {s.error && <p className="error small">{s.error}</p>}
      <div className="meters">
        <Meter label="CPU" value={pct(s.cpu)} spark={series.map((p) => p.cpu)} />
        <Meter label="Память" value={pct(s.mem_pct)} spark={series.map((p) => p.mem_pct)} />
        <Meter label="Диск" value={pct(s.disk_pct)} />
        <Meter label="Load" value={s.load1 === null ? "—" : s.load1.toFixed(2)} />
      </div>
      <div className="muted small">
        {notes.join(" · ")}
        {s.reboot_required && <span className="warn">{notes.length > 0 && " · "}нужна перезагрузка</span>}
      </div>
    </div>
  );
}

function Meter({ label, value, spark }: { label: string; value: string; spark?: (number | null)[] }) {
  return (
    <div className="meter">
      <div className="muted small">{label}</div>
      <div className="value">{value}</div>
      {spark && <Spark values={spark} label={`${label} за сутки`} />}
    </div>
  );
}

function ServiceRow({ service: s }: { service: Service }) {
  const restart = useWrite("orcestr.restart");
  const deploy = useWrite("orcestr.deploy");
  const ref = { server: s.server, service: s.id };
  const busy = restart.isPending || deploy.isPending;
  const error = restart.error ?? deploy.error;

  return (
    <li>
      <Link to={`/orcestr/${s.server}/${s.id}`}>
        <span className={`dot ${DOT[s.status] ?? ""}`} title={s.status} />
        <div className="grow">
          <div>{s.title}</div>
          {(s.problems.length > 0 || error) && (
            <div className={error ? "error small" : "muted small"}>{error?.message ?? s.problems.join(" · ")}</div>
          )}
        </div>
      </Link>
      <ConfirmButton disabled={busy} onConfirm={() => restart.mutate(ref)}>
        {restart.isPending ? "…" : "Рестарт"}
      </ConfirmButton>
      <ConfirmButton disabled={busy} onConfirm={() => deploy.mutate(ref)}>
        {deploy.isPending ? "…" : "Деплой"}
      </ConfirmButton>
    </li>
  );
}

export function AlertRow({ alert: a }: { alert: Alert }) {
  const mute = useWrite("orcestr.mute");
  const unmute = useWrite("orcestr.unmute");
  const muted = a.muted_until !== null;
  const body = (
    <>
      <span className={`dot ${muted ? "" : (DOT[a.severity] ?? "warning")}`} />
      <div className="grow">
        <div>{a.title}</div>
        <div className={mute.error || unmute.error ? "error small" : "muted small"}>
          {(mute.error ?? unmute.error)?.message ??
            [a.detail, muted && `тишина до ${clock.format(a.muted_until! * 1000)}`].filter(Boolean).join(" · ")}
        </div>
      </div>
      <span className="muted small time">{ago(a.started_at)}</span>
    </>
  );

  return (
    <li>
      {a.server && a.service ? <Link to={`/orcestr/${a.server}/${a.service}`}>{body}</Link> : body}
      {muted ? (
        <button disabled={unmute.isPending} onClick={() => unmute.mutate({ key: a.key })}>
          Вернуть
        </button>
      ) : (
        <button disabled={mute.isPending} onClick={() => mute.mutate({ key: a.key, minutes: 60 })} title="На час">
          Тишина
        </button>
      )}
    </li>
  );
}

function NodeLine({ node: n }: { node: NodeStatus }) {
  if (n.seen_at === null) return <span className="muted small">ПК ещё не подключался</span>;
  return (
    <span className={`small ${n.online && !n.errors.length ? "muted" : "warn"}`} title={n.errors.join("\n") || undefined}>
      {[n.host ?? "ПК", ago(n.seen_at), n.free !== null && `свободно ${bytes(n.free)}`, n.errors.length > 0 && "ошибки"]
        .filter(Boolean)
        .join(" · ")}
    </span>
  );
}

/** copy: undefined — узла нет; null — узел есть, а копии этого задания у него нет. */
function BackupRow({ backup: b, copy }: { backup: Backup; copy?: NodeCopy | null }) {
  const run = useWrite("orcestr.backup");
  const running = b.running || run.isPending;
  const dot = running ? "pending" : b.failed ? "critical" : b.ok_at ? "done" : "";

  return (
    <li>
      <span className={`dot ${dot}`} />
      <div className="grow">
        <div>{b.job}</div>
        <div className={b.error || run.error ? "error small" : "muted small"}>
          {run.error?.message ?? b.error ?? [b.kind, b.size !== null && bytes(b.size)].filter(Boolean).join(" · ")}
          {copy !== undefined && b.download !== null && <CopyNote copy={copy} okAt={b.ok_at} />}
        </div>
      </div>
      <span className="muted small time" title={b.next_at ? `Следующий ${ago(b.next_at)}` : undefined}>
        {b.ok_at ? ago(b.ok_at) : "—"}
      </span>
      {/* Ссылка есть всегда, чтобы кнопки стояли ровно */}
      <a
        className={`button ${b.download === null ? "hidden" : ""}`}
        href={b.download === null ? undefined : `/api/orcestr/backups/${b.download}`}
        download
      >
        Скачать
      </a>
      <button disabled={running} onClick={() => run.mutate({ server: b.server, job: b.job })}>
        {running ? "…" : "Сейчас"}
      </button>
    </li>
  );
}

/** Копия на ПК: свежая — та же, что последний снимок на сервере; иначе — от какого она числа. */
function CopyNote({ copy, okAt }: { copy: NodeCopy | null; okAt: number | null }) {
  if (!copy) return <span className="warn"> · на ПК нет</span>;
  const fresh = okAt === null || copy.at >= okAt - 1;
  return <span className={fresh ? undefined : "warn"}> · на ПК{fresh ? "" : ` от ${ago(copy.at)}`}</span>;
}
