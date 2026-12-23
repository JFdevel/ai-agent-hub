import { QueryClient } from "@tanstack/react-query";
import createClient from "openapi-fetch";
import type { components, paths } from "./schema.gen";

type Schemas = components["schemas"];
export type Me = Schemas["Me"];
export type ToolInfo = Schemas["ToolInfo"];
export type Outcome = Schemas["Outcome"];
export type Answer = Schemas["Answer"];
export type Step = Schemas["Step"];

/** Результаты инструментов хаба (в контракте они `any`: форма зависит от инструмента). */
export type Confirmation = { id: string; tool: string; args: Record<string, unknown>; actor: string; created_at: number };
export type FeedItem = {
  source: string;
  level: "critical" | "warning" | "info";
  title: string;
  detail: string;
  at: number | null;
  href: string | null;
};
export type AuditEntry = {
  id: number;
  at: number;
  actor: string;
  tool: string;
  args: Record<string, unknown>;
  status: string;
  error: string | null;
};

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail?: unknown,
  ) {
    super(typeof detail === "string" ? detail : `HTTP ${status}`);
  }
}

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
    },
  },
});

export const api = createClient<paths>({ baseUrl: "" });
api.use({
  onRequest({ request }) {
    request.headers.set("X-Hub", "1");
    return request;
  },
  onResponse({ request, response }) {
    // Сессия умерла — перепроверяем /api/me, и приложение само покажет вход
    const path = new URL(request.url).pathname;
    if (response.status === 401 && path !== "/api/login" && path !== "/api/me") {
      void queryClient.invalidateQueries({ queryKey: ["me"] });
    }
    return response;
  },
});

export async function unwrap<T>(call: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  const res = await call;
  if (res.error !== undefined || !res.response.ok) {
    const detail = (res.error as { detail?: unknown } | undefined)?.detail;
    throw new ApiError(res.response.status, detail);
  }
  return res.data as T;
}

export function runTool(name: string, args: Record<string, unknown> = {}): Promise<Outcome> {
  return unwrap(api.POST("/api/tools/{name}", { params: { path: { name } }, body: args }));
}

/** Инструмент чтения: результат или исключение. */
export async function read<T>(name: string, args: Record<string, unknown> = {}): Promise<T> {
  const out = await runTool(name, args);
  if (out.status !== "done") throw new ApiError(500, out.error ?? out.status);
  return out.result as T;
}

/** Вопрос агенту: вся переписка туда, ответ и обновлённая переписка обратно. */
export function askAgent(messages: Record<string, unknown>[]): Promise<Answer> {
  return unwrap(api.POST("/api/agent", { body: { messages } }));
}
