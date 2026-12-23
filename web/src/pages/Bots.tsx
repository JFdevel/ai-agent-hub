import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type {
  Bans,
  Chat,
  CirclesStats,
  DaySummary,
  Editors,
  Job,
  Jobs,
  Misses,
  Pending,
  Summary,
  Video,
  VideoPage,
  Visitors,
} from "../api/bots";
import { ApiError } from "../api/client";
import { keys, useRead, useTools, useWrite } from "../api/queries";
import { ConfirmButton } from "../components/ConfirmButton";
import { Title } from "../components/Title";

export function Bots() {
  const tools = useTools();
  const has = (name: string) => tools.data?.some((t) => t.name === name) ?? false;
  return (
    <section>
      <Title module="bots">Боты</Title>
      {has("bots.chats") && <SummaryBot />}
      {has("bots.circles") && <Circles />}
    </section>
  );
}

// --- пересказ чата ---

const CHAT_DOT: Record<string, string> = { allowed: "done", pending: "warning", blocked: "", left: "" };
const CHAT_STATUS: Record<string, string> = { allowed: "разрешён", pending: "ждёт решения", blocked: "запрещён", left: "бота удалили" };

function SummaryBot() {
  const chats = useRead<Chat[]>("bots.chats", undefined, 60_000);
  return (
    <div className="group">
      <h2>Пересказ чата</h2>
      {chats.error && <p className="error">{chats.error.message}</p>}
      <ul className="list">
        {chats.data?.map((c) => (
          <ChatRow key={c.chat_id} chat={c} />
        ))}
      </ul>
      {chats.data?.length === 0 && <p className="muted">Бота ещё никуда не добавили</p>}
    </div>
  );
}

function ChatRow({ chat: c }: { chat: Chat }) {
  const [open, setOpen] = useState(false);
  const change = useWrite("bots.chat");
  const act = (action: string, enabled = false) => change.mutate({ chat_id: c.chat_id, action, enabled });
  const meta = [
    CHAT_STATUS[c.status],
    c.today_messages ? `${c.today_messages} сегодня` : null,
    c.autopost && c.status === "allowed" ? "автопост" : null,
    c.status === "pending" && c.added_by ? `добавил ${c.added_by}` : null,
  ];
  return (
    <>
      <li>
        <button className="link left grow" onClick={() => setOpen(!open)} disabled={c.status !== "allowed"}>
          <span className={`dot ${CHAT_DOT[c.status] ?? ""}`} />
          <span>{c.title || c.chat_id}</span>
          <span className="muted small"> · {change.error?.message ?? meta.filter(Boolean).join(" · ")}</span>
        </button>
        {c.status === "allowed" ? (
          <>
            <button disabled={change.isPending} onClick={() => act("autopost", !c.autopost)}>
              {c.autopost ? "Без автопоста" : "Автопост"}
            </button>
            <ConfirmButton disabled={change.isPending} onConfirm={() => act("block")}>
              Запретить
            </ConfirmButton>
          </>
        ) : c.status !== "left" ? (
          <>
            <button className={c.status === "pending" ? "primary" : undefined} disabled={change.isPending} onClick={() => act("allow")}>
              Разрешить
            </button>
            <ConfirmButton disabled={change.isPending} onConfirm={() => act("leave")}>
              Выйти из чата
            </ConfirmButton>
          </>
        ) : null}
      </li>
      {open && (
        <li className="detail">
          <ChatDays chatId={c.chat_id} />
        </li>
      )}
    </>
  );
}

function ChatDays({ chatId }: { chatId: number }) {
  const days = useRead<DaySummary[]>("bots.days", { chat_id: chatId, limit: 7 });
  const [n, setN] = useState<number | null>(null);
  const made = useRead<Summary>("bots.summarize", { chat_id: chatId, days: n ?? 1 }, undefined, n !== null);
  return (
    <div className="grow">
      <div className="actions">
        {[1, 3, 7].map((d) => (
          <button key={d} className={n === d ? "primary" : undefined} disabled={made.isFetching} onClick={() => setN(d)}>
            Пересказ за {d === 1 ? "сегодня" : `${d} дня`}
          </button>
        ))}
        {made.isFetching && <span className="muted small">Пишу…</span>}
      </div>
      {made.error && <p className="error small">{made.error.message}</p>}
      {n !== null && made.data && <p className="prose">{made.data.text}</p>}
      {n === null &&
        days.data?.map((d) => (
          <div key={d.day} className="day">
            <div className="muted small">
              {d.day}
              {!d.final && " · дописывается"}
            </div>
            <p className="prose">{d.summary}</p>
          </div>
        ))}
      {n === null && days.data?.length === 0 && <p className="muted small">Рассказов пока нет</p>}
    </div>
  );
}

// --- кружочки ---

const TABS = ["Архив", "Люди", "Баны", "Промахи", "Заливки"] as const;
type Tab = (typeof TABS)[number];

function Circles() {
  const stats = useRead<CirclesStats>("bots.circles", undefined, 60_000);
  const pending = useRead<Pending>("bots.pending", undefined, 60_000);
  const [tab, setTab] = useState<Tab>("Архив");
  const s = stats.data;
  return (
    <div className="group">
      <h2>Кружочки</h2>
      {stats.error && <p className="error">{stats.error.message}</p>}
      {s && (
        <p className="muted small">
          {s.videos} клипов · {s.uses_total} отправок · {s.users_24h} человек за сутки
          {s.new_users_24h ? ` (новых ${s.new_users_24h})` : ""}
          {pending.data?.count ? ` · ${pending.data.count} на модерации в Telegram` : ""}
        </p>
      )}
      <div className="tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} className={tab === t ? "active" : undefined} onClick={() => setTab(t)}>
            {t}
            {t === "Промахи" && s?.missed_queries ? <span className="muted"> {s.missed_queries}</span> : null}
          </button>
        ))}
      </div>
      {tab === "Архив" && <Archive />}
      {tab === "Люди" && <People />}
      {tab === "Баны" && <BansTab />}
      {tab === "Промахи" && <MissesTab />}
      {tab === "Заливки" && <JobsTab />}
    </div>
  );
}

function Archive() {
  const [q, setQ] = useState("");
  const [page, setPage] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const found = useRead<VideoPage>("bots.videos", { q, page });
  const pages = found.data ? Math.max(1, Math.ceil(found.data.total / 24)) : 1;
  return (
    <>
      <input
        className="search"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setPage(0);
        }}
        placeholder="Поиск"
        aria-label="Поиск кружков"
      />
      {found.error && <p className="error">{found.error.message}</p>}
      <ul className="circles">
        {found.data?.items.map((v) => (
          <li key={v.id} className={open === v.id ? "open" : undefined}>
            <button className="link" onClick={() => setOpen(open === v.id ? null : v.id)}>
              <img src={`/api/bots/circles/${v.id}/thumb`} alt="" loading="lazy" />
              <span>{v.title}</span>
              <span className="muted small">{v.uses}</span>
            </button>
          </li>
        ))}
      </ul>
      {open !== null && found.data?.items.find((v) => v.id === open) && (
        <VideoEditor key={open} video={found.data.items.find((v) => v.id === open)!} onClose={() => setOpen(null)} />
      )}
      {pages > 1 && (
        <div className="actions">
          <button disabled={page === 0} onClick={() => setPage(page - 1)}>
            ←
          </button>
          <span className="muted small">
            {page + 1} из {pages} · {found.data?.total}
          </span>
          <button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
            →
          </button>
        </div>
      )}
    </>
  );
}

function VideoEditor({ video: v, onClose }: { video: Video; onClose: () => void }) {
  const [f, setF] = useState({ title: v.title, tags: v.tags, description: v.description });
  const edit = useWrite("bots.video_edit");
  const del = useWrite("bots.video_delete");
  const qc = useQueryClient();
  const [replacing, setReplacing] = useState(false);
  const [replaceError, setReplaceError] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });

  const replace = async (file: File) => {
    setReplacing(true);
    setReplaceError(null);
    try {
      const r = await fetch(`/api/bots/circles/${v.id}/media`, { method: "PUT", body: file, headers: { "X-Hub": "1", "Content-Type": file.type || "video/mp4" } });
      if (!r.ok) throw new ApiError(r.status, (await r.json().catch(() => ({}))).detail);
      await qc.invalidateQueries({ queryKey: keys.data });
    } catch (e) {
      setReplaceError(e instanceof Error ? e.message : String(e));
    } finally {
      setReplacing(false);
    }
  };

  return (
    <form
      className="form video-editor"
      onSubmit={(e) => {
        e.preventDefault();
        edit.mutate({ id: v.id, ...f });
      }}
    >
      {v.local && <video src={`/api/bots/circles/${v.id}/media`} controls playsInline className="round" />}
      <input value={f.title} onChange={set("title")} placeholder="Название" aria-label="Название" required />
      <input value={f.tags} onChange={set("tags")} placeholder="Теги через запятую" aria-label="Теги" />
      <input value={f.description} onChange={set("description")} placeholder="Описание" aria-label="Описание" />
      <div className="actions">
        <button className="primary" disabled={edit.isPending}>
          {edit.isSuccess && !edit.isPending ? "Сохранено" : "Сохранить"}
        </button>
        <label className="button">
          {replacing ? "Заливаю…" : "Заменить файл"}
          <input type="file" accept="video/*" hidden disabled={replacing} onChange={(e) => e.target.files?.[0] && void replace(e.target.files[0])} />
        </label>
        <ConfirmButton disabled={del.isPending} onConfirm={() => del.mutate({ id: v.id }, { onSuccess: onClose })}>
          Удалить
        </ConfirmButton>
        <button type="button" className="link" onClick={onClose}>
          Закрыть
        </button>
        <span className="muted small">
          id {v.id}
          {v.added_by && ` · ${v.added_by}`}
        </span>
      </div>
      {(edit.error ?? del.error) && <p className="error small">{(edit.error ?? del.error)!.message}</p>}
      {replaceError && <p className="error small">{replaceError}</p>}
    </form>
  );
}

function People() {
  const editors = useRead<Editors>("bots.editors");
  const remove = useWrite("bots.editor_remove");
  const add = useWrite("bots.editor_add");
  const [f, setF] = useState({ user_id: "", note: "" });
  const [q, setQ] = useState("");
  const visitors = useRead<Visitors>("bots.visitors", { q, page: 0 });
  const allow = (user_id: number, note: string) => add.mutate({ user_id, note });

  return (
    <>
      <h3>Редакторы</h3>
      <p className="muted small">Добавляют кружки без модерации. Владельцы: {editors.data?.owners.join(", ")}</p>
      <ul className="list">
        {editors.data?.editors.map((u) => (
          <li key={u.user_id}>
            <span className="grow">
              {u.note || u.user_id} <span className="muted small">· {u.user_id} · добавил {u.added}</span>
            </span>
            <ConfirmButton disabled={remove.isPending} onConfirm={() => remove.mutate({ user_id: u.user_id })}>
              Убрать
            </ConfirmButton>
          </li>
        ))}
      </ul>
      <form
        className="actions"
        onSubmit={(e) => {
          e.preventDefault();
          allow(Number(f.user_id), f.note);
          setF({ user_id: "", note: "" });
        }}
      >
        <input value={f.user_id} onChange={(e) => setF({ ...f, user_id: e.target.value })} placeholder="Telegram ID" inputMode="numeric" pattern="-?\d+" required aria-label="Telegram ID" />
        <input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Кто это" aria-label="Кто это" />
        <button disabled={add.isPending}>Добавить</button>
        {(add.error ?? remove.error) && <span className="error small">{(add.error ?? remove.error)!.message}</span>}
      </form>

      <h3>Посетители {visitors.data && <span className="muted small">{visitors.data.total}</span>}</h3>
      <input className="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Имя, @ник или ID" aria-label="Поиск людей" />
      <ul className="list">
        {visitors.data?.items.map((p) => (
          <li key={p.user_id}>
            <span className={`dot ${p.banned ? "error" : p.editor ? "done" : ""}`} />
            <span className="grow">
              {p.name || p.username || p.user_id}
              <span className="muted small">
                {p.username && ` · @${p.username}`} · {p.user_id}
                {p.source && ` · ${p.source}`}
                {p.last_seen && ` · ${p.last_seen.slice(0, 10)}`}
              </span>
            </span>
            {!p.editor && !p.banned && (
              <button disabled={add.isPending} onClick={() => allow(p.user_id, p.name || p.username)}>
                В редакторы
              </button>
            )}
          </li>
        ))}
      </ul>
    </>
  );
}

function BansTab() {
  const bans = useRead<Bans>("bots.bans");
  const ban = useWrite("bots.ban");
  const unban = useWrite("bots.unban");
  const text = useWrite("bots.ban_text");
  const [f, setF] = useState({ user_id: "", note: "", reason: "" });
  const [draft, setDraft] = useState<string | null>(null);
  const shown = draft ?? bans.data?.text ?? "";
  return (
    <>
      <form
        className="actions"
        onSubmit={(e) => {
          e.preventDefault();
          ban.mutate({ user_id: Number(f.user_id), note: f.note, reason: f.reason }, { onSuccess: () => setF({ user_id: "", note: "", reason: "" }) });
        }}
      >
        <input value={f.user_id} onChange={(e) => setF({ ...f, user_id: e.target.value })} placeholder="Telegram ID" inputMode="numeric" pattern="-?\d+" required aria-label="Telegram ID" />
        <input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Кто это" aria-label="Кто это" />
        <input value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} placeholder="Что ответить ему" aria-label="Ответ" />
        <button disabled={ban.isPending}>Забанить</button>
        {ban.error && <span className="error small">{ban.error.message}</span>}
      </form>
      <ul className="list">
        {bans.data?.items.map((b) => (
          <li key={b.user_id}>
            <span className="grow">
              {b.note || b.user_id}
              <span className="muted small">
                {" "}
                · {b.user_id}
                {b.reason && ` · «${b.reason}»`}
              </span>
            </span>
            <button disabled={unban.isPending} onClick={() => unban.mutate({ user_id: b.user_id })}>
              Разбанить
            </button>
          </li>
        ))}
      </ul>
      {bans.data?.items.length === 0 && <p className="muted small">Банов нет</p>}
      <form
        className="actions"
        onSubmit={(e) => {
          e.preventDefault();
          text.mutate({ text: shown }, { onSuccess: () => setDraft(null) });
        }}
      >
        <input className="grow" value={shown} onChange={(e) => setDraft(e.target.value)} placeholder={bans.data?.default_text} aria-label="Ответ забаненным" />
        <button disabled={text.isPending || draft === null}>Сохранить ответ</button>
      </form>
    </>
  );
}

function MissesTab() {
  const misses = useRead<Misses>("bots.misses");
  const clear = useWrite("bots.misses_clear");
  const found = misses.data?.items.filter((m) => m.found > 0).length ?? 0;
  return (
    <>
      <div className="actions">
        <button disabled={clear.isPending || !found} onClick={() => clear.mutate({ what: "found" })}>
          Убрать найденные{found ? ` (${found})` : ""}
        </button>
        <ConfirmButton disabled={clear.isPending || !misses.data?.total} onConfirm={() => clear.mutate({ what: "all" })}>
          Очистить всё
        </ConfirmButton>
        {clear.error && <span className="error small">{clear.error.message}</span>}
      </div>
      <ul className="list">
        {misses.data?.items.map((m) => (
          <li key={m.id}>
            <span className={`dot ${m.found ? "done" : ""}`} />
            <span className="grow">
              {m.query}
              <span className="muted small">
                {" "}
                · {m.count} раз{m.found ? ` · уже находится ${m.found}` : ""}
              </span>
            </span>
            <button className="link small" disabled={clear.isPending} onClick={() => clear.mutate({ what: "ids", ids: [m.id] })}>
              Убрать
            </button>
          </li>
        ))}
      </ul>
      {misses.data?.total === 0 && <p className="muted small">Всё находится</p>}
    </>
  );
}

function JobsTab() {
  const [watch, setWatch] = useState(false);
  const jobs = useRead<Jobs>("bots.jobs", undefined, watch ? 3000 : undefined);
  const start = useWrite("bots.job_start");
  const [pages, setPages] = useState({ page_from: 1, page_to: 10 });
  const running = jobs.data ? [jobs.data.imports, jobs.data.refresh, jobs.data.scrape].some((j) => j.running) : false;
  // Пока что-то идёт — опрашиваем часто, закончилось — перестаём
  useEffect(() => {
    if (jobs.data) setWatch(running);
  }, [jobs.data, running]);
  const run = (name: string) => start.mutate({ name, ...pages }, { onSuccess: () => setWatch(true) });
  return (
    <>
      {start.error && <p className="error small">{start.error.message}</p>}
      <ul className="list">
        <JobRow title="Импорт в Telegram" note={`в папке ${jobs.data?.import_pending ?? 0}`} job={jobs.data?.imports} onStart={() => run("import")} busy={start.isPending} />
        <JobRow title="Проверка клипов" note="живы ли file_id, обновить превью" job={jobs.data?.refresh} onStart={() => run("refresh")} busy={start.isPending} />
        <li>
          <span className="grow">Копии на сервере</span>
          <button disabled={start.isPending || running} onClick={() => run("fetch-missing")}>
            Скачать недостающие
          </button>
        </li>
        <JobRow title="Сбор мемов" note={`страницы ${pages.page_from}–${pages.page_to}`} job={jobs.data?.scrape} onStart={() => run("scrape")} busy={start.isPending}>
          <input type="number" min={1} max={500} value={pages.page_from} onChange={(e) => setPages({ ...pages, page_from: Number(e.target.value) })} aria-label="Со страницы" className="narrow" />
          <input type="number" min={1} max={500} value={pages.page_to} onChange={(e) => setPages({ ...pages, page_to: Number(e.target.value) })} aria-label="По страницу" className="narrow" />
        </JobRow>
      </ul>
    </>
  );
}

function JobRow({ title, note, job, onStart, busy, children }: { title: string; note: string; job?: Job; onStart: () => void; busy: boolean; children?: React.ReactNode }) {
  const last = job?.results.at(-1);
  const state = job?.running ? `${job.percent}%` : job?.finished ? "готово" : "";
  return (
    <li>
      <span className={`dot ${job?.running ? "info" : job?.finished ? "done" : ""}`} />
      <span className="grow">
        {title}
        <span className="muted small">
          {" "}
          · {note}
          {state && ` · ${state}`}
          {last && ` · ${String(last.title ?? last.name ?? last.file ?? last.status ?? "")}`}
        </span>
      </span>
      {children}
      <button disabled={busy || job?.running} onClick={onStart}>
        Запустить
      </button>
    </li>
  );
}
