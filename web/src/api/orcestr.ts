/** Результаты инструментов orcestr.* (server/hub/modules/orcestr.py). */

export type Server = {
  id: string;
  name: string;
  status: string;
  error: string | null;
  cpu: number | null;
  mem_pct: number | null;
  disk_pct: number | null;
  load1: number | null;
  up_at: number | null;
  reboot_required: boolean;
  failed_units: string[];
};

export type Service = { server: string; id: string; title: string; status: string; problems: string[] };

export type Container = {
  name: string;
  state: string;
  health: string | null;
  restarts: number;
  started_at: number | null;
  cpu: number | null;
  mem: number | null;
};

export type Deploy = {
  commit: string | null;
  subject: string | null;
  result: string | null;
  run_at: number | null;
  failed: string | null;
  running: boolean;
  timer: boolean;
};

export type ServiceDetail = Service & { kind: string | null; repo: string | null; containers: Container[]; deploy: Deploy | null };

export type Alert = {
  key: string;
  server: string | null;
  service: string | null;
  severity: string;
  title: string;
  detail: string | null;
  started_at: number;
  muted_until: number | null;
};

export type Past = { severity: string; title: string; detail: string | null; started_at: number; resolved_at: number | null };

export type Line = { at: number | null; level: string | null; text: string };

export type Backup = {
  server: string;
  job: string;
  kind: string;
  ok_at: number | null;
  size: number | null;
  next_at: number | null;
  failed: boolean;
  error: string | null;
  running: boolean;
  download: number | null;
};

export type Env = {
  path: string;
  exists: boolean;
  entries: { key: string; value: string; secret: boolean }[];
  missing: { key: string; default: string }[];
  extra: string[];
};

export type Point = { t: number; cpu: number | null; mem_pct: number | null; load1: number | null };

export type Process = { pid: number; user: string; cpu: number; mem: number; rss: number; elapsed: number; command: string };

export type Unit = { unit: string; active: string; sub: string; description: string };

export type DeployKey = { public_key: string; exists: boolean; settings_url: string; remote: string };

export type Access = { ok: boolean; default_branch: string | null; output: string };

export type Checkout = { dir: string; compose: string[]; example: string; env_exists: boolean };

export type DockerDisk = { type: string; count: number; active: number; size: string; reclaimable: string };

/** node.status (server/hub/modules/node.py): узел на ПК и его копии снимков. */
export type NodeCopy = { server: string; job: string; file: string; size: number; at: number };

export type NodeStatus = {
  seen_at: number | null;
  online: boolean;
  host: string | null;
  free: number | null;
  copies: NodeCopy[];
  errors: string[];
};

/** Статус orcestr → цвет точки. */
export const DOT: Record<string, string> = {
  ok: "done",
  up: "done",
  warn: "warning",
  warning: "warning",
  degraded: "critical",
  down: "critical",
  critical: "critical",
};
