import { useState } from "react";
import { useRead, useWrite } from "../api/queries";
import { Spark } from "../components/Spark";
import { ago } from "../lib/format";

type Verdict = "better" | "worse" | "same" | null;
type Change = {
  key: string;
  title: string;
  better: "up" | "down" | null;
  now: number | null;
  before: number | null;
  low: number | null;
  high: number | null;
  verdict: Verdict;
};
type Done = { tool: string; title: string; count: number };
type WeekData = {
  start: string;
  end: string;
  changes: Change[];
  nights: { nights: number; met: number; evening_minutes: number } | null;
  done: Done[];
};
type Review = { week: string; end: string; text: string; model: string | null; created_at: number; data: WeekData };
type Series = { key: string; title: string; points: { date: string; value: number }[] };

const DOT: Record<string, string> = { better: "done", worse: "critical" };
const num = (v: number | null) => (v === null ? "—" : Number.isInteger(v) ? String(v) : v.toFixed(1));
const day = (iso: string) => iso.slice(8, 10) + "." + iso.slice(5, 7);

/** 28 дней одной цифры: пропуски — разрыв, шкала — от нуля до максимума этой цифры. */
function spark(s: Series | undefined, end: string): (number | null)[] {
  const byDate = new Map(s?.points.map((p) => [p.date, p.value]));
  const top = Math.max(1, ...(s?.points.map((p) => p.value) ?? []));
  const last = new Date(end + "T00:00:00Z");
  return Array.from({ length: 28 }, (_, i) => {
    const d = new Date(last.getTime() - (27 - i) * 86_400_000).toISOString().slice(0, 10);
    const v = byDate.get(d);
    return v === undefined ? null : (v / top) * 100;
  });
}

export function Week() {
  const [weeksAgo, setWeeksAgo] = useState(0);
  const overview = useRead<WeekData>("week.overview", { ago: weeksAgo });
  const history = useRead<Series[]>("week.history", { days: 28 + 7 * weeksAgo });
  const reviews = useRead<Review[]>("week.reviews", { limit: 52 });
  const write = useWrite("week.review_now");
  const w = overview.data;
  const review = reviews.data?.find((r) => w && r.end === w.end) ?? (weeksAgo === 0 ? reviews.data?.[0] : undefined);

  return (
    <section>
      <h1 className="title">
        Неделя
        {w && (
          <span className="muted small">
            {day(w.start)}–{day(w.end)}
          </span>
        )}
      </h1>
      <div className="actions">
        <button onClick={() => setWeeksAgo(weeksAgo + 1)}>← Раньше</button>
        <button disabled={weeksAgo === 0} onClick={() => setWeeksAgo(weeksAgo - 1)}>
          Позже →
        </button>
      </div>

      <div className="group">
        <h2>Обзор</h2>
        {review ? (
          <>
            <p className="review">{review.text}</p>
            <p className="muted small">
              {review.model ?? "без модели"} · {ago(review.created_at)} · за {day(review.week)}–{day(review.end)}
            </p>
          </>
        ) : (
          <p className="muted small">Обзор пишется сам в воскресенье вечером.</p>
        )}
        {weeksAgo === 0 && (
          <button disabled={write.isPending} onClick={() => write.mutate({})}>
            {write.isPending ? "Пишу…" : review ? "Переписать" : "Написать сейчас"}
          </button>
        )}
        {write.error && <p className="error small">{write.error.message}</p>}
      </div>

      {w && (
        <div className="group">
          <h2>Цифры</h2>
          {w.changes.length === 0 && <p className="muted small">Хаб ещё ничего не запомнил: замер — раз в час.</p>}
          <ul className="list">
            {w.changes.map((c) => (
              <li key={c.key}>
                <span className={`dot ${DOT[c.verdict ?? ""] ?? ""}`} />
                <div className="grow">
                  <div>{c.title}</div>
                  <Spark values={spark(history.data?.find((s) => s.key === c.key), w.end)} label={`${c.title} за 4 недели`} />
                </div>
                <span className="muted small">{num(c.before)} →</span>
                <span className="value">{num(c.now)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {w && (w.done.length > 0 || w.nights) && (
        <div className="group">
          <h2>Сделано</h2>
          <ul className="list">
            {w.nights && (
              <li>
                <span className="grow">Ночей в цель</span>
                <span className="muted small">
                  {w.nights.met} из {w.nights.nights} · в среднем {w.nights.evening_minutes} мин после отбоя
                </span>
              </li>
            )}
            {w.done.map((d) => (
              <li key={d.tool}>
                <span className="grow">{d.title}</span>
                <span className="muted small">×{d.count}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
