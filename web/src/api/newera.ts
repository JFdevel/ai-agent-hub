/** newera, как её отдают инструменты хаба: короткие списки — в полях хаба, остальное — как в её API. */

export type Status = "queued" | "active" | "blocked" | "ready_to_resume" | "paused" | "done" | "dropped";

export type ProjectRow = {
  id: string;
  title: string;
  status: Status;
  next_action: string;
  next_action_at: string | null;
  due_date: string;
  steps: string;
};

export type Idea = {
  id: string;
  title: string;
  note: string;
  status: "inbox" | "parked" | "promoted" | "discarded";
  ready: boolean;
  created_at: string;
  cooldown_until: string | null;
};

export type Project = {
  id: string;
  title: string;
  definitionOfDone: string;
  nextAction: string;
  nextActionAt?: string;
  dueDate: string;
  extensions: number;
  hoursPerWeek: number;
  moneyBudget: number;
  moneySpent: number;
  status: Status;
  startedAt?: string;
  finishedAt?: string;
};

export type Step = { id: string; title: string; optional: boolean; done: boolean };
export type BlockerKind = "delivery" | "venue" | "meeting" | "other";
export type Blocker = {
  id: string;
  projectId: string;
  projectTitle: string;
  kind: BlockerKind;
  description: string;
  expectedDate: string;
  cost: number;
  status: "waiting" | "resolved" | "cancelled";
  overdue: boolean;
};
export type Expense = { id: string; amount: number; note: string; spentOn: string };
export type Event = { id: string; type: string; from?: Status; to?: Status; reason: string; at: string };
export type Detail = { project: Project; steps: Step[]; blockers: Blocker[]; expenses: Expense[]; events: Event[] };

export type Budget = {
  moneyTracked: boolean;
  moneyPool: number;
  moneySpent: number;
  moneyCommitted: number;
  moneyFree: number;
  hoursTracked: boolean;
  hoursPool: number;
  hoursCommitted: number;
  hoursFree: number;
};

export type Summary = {
  active: number;
  maxActive: number;
  blocked: number;
  maxBlocked: number;
  readyToResume: number;
  inbox: number;
  done: number;
  dropped: number;
  finishRate?: number | null;
  today: string;
  latestDueDate: string;
  reviewDue: boolean;
  budget: Budget;
};

export type Win = { kind: "step" | "action" | "finished" | "let_go"; text: string; at: string; projectTitle: string };
export type Review = { weekStart: string; due: boolean; doneThisWeek: boolean; streak: number; wins: Win[] };

export type Settings = {
  maxActiveProjects: number;
  maxBlockedProjects: number;
  monthlyMoneyPool: number;
  weeklyHoursPool: number;
  cooldownHours: number;
  maxProjectWeeks: number;
  timezone: string;
  reviewWeekday: number;
  reviewHour: number;
};

export const STATUS: Record<Status, string> = {
  active: "В работе",
  ready_to_resume: "Пора вернуться",
  blocked: "Ждут",
  queued: "Очередь",
  paused: "Пауза",
  done: "Готово",
  dropped: "Брошено",
};

export const KIND: Record<BlockerKind, string> = {
  delivery: "Доставка",
  venue: "Помещение",
  meeting: "Встреча",
  other: "Другое",
};

const dayFmt = new Intl.DateTimeFormat("ru", { day: "numeric", month: "short" });
const momentFmt = new Intl.DateTimeFormat("ru", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const moneyFmt = new Intl.NumberFormat("ru");

/** «2026-11-30» — календарный день, без сдвига пояса. */
export const day = (iso: string) => dayFmt.format(new Date(`${iso.slice(0, 10)}T00:00:00`));
export const moment = (iso: string) => momentFmt.format(new Date(iso));
export const money = (n: number) => `${moneyFmt.format(n)} ₽`;

/** Момент → значение <input type="datetime-local"> в поясе браузера. */
export function toLocalInput(iso: string): string {
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
