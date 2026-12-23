import { useLayoutEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";
import { DOT, type Alert, type Deploy, type Line, type Past, type ServiceDetail } from "../api/orcestr";
import { useRead, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { Title } from "../components/Title";
import { ago, bytes, duration, pct } from "../lib/format";
import { AlertRow } from "./Orcestr";
import { EnvEditor } from "./OrcestrEnv";

export function OrcestrService() {
  const { server = "", service = "" } = useParams();
  const ref = { server, service };
  const detail = useRead<ServiceDetail>("orcestr.service", ref, 10_000);
  const alerts = useRead<Alert[]>("orcestr.alerts", undefined, 15_000);
  const restart = useWrite("orcestr.restart");
  const deploy = useWrite("orcestr.deploy");
  const s = detail.data;
  const busy = restart.isPending || deploy.isPending;
  const open = alerts.data?.filter((a) => a.server === server && a.service === service) ?? [];
  const error = detail.error ?? restart.error ?? deploy.error;

  return (
    <section>
      <Title module="orcestr">
        <Link to="/orcestr" className="muted">
          Серверы
        </Link>
        <span className="muted">/</span>
        {s?.title ?? service}
        {s && <span className={`dot ${DOT[s.status] ?? ""}`} title={s.status} />}
      </Title>
      {error && <p className="error">{String(error.message)}</p>}

      {s && (
        <>
          <div className="actions">
            <ConfirmButton disabled={busy} onConfirm={() => restart.mutate(ref)}>
              {restart.isPending ? "…" : "Рестарт"}
            </ConfirmButton>
            <ConfirmButton disabled={busy} onConfirm={() => deploy.mutate(ref)}>
              {deploy.isPending ? "…" : "Деплой"}
            </ConfirmButton>
            {s.repo && (
              <a className="muted small" href={s.repo} target="_blank" rel="noreferrer">
                {s.repo.replace(/^https:\/\/github\.com\//, "")} ↗
              </a>
            )}
          </div>

          {(open.length > 0 || s.problems.length > 0) && (
            <div className="group">
              <ul className="list">
                {open.map((a) => (
                  <AlertRow key={a.key} alert={a} />
                ))}
                {s.problems
                  .filter((p) => !open.some((a) => a.title === p || a.detail === p))
                  .map((p) => (
                    <li key={p}>
                      <span className="dot warning" />
                      <div className="grow">{p}</div>
                    </li>
                  ))}
              </ul>
            </div>
          )}

          <div className="group">
            <h2>Контейнеры</h2>
            <ul className="list">
              {s.containers.map((c) => (
                <li key={c.name}>
                  <span className={`dot ${c.state !== "running" ? "critical" : c.health === "unhealthy" ? "warning" : "done"}`} />
                  <div className="grow">
                    <div className="mono">{c.name}</div>
                    <div className="muted small">
                      {[
                        c.health ?? c.state,
                        c.started_at !== null && `работает ${duration(Date.now() / 1000 - c.started_at)}`,
                        c.restarts > 0 && `рестартов ${c.restarts}`,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                  </div>
                  <span className="muted small" title="CPU">
                    {pct(c.cpu)}
                  </span>
                  <span className="muted small time" title="Память">
                    {c.mem === null ? "—" : bytes(c.mem)}
                  </span>
                </li>
              ))}
            </ul>
          </div>

          <Logs server={server} service={service} containers={s.containers.map((c) => c.name)} />
          <Errors server={server} service={service} />
          {s.deploy && <DeployInfo server={server} service={service} deploy={s.deploy} />}
          <EnvEditor server={server} service={service} />
          <History server={server} service={service} />
        </>
      )}
    </section>
  );
}

function Logs({ server, service, containers }: { server: string; service: string; containers: string[] }) {
  const [container, setContainer] = useState(containers[0]);
  const lines = useRead<Line[]>("orcestr.tail", { server, service, container, tail: 300 }, 5_000);
  const box = useRef<HTMLPreElement>(null);
  const pinned = useRef(true);

  // Новые строки прокручивают вниз, только если пользователь сам не ушёл читать выше
  useLayoutEffect(() => {
    const el = box.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [lines.data]);

  return (
    <div className="group">
      <h2 className="row">
        Логи
        {containers.length > 1 &&
          containers.map((c) => (
            <button key={c} className={`link small ${c === container ? "on" : ""}`} onClick={() => setContainer(c)}>
              {c}
            </button>
          ))}
      </h2>
      {lines.error && <p className="error small">{lines.error.message}</p>}
      <pre
        ref={box}
        className="log"
        onScroll={(e) => {
          const el = e.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}
      >
        {lines.data?.map((l, i) => (
          <div key={i} className={level(l.level)}>
            {l.text}
          </div>
        ))}
      </pre>
    </div>
  );
}

function Errors({ server, service }: { server: string; service: string }) {
  const errors = useRead<Line[]>("orcestr.logs", { server, service, level: "error", limit: 20 }, 30_000);
  if (!errors.data?.length) return null;
  return (
    <div className="group">
      <h2>Ошибки</h2>
      <ul className="list">
        {errors.data.map((e, i) => {
          const [first, ...rest] = e.text.split("\n");
          return (
            <li key={i}>
              <span className="dot critical" />
              <div className="grow">
                {rest.length > 0 ? (
                  <details>
                    <summary className="mono">{first}</summary>
                    <pre className="log">{rest.join("\n")}</pre>
                  </details>
                ) : (
                  <div className="mono">{first}</div>
                )}
              </div>
              {e.at !== null && <span className="muted small time">{ago(e.at)}</span>}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function DeployInfo({ server, service, deploy: d }: { server: string; service: string; deploy: Deploy }) {
  const [open, setOpen] = useState(false);
  const log = useRead<Line[]>("orcestr.deploy_log", { server, service, tail: 100 }, undefined, open);

  return (
    <div className="group">
      <h2 className="row">
        Деплой
        <button className="link small" onClick={() => setOpen(!open)}>
          {open ? "Скрыть журнал" : "Журнал"}
        </button>
      </h2>
      <ul className="list">
        <li>
          <span className={`dot ${d.running ? "pending" : d.result === "success" ? "done" : d.result ? "critical" : ""}`} />
          <div className="grow">
            <div>
              {d.commit && <span className="mono">{d.commit} </span>}
              {d.subject}
            </div>
            {(d.failed || !d.timer) && (
              <div className="error small">
                {[d.failed && `не поднялся: ${d.failed}`, !d.timer && "автодеплой выключен"].filter(Boolean).join(" · ")}
              </div>
            )}
          </div>
          {d.run_at !== null && (
            <span className="muted small time" title="Последняя проверка">
              {ago(d.run_at)}
            </span>
          )}
        </li>
      </ul>
      {open && <pre className="log">{log.data?.map((l) => l.text).join("\n")}</pre>}
    </div>
  );
}

function History({ server, service }: { server: string; service: string }) {
  const history = useRead<Past[]>("orcestr.history", { server, service, limit: 20 }, 60_000);
  if (!history.data?.length) return null;
  return (
    <div className="group">
      <h2>История</h2>
      <ul className="list">
        {history.data.map((h, i) => (
          <li key={i}>
            <span className={`dot ${DOT[h.severity] ?? ""}`} />
            <div className="grow">
              <div>{h.title}</div>
              {h.detail && <div className="muted small">{h.detail}</div>}
            </div>
            <span className="muted small time" title={h.resolved_at && h.resolved_at !== h.started_at ? `Закрыто ${ago(h.resolved_at)}` : undefined}>
              {ago(h.started_at)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function level(l: string | null): string | undefined {
  if (!l) return undefined;
  const u = l.toUpperCase();
  if (u.startsWith("ERR") || u === "CRITICAL" || u === "FATAL") return "error";
  if (u.startsWith("WARN")) return "warn";
  return undefined;
}
