import { useState } from "react";
import { Link } from "react-router";
import {
  day,
  KIND,
  moment,
  money,
  STATUS,
  type Blocker,
  type BlockerKind,
  type Idea,
  type ProjectRow as Row,
  type Review,
  type Settings,
  type Status,
  type Summary,
} from "../api/newera";
import { useRead, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { Title } from "../components/Title";
import { ago } from "../lib/format";

const TABS = ["Доска", "Идеи", "Обзор", "Настройки"] as const;
const ORDER: Status[] = ["active", "ready_to_resume", "blocked", "queued", "paused", "done", "dropped"];

export function Newera() {
  const [tab, setTab] = useState<(typeof TABS)[number]>("Доска");
  const summary = useRead<Summary>("newera.summary");
  const s = summary.data;

  return (
    <section>
      <Title module="newera">Проекты</Title>
      {s && (
        <p className="muted small">
          В работе {s.active} из {s.maxActive} · ждут {s.blocked} из {s.maxBlocked}
          {s.budget.moneyTracked && ` · свободно ${money(s.budget.moneyFree)}`}
          {s.budget.hoursTracked && ` · ${s.budget.hoursFree} ч в неделю`}
          {s.finishRate != null && ` · доведено ${Math.round(s.finishRate * 100)}%`}
        </p>
      )}
      <div className="tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : undefined} onClick={() => setTab(t)}>
            {t}
            {t === "Идеи" && s?.inbox ? <span className="muted"> {s.inbox}</span> : null}
            {t === "Обзор" && s?.reviewDue ? <span className="muted"> •</span> : null}
          </button>
        ))}
      </div>
      {tab === "Доска" && <Board />}
      {tab === "Идеи" && <Ideas summary={s} />}
      {tab === "Обзор" && <ReviewTab />}
      {tab === "Настройки" && <SettingsTab />}
    </section>
  );
}

function Board() {
  const [all, setAll] = useState(false);
  const projects = useRead<Row[]>("newera.projects", { all });
  const blockers = useRead<Blocker[]>("newera.blockers");
  const groups = ORDER.map((status) => ({ status, items: projects.data?.filter((p) => p.status === status) ?? [] })).filter(
    (g) => g.items.length > 0,
  );

  return (
    <>
      {projects.error && <p className="error">{projects.error.message}</p>}
      {projects.data?.length === 0 && <p className="muted small">Проектов нет: идея становится проектом во вкладке «Идеи».</p>}
      {groups.map((g) => (
        <div key={g.status} className="group">
          <h2>{STATUS[g.status]}</h2>
          <ul className="list">
            {g.items.map((p) => (
              <ProjectRow key={p.id} project={p} />
            ))}
          </ul>
        </div>
      ))}
      {blockers.data && blockers.data.length > 0 && (
        <div className="group">
          <h2>Ожидания</h2>
          <ul className="list">
            {blockers.data.map((b) => (
              <BlockerRow key={b.id} blocker={b} project />
            ))}
          </ul>
        </div>
      )}
      <button className="link small" onClick={() => setAll(!all)}>
        {all ? "Только открытые" : "Пауза, готовые и брошенные"}
      </button>
    </>
  );
}

function ProjectRow({ project: p }: { project: Row }) {
  const done = useWrite("newera.next_done");
  const open = p.status !== "done" && p.status !== "dropped";

  return (
    <li>
      <div className="grow">
        <div>
          <Link to={`/newera/${p.id}`}>{p.title}</Link>
        </div>
        <div className={`small ${p.next_action || !open ? "muted" : "warn"}`}>
          {done.error?.message ?? (p.next_action || (open ? "Нет следующего шага" : ""))}
          {p.next_action_at && ` · ${moment(p.next_action_at)}`}
        </div>
      </div>
      <span className="muted small" title="Шаги">
        {p.steps}
      </span>
      <span className="muted small time" title="Срок">
        {day(p.due_date)}
      </span>
      {/* Кнопка есть всегда, чтобы столбцы шагов и дат стояли ровно */}
      <button
        className={p.next_action ? undefined : "hidden"}
        disabled={done.isPending || !p.next_action}
        onClick={() => done.mutate({ project_id: p.id })}
      >
        Сделано
      </button>
    </li>
  );
}

/** Ожидание: пришло, не нужно, перенести. project — показывать, чьё оно (на доске). */
export function BlockerRow({ blocker: b, project }: { blocker: Blocker; project?: boolean }) {
  const resolve = useWrite("newera.blocker_resolve");
  const edit = useWrite("newera.blocker_edit");
  const waiting = b.status === "waiting";
  const error = resolve.error ?? edit.error;

  return (
    <li>
      <span className={`dot ${b.overdue ? "critical" : waiting ? "warning" : b.status === "resolved" ? "done" : ""}`} />
      <div className="grow">
        <div>{b.description}</div>
        <div className="muted small">
          {error?.message ??
            [
              KIND[b.kind],
              project && b.projectTitle,
              b.cost > 0 && money(b.cost),
              b.status === "resolved" && "пришло",
              b.status === "cancelled" && "не понадобилось",
              b.overdue && "ждём дольше обещанного",
            ]
              .filter(Boolean)
              .join(" · ")}
        </div>
      </div>
      {waiting ? (
        <>
          <input
            type="date"
            aria-label="Когда ждать"
            value={b.expectedDate}
            disabled={edit.isPending}
            onChange={(e) => e.target.value && edit.mutate({ blocker_id: b.id, expected_date: e.target.value })}
          />
          <button disabled={resolve.isPending} onClick={() => resolve.mutate({ blocker_id: b.id, outcome: "resolved" })}>
            Пришло
          </button>
          <ConfirmButton disabled={resolve.isPending} onConfirm={() => resolve.mutate({ blocker_id: b.id, outcome: "cancelled" })}>
            Не нужно
          </ConfirmButton>
        </>
      ) : (
        <span className="muted small time">{day(b.expectedDate)}</span>
      )}
    </li>
  );
}

// --- идеи ---

function Ideas({ summary }: { summary?: Summary }) {
  const [all, setAll] = useState(false);
  const ideas = useRead<Idea[]>("newera.ideas", { all });
  const [promoting, setPromoting] = useState<string | null>(null);

  return (
    <>
      <NewIdea />
      {ideas.error && <p className="error">{ideas.error.message}</p>}
      <ul className="list">
        {ideas.data?.map((i) =>
          promoting === i.id && summary ? (
            <li key={i.id} className="detail">
              <Promote idea={i} summary={summary} onClose={() => setPromoting(null)} />
            </li>
          ) : (
            <IdeaRow key={i.id} idea={i} onPromote={() => setPromoting(i.id)} />
          ),
        )}
      </ul>
      <button className="link small" onClick={() => setAll(!all)}>
        {all ? "Только живые" : "Выброшенные и ставшие проектами"}
      </button>
    </>
  );
}

const IDEA: Record<Idea["status"], string> = { inbox: "", parked: "отложена", promoted: "стала проектом", discarded: "выброшена" };

function IdeaRow({ idea: i, onPromote }: { idea: Idea; onPromote: () => void }) {
  const edit = useWrite("newera.idea_edit");
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(i.title);
  const [note, setNote] = useState(i.note);
  const live = i.status === "inbox" || i.status === "parked";
  const move = (status: string) => edit.mutate({ idea_id: i.id, status });

  if (editing)
    return (
      <li className="detail">
        <form
          className="form grow"
          onSubmit={(e) => {
            e.preventDefault();
            edit.mutate({ idea_id: i.id, title: title.trim(), note: note.trim() }, { onSuccess: () => setEditing(false) });
          }}
        >
          <input autoFocus value={title} onChange={(e) => setTitle(e.target.value)} aria-label="Идея" required maxLength={200} />
          <textarea value={note} onChange={(e) => setNote(e.target.value)} aria-label="Заметка" rows={3} maxLength={5000} />
          <div className="actions">
            <button className="primary" disabled={edit.isPending}>
              Сохранить
            </button>
            <button type="button" className="link" onClick={() => setEditing(false)}>
              Отмена
            </button>
            {edit.error && <span className="error small">{edit.error.message}</span>}
          </div>
        </form>
      </li>
    );

  return (
    <li>
      <span className={`dot ${i.ready ? "done" : ""}`} title={i.ready ? "Отлежалась" : undefined} />
      <div className="grow">
        <div>
          {live ? (
            <button className="link left" onClick={() => setEditing(true)}>
              {i.title}
            </button>
          ) : (
            i.title
          )}
        </div>
        <div className="muted small">
          {edit.error?.message ??
            [
              IDEA[i.status],
              live && !i.ready && i.cooldown_until && `остывает до ${moment(i.cooldown_until)}`,
              i.note,
            ]
              .filter(Boolean)
              .join(" · ")}
        </div>
      </div>
      <span className="muted small time">{ago(Date.parse(i.created_at) / 1000)}</span>
      {live && (
        <button className="primary" disabled={!i.ready} title={i.ready ? undefined : "Идея ещё остывает"} onClick={onPromote}>
          В проект
        </button>
      )}
      {i.status === "inbox" && (
        <button disabled={edit.isPending} onClick={() => move("parked")}>
          Отложить
        </button>
      )}
      {(i.status === "parked" || i.status === "discarded") && (
        <button disabled={edit.isPending} onClick={() => move("inbox")}>
          Вернуть
        </button>
      )}
      {live && (
        <ConfirmButton disabled={edit.isPending} onConfirm={() => move("discarded")}>
          Выбросить
        </ConfirmButton>
      )}
    </li>
  );
}

function NewIdea() {
  const create = useWrite("newera.idea");
  const [title, setTitle] = useState("");

  return (
    <form
      className="add"
      onSubmit={(e) => {
        e.preventDefault();
        if (!title.trim()) return;
        create.mutate({ title: title.trim() }, { onSuccess: () => setTitle("") });
      }}
    >
      <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Новая идея" aria-label="Новая идея" />
      {create.error && <p className="error small">{create.error.message}</p>}
    </form>
  );
}

type Need = { kind: BlockerKind; description: string; expected_date: string; cost: string };

/** Ворота: идея становится проектом, только когда сказано, что будет готово, к какому сроку и какой ценой. */
function Promote({ idea, summary, onClose }: { idea: Idea; summary: Summary; onClose: () => void }) {
  const promote = useWrite("newera.promote");
  const [steps, setSteps] = useState("");
  const [needs, setNeeds] = useState<Need[]>([]);
  const setNeed = (n: number, patch: Partial<Need>) => setNeeds(needs.map((x, i) => (i === n ? { ...x, ...patch } : x)));

  return (
    <form
      className="form grow gate"
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const text = (name: string) => String(f.get(name) ?? "").trim();
        promote.mutate(
          {
            idea_id: idea.id,
            title: text("title"),
            definition_of_done: text("definition_of_done"),
            next_action: text("next_action"),
            due_date: text("due_date"),
            hours_per_week: Number(text("hours_per_week")),
            money_budget: Number(text("money_budget") || 0),
            steps: steps
              .split("\n")
              .map((line) => line.trim())
              .filter(Boolean)
              .map((line) => ({ title: line.replace(/\?$/, "").trim(), optional: line.endsWith("?") })),
            needs: needs.filter((n) => n.description.trim()).map((n) => ({ ...n, cost: Number(n.cost || 0) })),
          },
          { onSuccess: onClose },
        );
      }}
    >
      <label>
        <span>Название</span>
        <input name="title" defaultValue={idea.title} required maxLength={200} />
      </label>
      <label>
        <span>Что будет существовать, когда проект готов</span>
        <textarea name="definition_of_done" required maxLength={2000} rows={3} autoFocus />
      </label>
      <div className="fields">
        <label>
          <span>Срок</span>
          <input name="due_date" type="date" required min={summary.today} max={summary.latestDueDate} />
        </label>
        <label>
          <span>Часов в неделю</span>
          <input name="hours_per_week" type="number" min={1} max={168} required className="narrow" />
        </label>
        <label>
          <span>Бюджет, ₽</span>
          <input name="money_budget" type="number" min={0} defaultValue={0} />
        </label>
      </div>
      <label>
        <span>Шаги — по одному на строку; «?» в конце — можно урезать</span>
        <textarea value={steps} onChange={(e) => setSteps(e.target.value)} rows={4} />
      </label>
      <label>
        <span>Следующий шаг</span>
        <input name="next_action" maxLength={500} />
      </label>
      {needs.map((n, i) => (
        <div key={i} className="fields">
          <label>
            <span>Чего не хватает</span>
            <select value={n.kind} onChange={(e) => setNeed(i, { kind: e.target.value as BlockerKind })}>
              {Object.entries(KIND).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label className="grow">
            <span>Что именно</span>
            <input value={n.description} onChange={(e) => setNeed(i, { description: e.target.value })} required maxLength={500} />
          </label>
          <label>
            <span>Когда ждать</span>
            <input type="date" value={n.expected_date} min={summary.today} onChange={(e) => setNeed(i, { expected_date: e.target.value })} required />
          </label>
          <label>
            <span>Оплачено, ₽</span>
            <input type="number" min={0} value={n.cost} onChange={(e) => setNeed(i, { cost: e.target.value })} className="narrow" />
          </label>
        </div>
      ))}
      <button type="button" className="link small" onClick={() => setNeeds([...needs, { kind: "delivery", description: "", expected_date: "", cost: "" }])}>
        + Не хватает деталей, помещения, встречи…
      </button>
      <p className="muted small">
        {summary.active < summary.maxActive && summary.readyToResume === 0 && needs.length === 0
          ? "Свободный слот есть — проект начнётся сразу."
          : needs.length > 0
            ? "Проект будет ждать и слот не займёт."
            : "Слотов нет — проект встанет в очередь."}
      </p>
      <div className="actions">
        <button className="primary" disabled={promote.isPending}>
          В проект
        </button>
        <button type="button" className="link" onClick={onClose}>
          Отмена
        </button>
        {promote.error && <span className="error small">{promote.error.message}</span>}
      </div>
    </form>
  );
}

// --- обзор ---

const WIN: Record<string, string> = { step: "Шаг", action: "Действие", finished: "Готов", let_go: "Отпущен" };

function ReviewTab() {
  const review = useRead<Review>("newera.review");
  const done = useWrite("newera.review_done");
  const [note, setNote] = useState("");
  const r = review.data;
  if (review.error) return <p className="error">{review.error.message}</p>;
  if (!r) return null;

  return (
    <>
      <p className="muted small">
        Неделя с {day(r.weekStart)} · {r.doneThisWeek ? "обзор проведён" : r.due ? "пора провести обзор" : "обзор ещё не пора"} · недель подряд: {r.streak}
      </p>
      <div className="group">
        <h2>Сделано за 7 дней</h2>
        {r.wins.length === 0 && <p className="muted small">Ничего не отмечено.</p>}
        <ul className="list">
          {r.wins.map((w, i) => (
            <li key={i}>
              <span className={`dot ${w.kind === "let_go" ? "" : "done"}`} />
              <div className="grow">
                <div>{w.text || w.projectTitle}</div>
                <div className="muted small">
                  {WIN[w.kind]} · {w.projectTitle}
                </div>
              </div>
              <span className="muted small time">{moment(w.at)}</span>
            </li>
          ))}
        </ul>
      </div>
      {!r.doneThisWeek && (
        <form
          className="form"
          onSubmit={(e) => {
            e.preventDefault();
            done.mutate({ note: note.trim() });
          }}
        >
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={2000} placeholder="Что мешало, что меняю на следующей неделе" aria-label="Заметка" />
          <div className="actions">
            <button className="primary" disabled={done.isPending}>
              Обзор проведён
            </button>
            {done.error && <span className="error small">{done.error.message}</span>}
          </div>
        </form>
      )}
    </>
  );
}

// --- настройки ---

const FIELDS: [keyof Settings, string, string, number, number][] = [
  ["maxActiveProjects", "max_active_projects", "Слотов в работе", 1, 10],
  ["maxBlockedProjects", "max_blocked_projects", "Слотов ожидания", 1, 10],
  ["monthlyMoneyPool", "monthly_money_pool", "Денег в месяц, ₽ (0 — не считать)", 0, 1e9],
  ["weeklyHoursPool", "weekly_hours_pool", "Часов в неделю (0 — не считать)", 0, 168],
  ["cooldownHours", "cooldown_hours", "Идея остывает, часов", 0, 720],
  ["maxProjectWeeks", "max_project_weeks", "Проект не дольше, недель", 1, 52],
  ["reviewHour", "review_hour", "Час обзора", 0, 23],
];
const WEEKDAYS = ["Воскресенье", "Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота"];

function SettingsTab() {
  const settings = useRead<Settings>("newera.settings");
  const save = useWrite("newera.settings_edit");
  const s = settings.data;
  if (settings.error) return <p className="error">{settings.error.message}</p>;
  if (!s) return null;

  return (
    <form
      className="form settings"
      key={JSON.stringify(s)}
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const args: Record<string, unknown> = { timezone: String(f.get("timezone")).trim(), review_weekday: Number(f.get("review_weekday")) };
        for (const [, name] of FIELDS) args[name] = Number(f.get(name));
        save.mutate(args);
      }}
    >
      {FIELDS.map(([key, name, title, min, max]) => (
        <label key={name}>
          <span>{title}</span>
          <input name={name} type="number" min={min} max={max} defaultValue={s[key]} required />
        </label>
      ))}
      <label>
        <span>День обзора</span>
        <select name="review_weekday" defaultValue={s.reviewWeekday}>
          {WEEKDAYS.map((d, i) => (
            <option key={d} value={i}>
              {d}
            </option>
          ))}
        </select>
      </label>
      <label>
        <span>Часовой пояс</span>
        <input name="timezone" defaultValue={s.timezone} required maxLength={64} />
      </label>
      <div className="actions">
        <button className="primary" disabled={save.isPending}>
          Сохранить
        </button>
        {save.isSuccess && <span className="muted small">Сохранено</span>}
        {save.error && <span className="error small">{save.error.message}</span>}
      </div>
    </form>
  );
}
