import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router";
import {
  day,
  KIND,
  moment,
  money,
  STATUS,
  toLocalInput,
  type Detail,
  type Event,
  type Project,
  type Status,
  type Step,
  type Summary,
} from "../api/newera";
import { useRead, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { BlockerRow } from "./Newera";

export function NeweraProject() {
  const { id = "" } = useParams();
  const detail = useRead<Detail>("newera.project", { project_id: id });
  const summary = useRead<Summary>("newera.summary");
  const [editing, setEditing] = useState(false);
  const d = detail.data;
  const today = summary.data?.today ?? new Date().toISOString().slice(0, 10);

  if (detail.error) return <p className="error">{detail.error.message}</p>;
  if (!d) return null;
  const p = d.project;
  const open = p.status !== "done" && p.status !== "dropped";
  const overdue = open && Boolean(p.startedAt) && p.dueDate < today;

  return (
    <section>
      <Link to="/newera" className="muted small">
        ← Проекты
      </Link>
      <h1 className="title">
        {p.title}
        <span className="muted small">{STATUS[p.status]}</span>
      </h1>

      {overdue && (
        <p className="warn small">
          Срок вышел {day(p.dueDate)}: доделать с тем, что есть, {p.extensions === 0 ? "продлить один раз" : "продление уже использовано"} или отпустить.
        </p>
      )}
      {p.status === "ready_to_resume" && <p className="muted small">Всё, чего ждал проект, пришло: свободный слот — сначала ему.</p>}

      {editing ? (
        <EditPlan project={p} summary={summary.data} onClose={() => setEditing(false)} />
      ) : (
        <div className="group">
          <p className="prose">{p.definitionOfDone}</p>
          <dl className="facts">
            <div>
              <dt>Срок</dt>
              <dd>
                {day(p.dueDate)}
                {p.extensions > 0 && <span className="muted"> · продлён</span>}
              </dd>
            </div>
            <div>
              <dt>Часов в неделю</dt>
              <dd>{p.hoursPerWeek}</dd>
            </div>
            <div>
              <dt>Бюджет</dt>
              <dd>
                {money(p.moneySpent)} из {money(p.moneyBudget)}
                {p.moneySpent > p.moneyBudget && <span className="error"> · перерасход</span>}
              </dd>
            </div>
            {p.startedAt && (
              <div>
                <dt>Начат</dt>
                <dd>{moment(p.startedAt)}</dd>
              </div>
            )}
            {p.finishedAt && (
              <div>
                <dt>Завершён</dt>
                <dd>{moment(p.finishedAt)}</dd>
              </div>
            )}
          </dl>
          {open && (
            <button className="link small" onClick={() => setEditing(true)}>
              Изменить план
            </button>
          )}
        </div>
      )}

      {open && <NextAction project={p} />}
      <Transitions project={p} summary={summary.data} today={today} />
      <Steps project={p} steps={d.steps} open={open} />

      {(open || d.blockers.length > 0) && (
        <div className="group">
          <h2>Ожидания</h2>
          <ul className="list">
            {d.blockers.map((b) => (
              <BlockerRow key={b.id} blocker={b} />
            ))}
          </ul>
          {open && <NewBlocker id={p.id} today={today} blocked={p.status === "blocked"} />}
        </div>
      )}

      <Expenses id={p.id} detail={d} today={today} />

      <div className="group">
        <h2>Журнал</h2>
        <ul className="events">
          {d.events.map((e) => (
            <li key={e.id} className="small">
              <span className="muted">{moment(e.at)}</span> {eventText(e)}
              {e.reason && <span className="muted"> · «{e.reason}»</span>}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function EditPlan({ project: p, summary, onClose }: { project: Project; summary?: Summary; onClose: () => void }) {
  const edit = useWrite("newera.project_edit");

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const text = (name: string) => String(f.get(name) ?? "").trim();
    const due = text("due_date");
    edit.mutate(
      {
        project_id: p.id,
        title: text("title"),
        definition_of_done: text("definition_of_done"),
        hours_per_week: Number(text("hours_per_week")),
        money_budget: Number(text("money_budget") || 0),
        // Срок — только если изменился: прежний может быть уже в прошлом
        ...(due && due !== p.dueDate ? { due_date: due } : {}),
      },
      { onSuccess: onClose },
    );
  }

  return (
    <form className="form gate group" onSubmit={submit}>
      <label>
        <span>Название</span>
        <input name="title" defaultValue={p.title} required maxLength={200} />
      </label>
      <label>
        <span>Что будет готово в конце</span>
        <textarea name="definition_of_done" defaultValue={p.definitionOfDone} required maxLength={2000} rows={3} />
      </label>
      <div className="fields">
        <label>
          <span>Срок{p.startedAt && " — позже только продлением"}</span>
          <input name="due_date" type="date" defaultValue={p.dueDate} max={p.startedAt ? p.dueDate : summary?.latestDueDate} required />
        </label>
        <label>
          <span>Часов в неделю</span>
          <input name="hours_per_week" type="number" min={1} max={168} defaultValue={p.hoursPerWeek} required className="narrow" />
        </label>
        <label>
          <span>Бюджет, ₽</span>
          <input name="money_budget" type="number" min={0} defaultValue={p.moneyBudget} required />
        </label>
      </div>
      <div className="actions">
        <button className="primary" disabled={edit.isPending}>
          Сохранить
        </button>
        <button type="button" className="link" onClick={onClose}>
          Отмена
        </button>
        {edit.error && <span className="error small">{edit.error.message}</span>}
      </div>
    </form>
  );
}

function NextAction({ project: p }: { project: Project }) {
  const plan = useWrite("newera.next_action");
  const done = useWrite("newera.next_done");
  const [text, setText] = useState(p.nextAction);
  const [at, setAt] = useState(p.nextActionAt ? toLocalInput(p.nextActionAt) : "");
  const changed = text.trim() !== p.nextAction || at !== (p.nextActionAt ? toLocalInput(p.nextActionAt) : "");
  const error = plan.error ?? done.error;

  return (
    <div className="group">
      <h2>Следующий шаг</h2>
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          plan.mutate({ project_id: p.id, text: text.trim(), ...(at && text.trim() ? { at: new Date(at).toISOString() } : {}) });
        }}
      >
        <input className="grow" value={text} onChange={(e) => setText(e.target.value)} maxLength={500} placeholder="Что именно сделать" aria-label="Следующий шаг" />
        <input type="datetime-local" value={at} onChange={(e) => setAt(e.target.value)} aria-label="Когда" />
        <button className={changed ? "primary" : undefined} disabled={plan.isPending || !changed}>
          Запланировать
        </button>
        <button
          type="button"
          disabled={done.isPending || !p.nextAction}
          onClick={() =>
            done.mutate(
              { project_id: p.id },
              {
                onSuccess: () => {
                  setText("");
                  setAt("");
                },
              },
            )
          }
        >
          Сделано
        </button>
      </form>
      {error && <p className="error small">{error.message}</p>}
    </div>
  );
}

type Action = { to: string; label: string; primary?: boolean; reason?: boolean };

const ACTIONS: Record<Status, Action[]> = {
  queued: [
    { to: "active", label: "Начать", primary: true },
    { to: "dropped", label: "Бросить", reason: true },
  ],
  active: [
    { to: "done", label: "Готово", primary: true },
    { to: "paused", label: "На паузу", reason: true },
    { to: "dropped", label: "Бросить", reason: true },
  ],
  paused: [
    { to: "active", label: "Продолжить", primary: true },
    { to: "done", label: "Готово с тем, что есть" },
    { to: "dropped", label: "Бросить", reason: true },
  ],
  blocked: [{ to: "dropped", label: "Бросить", reason: true }],
  ready_to_resume: [
    { to: "active", label: "Вернуться к проекту", primary: true },
    { to: "done", label: "Готово с тем, что есть" },
    { to: "paused", label: "На паузу", reason: true },
    { to: "dropped", label: "Бросить", reason: true },
  ],
  dropped: [{ to: "queued", label: "Воскресить в очередь", primary: true }],
  done: [],
};

/** Смена статуса и продление. Причина — для паузы и «бросить»; новый срок — чтобы начать просроченный. */
function Transitions({ project: p, summary, today }: { project: Project; summary?: Summary; today: string }) {
  const transition = useWrite("newera.transition");
  const extend = useWrite("newera.extend");
  const [pending, setPending] = useState<Action | "extend" | null>(null);
  const list = ACTIONS[p.status];
  const canExtend = Boolean(p.startedAt) && p.extensions === 0 && p.status !== "done" && p.status !== "dropped";
  if (list.length === 0 && !canExtend) return null;

  const late = p.dueDate < today;
  const slotFree = !summary || (summary.active < summary.maxActive && (p.status === "ready_to_resume" || summary.readyToResume === 0));
  const error = transition.error ?? extend.error;
  const run = (a: Action, extra: Record<string, unknown> = {}) =>
    transition.mutate({ project_id: p.id, to: a.to, ...extra }, { onSuccess: () => setPending(null) });

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    const reason = String(f.get("reason") ?? "").trim();
    const due = String(f.get("due_date") ?? "");
    if (pending === "extend") extend.mutate({ project_id: p.id, due_date: due, reason }, { onSuccess: () => setPending(null) });
    else if (pending) run(pending, { ...(reason ? { reason } : {}), ...(due ? { due_date: due } : {}) });
  }

  return (
    <div className="group">
      <div className="actions">
        {list.map((a) => {
          const noSlot = a.to === "active" && !slotFree;
          return (
            <button
              key={a.to}
              className={a.primary ? "primary" : undefined}
              disabled={transition.isPending || noSlot}
              title={noSlot ? "Свободного слота нет" : undefined}
              onClick={() => (a.reason || (a.to === "active" && late) ? setPending(a) : run(a))}
            >
              {a.label}
            </button>
          );
        })}
        {canExtend && <button onClick={() => setPending("extend")}>Продлить срок</button>}
      </div>
      {pending && (
        <form className="form gate" onSubmit={submit}>
          {(pending === "extend" || pending.reason) && (
            <label>
              <span>{pending === "extend" ? "Что урезано или изменилось" : pending.to === "paused" ? "Почему пауза" : "Почему бросаете"}</span>
              <textarea name="reason" required maxLength={1000} rows={2} autoFocus />
            </label>
          )}
          {(pending === "extend" || (pending.to === "active" && late)) && (
            <label>
              <span>{pending === "extend" ? "Новый срок — не больше недели" : "Срок прошёл — новый срок"}</span>
              <input name="due_date" type="date" required min={today} max={pending === "extend" ? undefined : summary?.latestDueDate} />
            </label>
          )}
          <div className="actions">
            <button className="primary" disabled={transition.isPending || extend.isPending}>
              {pending === "extend" ? "Продлить" : pending.label}
            </button>
            <button type="button" className="link" onClick={() => setPending(null)}>
              Отмена
            </button>
          </div>
        </form>
      )}
      {error && <p className="error small">{error.message}</p>}
    </div>
  );
}

function Steps({ project: p, steps, open }: { project: Project; steps: Step[]; open: boolean }) {
  const add = useWrite("newera.step_add");
  const edit = useWrite("newera.step_edit");
  const remove = useWrite("newera.step_delete");
  const [title, setTitle] = useState("");
  const error = add.error ?? edit.error ?? remove.error;
  if (!open && steps.length === 0) return null;

  return (
    <div className="group">
      <h2>Шаги</h2>
      <ul className="list">
        {steps.map((s) => (
          <li key={s.id}>
            <input
              type="checkbox"
              checked={s.done}
              disabled={!open || edit.isPending}
              onChange={(e) => edit.mutate({ step_id: s.id, done: e.target.checked })}
              aria-label={s.title}
            />
            <span className={`grow ${s.done ? "muted" : ""}`}>
              {s.title}
              {s.optional && <span className="muted small"> · можно урезать</span>}
            </span>
            {open && (
              <>
                <button className="link small on-hover" disabled={edit.isPending} onClick={() => edit.mutate({ step_id: s.id, optional: !s.optional })}>
                  {s.optional ? "Обязательный" : "Можно урезать"}
                </button>
                <ConfirmButton disabled={remove.isPending} onConfirm={() => remove.mutate({ step_id: s.id })}>
                  Убрать
                </ConfirmButton>
              </>
            )}
          </li>
        ))}
      </ul>
      {open && (
        <form
          className="add"
          onSubmit={(e) => {
            e.preventDefault();
            if (!title.trim()) return;
            add.mutate({ project_id: p.id, title: title.trim() }, { onSuccess: () => setTitle("") });
          }}
        >
          <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Новый шаг" aria-label="Новый шаг" maxLength={200} />
        </form>
      )}
      {error && <p className="error small">{error.message}</p>}
    </div>
  );
}

function NewBlocker({ id, today, blocked }: { id: string; today: string; blocked: boolean }) {
  const add = useWrite("newera.blocker_add");
  const [open, setOpen] = useState(false);

  if (!open)
    return (
      <button className="link small" onClick={() => setOpen(true)}>
        + Не хватает деталей, помещения, встречи…
      </button>
    );
  return (
    <form
      className="form gate"
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        add.mutate(
          {
            project_id: id,
            kind: String(f.get("kind")),
            description: String(f.get("description")).trim(),
            expected_date: String(f.get("expected_date")),
            cost: Number(f.get("cost") || 0),
          },
          { onSuccess: () => setOpen(false) },
        );
      }}
    >
      <div className="fields">
        <label>
          <span>Чего ждём</span>
          <select name="kind" defaultValue="delivery">
            {Object.entries(KIND).map(([k, v]) => (
              <option key={k} value={k}>
                {v}
              </option>
            ))}
          </select>
        </label>
        <label className="grow">
          <span>Что именно</span>
          <input name="description" required maxLength={500} autoFocus />
        </label>
        <label>
          <span>Когда ждать</span>
          <input name="expected_date" type="date" required min={today} />
        </label>
        <label>
          <span>Оплачено, ₽</span>
          <input name="cost" type="number" min={0} className="narrow" />
        </label>
      </div>
      <p className="muted small">{blocked ? "Проект уже ждёт — добавится ещё одно ожидание." : "Проект освободит слот и будет ждать; когда всё придёт — «пора вернуться»."}</p>
      <div className="actions">
        <button className="primary" disabled={add.isPending}>
          Ждать
        </button>
        <button type="button" className="link" onClick={() => setOpen(false)}>
          Отмена
        </button>
        {add.error && <span className="error small">{add.error.message}</span>}
      </div>
    </form>
  );
}

function Expenses({ id, detail, today }: { id: string; detail: Detail; today: string }) {
  const add = useWrite("newera.expense_add");
  const remove = useWrite("newera.expense_delete");
  const error = add.error ?? remove.error;

  return (
    <div className="group">
      <h2>Расходы</h2>
      <ul className="list">
        {detail.expenses.map((x) => (
          <li key={x.id}>
            <span className="grow">{x.note || <span className="muted">без описания</span>}</span>
            <span className="muted small">{day(x.spentOn)}</span>
            <span className="value">{money(x.amount)}</span>
            <ConfirmButton disabled={remove.isPending} onConfirm={() => remove.mutate({ expense_id: x.id })}>
              Убрать
            </ConfirmButton>
          </li>
        ))}
      </ul>
      <form
        className="fields"
        onSubmit={(e) => {
          e.preventDefault();
          const form = e.currentTarget;
          const f = new FormData(form);
          add.mutate(
            { project_id: id, amount: Number(f.get("amount")), note: String(f.get("note") ?? "").trim(), spent_on: String(f.get("spent_on") || today) },
            { onSuccess: () => form.reset() },
          );
        }}
      >
        <input name="amount" type="number" min={1} required placeholder="Сумма, ₽" aria-label="Сумма" className="amount" />
        <input name="note" maxLength={500} placeholder="На что" aria-label="На что" className="grow" />
        <input name="spent_on" type="date" max={today} defaultValue={today} aria-label="Когда" />
        <button disabled={add.isPending}>Записать</button>
      </form>
      {error && <p className="error small">{error.message}</p>}
    </div>
  );
}

function eventText(e: Event): string {
  switch (e.type) {
    case "created":
      return e.to === "active" ? "Прошёл ворота и начат" : "Прошёл ворота, встал в очередь";
    case "edited":
      return "План изменён";
    case "blocker_added":
      return e.from === "active" ? "Ждёт — слот освобождён" : e.from === "blocked" ? "Ждёт ещё кое-что" : "Ждёт";
    case "blocker_resolved":
      return "Пришло";
    case "blocker_cancelled":
      return "Ожидание отменено";
    case "step_done":
      return "Шаг сделан";
    case "next_action_done":
      return "Действие сделано";
    case "extended":
      return "Срок продлён";
    default:
      return `${e.from ? STATUS[e.from] : "?"} → ${e.to ? STATUS[e.to] : "?"}`;
  }
}
