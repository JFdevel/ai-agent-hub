/** Результаты инструментов study.* (server/hub/modules/study.py). */

export type Item = {
  id: string;
  kind: "debt" | "task";
  discipline: string;
  teacher: string | null;
  status: string;
  status_name: string;
  my_deadline: string | null;
  task_text: string;
  task_link: string;
  notes: string;
  form: string;
  semester: string;
  in_lms: boolean;
  last_contact: string | null;
  actions: { code: string; label: string }[];
};

export type ItemDetail = Item & {
  events: { at: string; text: string }[];
  teachers: { name: string; email: string; contacts: string; url: string }[];
};

export type Visit = {
  teacher: string;
  email: string;
  message_url: string;
  contacts: string;
  error: string;
  urgent: boolean;
  items: { id: string; discipline: string; why: string; urgent: boolean }[];
  days: { date: string; start: string; end: string; room: string; hint: string }[];
};

export type StudyToday = { visits: Visit[]; working: Item[]; synced: string | null };
