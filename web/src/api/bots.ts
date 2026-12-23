/** Результаты инструментов bots.* (server/hub/modules/bots.py). */

export type Chat = {
  chat_id: number;
  title: string;
  status: "allowed" | "pending" | "blocked" | "left";
  added_by: string | null;
  autopost: boolean;
  updated_at: number;
  today_messages: number;
};

export type DaySummary = { day: string; summary: string; final: boolean };
export type Summary = { text: string; days: number };

export type CirclesStats = {
  videos: number;
  uses_total: number;
  users_total: number;
  users_24h: number;
  new_users_24h: number;
  sends_24h: Record<string, number>;
  submissions_pending: number;
  editors: number;
  banned: number;
  favorites: number;
  missed_queries: number;
  import_pending: number;
  busy: boolean;
};

export type Video = {
  id: number;
  title: string;
  tags: string;
  description: string;
  uses: number;
  added_by: string;
  created_at: string | null;
  local: boolean;
};

export type VideoPage = { total: number; items: Video[] };
export type Editors = { owners: number[]; editors: { user_id: number; note: string; added: number; created_at: string | null }[] };

export type Visitors = {
  total: number;
  items: {
    user_id: number;
    username: string;
    name: string;
    source: string;
    first_seen: string | null;
    last_seen: string | null;
    editor: boolean;
    banned: boolean;
  }[];
};

export type Bans = { text: string; default_text: string; items: { user_id: number; note: string; reason: string; created_at: string | null }[] };
export type Misses = { total: number; items: { id: number; query: string; count: number; last_at: string | null; found: number }[] };

export type Job = {
  percent: number;
  running: boolean;
  finished: boolean;
  results: Record<string, unknown>[];
};

export type Jobs = { imports: Job; refresh: Job; scrape: Job; import_pending: number };
export type Pending = { count: number; items: { id: number; user: string; kind: string; title: string; tags: string; created_at: string | null }[] };
