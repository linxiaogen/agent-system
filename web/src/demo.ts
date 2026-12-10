import type { RunEvent, RunSummaryRow } from "./types";

/**
 * 静态演示模式：没有后端时用录下来的真实 run 回放。
 *
 * 为什么需要：GitHub Pages 只发静态文件，`/api` 一定 404。但前端不该因此白屏——
 * `web/public/demo.json` 里是几次真实运行的完整事件流（脱敏过的），
 * 加载它就能把整个工作台跑起来，只是不能发起新任务。
 *
 * 降级是**运行时**判断的，不是构建期开关：同一份构建产物在 Pages 和自托管后端
 * 上都能用——有后端就调接口，没有就回放。
 */

export interface DemoData {
  generated_at: string;
  note: string;
  runs: (RunSummaryRow & { label?: string })[];
  events: Record<string, RunEvent[]>;
}

let cache: DemoData | null = null;
let pending: Promise<DemoData | null> | null = null;
let active = false;

/** 当前是否处于静态演示模式（拿到过一次 demo.json 就为 true） */
export function demoMode(): boolean {
  return active;
}

export function demoNote(): string {
  return cache?.note ?? "静态演示：这些是录制的运行，页面不能发起新任务。";
}

function demoUrl(): string {
  const base = import.meta.env.BASE_URL ?? "/";
  return `${base.endsWith("/") ? base : `${base}/`}demo.json`;
}

export async function loadDemo(): Promise<DemoData | null> {
  if (cache) return cache;
  if (!pending) {
    pending = (async () => {
      try {
        const response = await fetch(demoUrl(), { cache: "no-cache" });
        if (!response.ok) return null;
        const data = (await response.json()) as DemoData;
        if (!data || !Array.isArray(data.runs) || !data.events) return null;
        cache = data;
        active = true;
        return data;
      } catch {
        // 没有 demo.json 也没关系：说明这是个只有后端的部署
        return null;
      }
    })();
  }
  return pending;
}

/** 某个 run 的全部事件（按 seq 升序）。演示模式下没有流，一次性给全。 */
export function demoEvents(runId: string): RunEvent[] | null {
  const events = cache?.events?.[runId];
  if (!events) return null;
  return [...events].sort((a, b) => a.seq - b.seq);
}

/** 测试用：重置模块状态 */
export function resetDemoForTests(): void {
  cache = null;
  pending = null;
  active = false;
}
