import { useState } from "react";
import type { Item, ItemDetail, StudyToday, Visit } from "../api/study";
import { useRead, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { Title } from "../components/Title";
import { ago } from "../lib/format";

const WEEKDAYS = ["вс", "пн", "вт", "ср", "чт", "пт", "сб"];

/** «2026-11-04» → «сегодня» / «завтра» / «чт 06.11». */
function day(iso: string): string {
  const d = new Date(`${iso}T00:00`);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const diff = Math.round((d.getTime() - today.getTime()) / 86_400_000);
  if (diff === 0) return "сегодня";
  if (diff === 1) return "завтра";
  return `${WEEKDAYS[d.getDay()]} ${String(d.getDate()).padStart(2, "0")}.${String(d.getMonth() + 1).padStart(2, "0")}`;
}

// Жёлтая — пора к преподавателю, синяя — в работе, зелёная — сдано; новые и «написал» — без цвета
const DOT: Record<string, string> = { ready: "warning", working: "info", submitted: "done", closed: "done" };

export function Study() {
  const today = useRead<StudyToday>("study.today", undefined, 120_000);
  const items = useRead<Item[]>("study.items", { closed: false }, 120_000);
  const sync = useWrite("study.sync");
  const offline = today.error?.message.includes("не в сети");

  return (
    <section>
      <Title module="study">Учёба</Title>
      {offline ? (
        <p className="muted">ПК не в сети — учёба живёт на нём.</p>
      ) : (
        (today.error ?? items.error) && <p className="error">{(today.error ?? items.error)!.message}</p>
      )}

      {today.data && (
        <div className="actions">
          <button disabled={sync.isPending} onClick={() => sync.mutate({})} title="Если сессия LMS истекла, на ПК откроется окно входа">
            {sync.isPending ? "Синхронизация…" : "Синхронизировать"}
          </button>
          <span className="muted small">
            LMS {today.data.synced ? ago(new Date(today.data.synced).getTime() / 1000) : "ещё не синхронизирован"}
          </span>
          {sync.error && <span className="error small">{sync.error.message}</span>}
        </div>
      )}

      {today.data && today.data.visits.length > 0 && (
        <div className="group">
          <h2>К кому идти</h2>
          <ul className="list">
            {today.data.visits.map((v) => (
              <VisitRow key={v.teacher} visit={v} />
            ))}
          </ul>
        </div>
      )}

      {items.data && (
        <div className="group">
          <h2>Задания</h2>
          <ul className="list">
            {items.data.map((i) => (
              <ItemRow key={i.id} item={i} />
            ))}
          </ul>
          <NewTask />
        </div>
      )}
    </section>
  );
}

function VisitRow({ visit: v }: { visit: Visit }) {
  const next = v.days[0];
  return (
    <li>
      <span className={`dot ${v.urgent ? "warning" : ""}`} />
      <div className="grow">
        <div>{v.teacher}</div>
        <div className="muted small">
          {v.items.map((i) => `${i.discipline} — ${i.why}`).join(" · ")}
          {v.error && <span className="warn"> · {v.error}</span>}
        </div>
      </div>
      {next && (
        <span className="muted small time" title={v.days.map((d) => `${day(d.date)}: ${d.hint}`).join("\n")}>
          {day(next.date)} · {next.start} · {next.room}
        </span>
      )}
      {v.email && (
        <a className="button" href={`mailto:${v.email}`}>
          Письмо
        </a>
      )}
    </li>
  );
}

function ItemRow({ item: i }: { item: Item }) {
  const [open, setOpen] = useState(false);
  const act = useWrite("study.act");
  const detail = useRead<ItemDetail>("study.item", { id: i.id }, undefined, open);
  const meta = [i.teacher, i.status_name, i.my_deadline && `срок ${day(i.my_deadline)}`, i.kind === "task" && "текущее"];

  return (
    <>
      <li>
        <button className="link left grow" onClick={() => setOpen(!open)}>
          <span className={`dot ${DOT[i.status] ?? ""}`} />
          <span>{i.discipline}</span>
          <span className="muted small"> · {act.error?.message ?? meta.filter(Boolean).join(" · ")}</span>
        </button>
        {i.actions.map((a) =>
          a.code === "accepted" ? (
            <ConfirmButton key={a.code} disabled={act.isPending} onConfirm={() => act.mutate({ id: i.id, action: a.code })}>
              {a.label}
            </ConfirmButton>
          ) : (
            <button key={a.code} disabled={act.isPending} onClick={() => act.mutate({ id: i.id, action: a.code })}>
              {a.label}
            </button>
          ),
        )}
      </li>
      {open && (
        <li className="detail">
          <div className="grow">
            {detail.error && <p className="error small">{detail.error.message}</p>}
            {detail.data?.task_text && <p>{detail.data.task_text}</p>}
            {detail.data?.task_link && (
              <a className="small" href={detail.data.task_link} target="_blank" rel="noreferrer">
                Задание ↗
              </a>
            )}
            {detail.data?.teachers.map((t) => (
              <div key={t.name} className="muted small">
                {t.name}
                {t.email && (
                  <>
                    {" · "}
                    <a href={`mailto:${t.email}`}>{t.email}</a>
                  </>
                )}
                {t.contacts && ` · ${t.contacts}`}
              </div>
            ))}
            <ul className="events">
              {detail.data?.events.map((e, n) => (
                <li key={n} className="small">
                  <span className="muted">{e.at.slice(0, 16).replace("T", " ")}</span> {e.text}
                </li>
              ))}
            </ul>
          </div>
        </li>
      )}
    </>
  );
}

function NewTask() {
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ discipline: "", teacher: "", task_text: "", my_deadline: "" });
  const add = useWrite("study.add");
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  if (!open)
    return (
      <button className="link small" onClick={() => setOpen(true)}>
        + Задание
      </button>
    );
  return (
    <form
      className="form study-new"
      onSubmit={(e) => {
        e.preventDefault();
        add.mutate(
          { ...f, my_deadline: f.my_deadline || null },
          {
            onSuccess: () => {
              setF({ discipline: "", teacher: "", task_text: "", my_deadline: "" });
              setOpen(false);
            },
          },
        );
      }}
    >
      <input autoFocus value={f.discipline} onChange={set("discipline")} placeholder="Предмет" aria-label="Предмет" required />
      <input value={f.teacher} onChange={set("teacher")} placeholder="Преподаватель, «Фамилия И.О.»" aria-label="Преподаватель" required />
      <input value={f.task_text} onChange={set("task_text")} placeholder="Что сделать" aria-label="Задание" />
      <input type="date" value={f.my_deadline} onChange={set("my_deadline")} aria-label="Срок" />
      <div className="actions">
        <button className="primary" disabled={add.isPending}>
          {add.isPending ? "…" : "Добавить"}
        </button>
        <button type="button" className="link" onClick={() => setOpen(false)}>
          Отмена
        </button>
        {add.error && <span className="error small">{add.error.message}</span>}
      </div>
    </form>
  );
}
