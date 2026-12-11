import { demoEvents, demoMode, loadDemo } from "./demo";
import type { RunMode, RunSummaryRow, Session } from "./types";

/** 出错时把后端的 detail 抛出来，方便直接显示 */
export async function request<T>(url: string, init?: RequestInit): Promise<T> {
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

/** 没有后端时的只读会话：能看，不能写 */
const DEMO_SESSION: Session = { write_enabled: false, authenticated: false };

export const api = {
  /** 拿不到后端时返回"只读"，而不是抛错——静态演示不该在头上挂个红字 */
  session: async (): Promise<Session> => {
    if (demoMode()) return DEMO_SESSION;
    try {
      return await request<Session>("/api/auth/session");
    } catch {
      return DEMO_SESSION;
    }
  },

  login: (password: string) =>
    request<{ authenticated: boolean }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    }),

  runs: async (): Promise<{ runs: RunSummaryRow[]; count: number }> => {
    try {
      return await request<{ runs: RunSummaryRow[]; count: number }>("/api/runs");
    } catch (cause) {
      // 没有后端（Pages）就回放录像；录像也没有才把原错误抛出去
      const demo = await loadDemo();
      if (!demo) throw cause;
      const runs: RunSummaryRow[] = demo.runs.map((row) => ({
        run_id: row.run_id,
        mode: row.mode,
        task: row.task,
        model: row.model,
        workspace: row.workspace,
        events: row.events,
        status: row.status,
        updated_at: row.updated_at,
      }));
      return { runs, count: runs.length };
    }
  },

  run: async (runId: string): Promise<RunSummaryRow> => {
    try {
      return await request<RunSummaryRow>(`/api/runs/${encodeURIComponent(runId)}`);
    } catch (cause) {
      const row = (await loadDemo())?.runs.find((item) => item.run_id === runId);
      if (!row) throw cause;
      return row as RunSummaryRow;
    }
  },

  /** 演示模式下的"事件流"：一次性给全，不走 SSE */
  demoEvents: (runId: string) => demoEvents(runId),
  demoMode,

  create: (body: { task: string; workspace: string | null; mode: RunMode; n: number | null; selected_files?: string[]; attachment_ids?: string[] }) =>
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
  send: (runId: string, text: string, attachment_ids?: string[]) =>
    request<{ run_id: string; pid: number }>(`/api/runs/${encodeURIComponent(runId)}/message`, {
      method: "POST",
      body: JSON.stringify({ text, attachment_ids }),
    }),

  cancel: (runId: string) =>
    request<{ ok: boolean }>(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
      method: "POST",
      body: "{}",
    }),
};
