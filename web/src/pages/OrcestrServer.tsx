import { useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { DOT, type DockerDisk, type Line, type Process, type Server, type Unit } from "../api/orcestr";
import { useRead, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { Title } from "../components/Title";
import { bytes, duration } from "../lib/format";
import { ServerHead } from "./Orcestr";

export function OrcestrServer() {
  const { server = "" } = useParams();
  const servers = useRead<Server[]>("orcestr.servers", undefined, 15_000);
  const prune = useWrite("orcestr.prune");
  const reboot = useWrite("orcestr.reboot");
  const s = servers.data?.find((x) => x.id === server);
  const error = servers.error ?? prune.error ?? reboot.error;

  return (
    <section>
      <Title module="orcestr">
        <Link to="/orcestr" className="muted">
          Серверы
        </Link>
        <span className="muted">/</span>
        {s?.name ?? server}
        {s && <span className={`dot ${DOT[s.status] ?? ""}`} title={s.status} />}
      </Title>
      {error && <p className="error">{String(error.message)}</p>}

      {s && (
        <>
          <ServerHead server={s} />
          <div className="actions">
            <ConfirmButton disabled={reboot.isPending} onConfirm={() => reboot.mutate({ server })}>
              {reboot.isPending ? "…" : "Перезагрузить"}
            </ConfirmButton>
            <Link className="button" to={`/orcestr/${server}/new`}>
              Новый бот
            </Link>
          </div>
          <Processes server={server} />
          <Units server={server} />
          <Docker server={server} pruning={prune.isPending} onPrune={() => prune.mutate({ server })} />
        </>
      )}
    </section>
  );
}

function Processes({ server }: { server: string }) {
  const [sort, setSort] = useState<"cpu" | "mem">("cpu");
  const top = useRead<Process[]>("orcestr.processes", { server, sort, limit: 12 }, 10_000);

  return (
    <div className="group">
      <h2 className="row">
        Процессы
        {(["cpu", "mem"] as const).map((k) => (
          <button key={k} className={`link small ${k === sort ? "on" : ""}`} onClick={() => setSort(k)}>
            {k === "cpu" ? "CPU" : "Память"}
          </button>
        ))}
      </h2>
      {top.error && <p className="error small">{top.error.message}</p>}
      <ul className="list">
        {top.data?.map((p) => (
          <li key={p.pid}>
            <div className="grow">
              <div className="mono">{p.command}</div>
              <div className="muted small">
                {[p.pid, p.user, duration(p.elapsed)].join(" · ")}
              </div>
            </div>
            <span className="muted small" title="CPU">
              {p.cpu.toFixed(1)}%
            </span>
            <span className="muted small time" title="Память">
              {bytes(p.rss)}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Units({ server }: { server: string }) {
  const [find, setFind] = useState("");
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const units = useRead<Unit[]>("orcestr.units", { server, find: query || null }, 30_000);

  // Каждый поиск — поход на сервер по SSH: ждём, пока перестанут печатать
  useEffect(() => {
    const t = setTimeout(() => setQuery(find.trim()), 300);
    return () => clearTimeout(t);
  }, [find]);

  return (
    <div className="group">
      <h2>Юниты</h2>
      <div className="add">
        <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Найти юнит" aria-label="Найти юнит" />
      </div>
      {units.error && <p className="error small">{units.error.message}</p>}
      <ul className="list">
        {units.data?.map((u) => (
          <UnitRow key={u.unit} server={server} unit={u} open={open === u.unit} onToggle={() => setOpen(open === u.unit ? null : u.unit)} />
        ))}
      </ul>
    </div>
  );
}

function UnitRow({ server, unit: u, open, onToggle }: { server: string; unit: Unit; open: boolean; onToggle: () => void }) {
  const act = useWrite("orcestr.unit");
  const log = useRead<Line[]>("orcestr.unit_log", { server, unit: u.unit, tail: 100 }, 10_000, open);
  const running = u.active === "active";
  const dot = u.active === "failed" ? "critical" : running ? "done" : "";
  const run = (action: "start" | "stop" | "restart") => act.mutate({ server, unit: u.unit, action });

  return (
    <>
      <li>
        <button className="link left grow" onClick={onToggle}>
          <span className={`dot ${dot}`} title={`${u.active} · ${u.sub}`} />
          <span className="mono">{u.unit}</span>
          <span className="muted small"> · {act.error?.message ?? u.description}</span>
        </button>
        <span className="muted small time">{u.sub}</span>
        {running ? (
          <>
            <ConfirmButton disabled={act.isPending} onConfirm={() => run("restart")}>
              Рестарт
            </ConfirmButton>
            <ConfirmButton disabled={act.isPending} onConfirm={() => run("stop")}>
              Стоп
            </ConfirmButton>
          </>
        ) : (
          <ConfirmButton disabled={act.isPending} onConfirm={() => run("start")}>
            Старт
          </ConfirmButton>
        )}
      </li>
      {open && (
        <li>
          <pre className="log grow">{log.error?.message ?? log.data?.map((l) => l.text).join("\n")}</pre>
        </li>
      )}
    </>
  );
}

function Docker({ server, pruning, onPrune }: { server: string; pruning: boolean; onPrune: () => void }) {
  const df = useRead<DockerDisk[]>("orcestr.docker_disk", { server }, 60_000);

  return (
    <div className="group">
      <h2 className="row">
        Docker
        <ConfirmButton disabled={pruning} onConfirm={onPrune}>
          {pruning ? "…" : "Очистить"}
        </ConfirmButton>
      </h2>
      {df.error && <p className="error small">{df.error.message}</p>}
      <ul className="list">
        {df.data?.map((d) => (
          <li key={d.type}>
            <div className="grow">
              <div>{d.type}</div>
              <div className="muted small">
                {d.active} из {d.count} в работе · можно освободить {d.reclaimable}
              </div>
            </div>
            <span className="muted small time">{d.size}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
