import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError, read, runTool, unwrap, type AuditEntry, type Confirmation, type FeedItem, type Me } from "./client";

export const keys = {
  me: ["me"] as const,
  tools: ["tools"] as const,
  modules: ["modules"] as const,
  // Всё, что показывают данные инструментов, висит на "data": одна инвалидация после записи обновляет экран
  data: ["data"] as const,
  pending: ["data", "hub.pending"] as const,
  audit: ["data", "hub.audit"] as const,
  tool: (name: string, args?: Record<string, unknown>) => ["data", name, args ?? {}] as const,
};

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async (): Promise<Me | null> => {
      try {
        return await unwrap(api.GET("/api/me"));
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return null;
        throw e;
      }
    },
    staleTime: Infinity,
  });
}

export function useLogin() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: { login: string; password: string; code: string }) =>
      unwrap(api.POST("/api/login", { body })),
    onSuccess: (me) => qc.setQueryData(keys.me, me),
  });
}

export function useLogout() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/logout")),
    onSettled: () => {
      qc.clear();
      qc.setQueryData(keys.me, null);
    },
  });
}

export function useTools() {
  return useQuery({ queryKey: keys.tools, queryFn: () => unwrap(api.GET("/api/tools")), staleTime: Infinity });
}

export function usePending() {
  return useQuery({
    queryKey: keys.pending,
    queryFn: () => read<Confirmation[]>("hub.pending"),
    refetchInterval: 10_000,
  });
}

export function useAudit() {
  return useQuery({ queryKey: keys.audit, queryFn: () => read<AuditEntry[]>("hub.audit", { limit: 200 }) });
}

export function useDecide() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, approve }: { id: string; approve: boolean }) =>
      approve
        ? unwrap(api.POST("/api/confirmations/{cid}/approve", { params: { path: { cid: id } } }))
        : unwrap(api.POST("/api/confirmations/{cid}/reject", { params: { path: { cid: id } } })),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.data }),
  });
}

/** Модель агента или null, если агент не настроен (нет LLM_API_KEY). */
export function useAgent() {
  return useQuery({
    queryKey: ["agent"],
    queryFn: async () => {
      try {
        return await unwrap(api.GET("/api/agent"));
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null;
        throw e;
      }
    },
    staleTime: Infinity,
  });
}

export function useModules() {
  return useQuery({ queryKey: keys.modules, queryFn: () => unwrap(api.GET("/api/modules")), staleTime: Infinity });
}

export function useToday() {
  return useQuery({ queryKey: keys.tool("hub.today"), queryFn: () => read<FeedItem[]>("hub.today"), refetchInterval: 30_000 });
}

/** Любой инструмент чтения как запрос. enabled=false — не запрашивать, пока не нужно (свёрнутый блок). */
export function useRead<T>(name: string, args?: Record<string, unknown>, refetchInterval?: number, enabled = true) {
  return useQuery({ queryKey: keys.tool(name, args), queryFn: () => read<T>(name, args), refetchInterval, enabled });
}

/** Любой инструмент записи. Ошибка инструмента — исключение; после записи обновляются все данные. */
export function useWrite(name: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (args: Record<string, unknown>) => {
      const out = await runTool(name, args);
      if (out.status === "error") throw new ApiError(400, out.error);
      return out;
    },
    onSettled: () => qc.invalidateQueries({ queryKey: keys.data }),
  });
}
