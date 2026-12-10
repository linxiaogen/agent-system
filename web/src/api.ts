import type { RunMode, RunSummaryRow, Session, Snapshot } from "./types";

/** 出错时把后端的 detail 抛出来，方便直接显示 */
async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    headers: init?.body ? { "Content-Type": "application/json" } : undefined,
    ...init,
  });
  if (!response.ok) {
    const payload = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new Error(payload.detail || `HTTP ${response.status}`);
  }
  return (await response.json()) as T;
}

export const api = {
  session: () => request<Session>("/api/auth/session"),

  login: (password: string) =>
    request<{ authenticated: boolean }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),

  runs: () => request<{ runs: RunSummaryRow[]; count: number }>("/api/runs"),

  run: (runId: string) => request<RunSummaryRow>(`/api/runs/${encodeURIComponent(runId)}`),

  history: (runId: string) =>
    request<{ run_id: string; snapshots: Snapshot[] }>(
      `/api/runs/${encodeURIComponent(runId)}/history`,
    ),

  create: (body: { task: string; workspace: string | null; mode: RunMode; n: number | null }) =>
    request<{ run_id: string; mode: string }>("/api/runs", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  resume: (runId: string, body: Record<string, unknown>) =>
    request<{ ok: boolean }>(`/api/runs/${encodeURIComponent(runId)}/resume`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /** 在已有 run 的上下文里接着说一句（同一个 thread） */
  send: (runId: string, text: string) =>
    request<{ run_id: string; pid: number }>(`/api/runs/${encodeURIComponent(runId)}/message`, {
      method: "POST",
      body: JSON.stringify({ text }),
    }),

  cancel: (runId: string) =>
    request<{ ok: boolean }>(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
      method: "POST",
      body: "{}",
    }),
};
