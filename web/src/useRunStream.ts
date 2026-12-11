import { useEffect, useRef, useState } from "react";

import { demoEvents, demoMode } from "./demo";
import { isTerminal } from "./types";
import type { RunEvent } from "./types";

export type RunPhase = "running" | "waiting" | "finished" | "failed";

/**
 * 事件 → run 的实时状态。
 *
 * 为什么不直接用列表接口里的 status：那是**刷新那一刻**的快照。run 刚暂停时，
 * 列表里还是 running，审批按钮就不见了（真踩过：已登录却显示"登录后可以批准"）。
 * 事件流是最快、也是唯一准确的来源。
 */
const PHASE_BY_EVENT: Record<string, RunPhase> = {
  "run.started": "running",
  "run.continued": "running",
  "run.resumed": "running",
  "run.replayed": "running",
  "approval.resolved": "running",
  "ask.resolved": "running",
  "run.paused": "waiting",
  "run.finished": "finished",
  "run.failed": "failed",
};

export interface StreamState {
  connected: boolean;
  /** 收到终态事件后为 true */
  ended: boolean;
  /** 第几次重连（0 = 没断过） */
  retries: number;
  /** 从事件流推出来的进度状态；还没收到相关事件时为 null */
  phase: RunPhase | null;
}

interface Options {
  /** 正在跑 / 等审批的 run 要追新事件；回放历史 run 就不用了 */
  follow: boolean;
  /** 递增这个值可以强制重新订阅（审批后事件会追加到同一个日志） */
  nonce?: number;
  /** 接着聊或审批前最后看到的序号，历史终态只能用于回放。 */
  after?: number;
  /** 收到终态事件时回调一次，App 用它刷新列表 */
  onTerminal?: (event: RunEvent) => void;
}

/** 重连退避上限：1s → 2s → 4s → 8s → 10s 封顶 */
const MAX_DELAY_MS = 10_000;
/** 合批刷新间隔，约 30fps。delta 一秒能来几十条，逐条 setState 会按住主线程 */
const FLUSH_MS = 33;

export interface StreamResult extends StreamState {
  /** 已收到的全部事件（按 seq 递增） */
  events: RunEvent[];
}

/**
 * 订阅一个 run 的事件流。
 *
 * 三件设计里承诺过的事：
 * 1. **指数退避重连**——断了不会傻等浏览器默认的 3s 轮询，按 0.5s 起翻倍重试
 * 2. **30fps 合批**——事件先进缓冲，每 33ms 才 setState 一次
 * 3. **重放去重**——服务端重连时会从头重放，靠单调递增的 ``seq`` 过滤掉重复
 */
export function useRunStream(runId: string | null, options: Options): StreamResult {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [state, setState] = useState<StreamState>({
    connected: false,
    ended: false,
    retries: 0,
    phase: null,
  });

  // 用 ref 拿最新的回调，避免它变化时重建连接
  const onTerminalRef = useRef(options.onTerminal);
  onTerminalRef.current = options.onTerminal;

  const follow = options.follow;
  const nonce = options.nonce ?? 0;
  const after = options.after ?? 0;

  useEffect(() => {
    setEvents([]);
    setState({ connected: false, ended: false, retries: 0, phase: null });
    if (!runId) return;

    let disposed = false;
    let ended = false;
    let source: EventSource | null = null;
    let retryTimer: number | null = null;
    let flushTimer: number | null = null;
    let closeTimer: number | null = null;
    let pending: RunEvent[] = [];
    let lastSeq = 0;
    let attempt = 0;

    const cancelClose = () => {
      if (closeTimer !== null) {
        window.clearTimeout(closeTimer);
        closeTimer = null;
      }
    };

    const flush = () => {
      flushTimer = null;
      if (pending.length === 0) return;
      const batch = pending;
      pending = [];
      setEvents((prev) => prev.concat(batch));
    };

    const schedule = () => {
      if (flushTimer !== null) return;
      flushTimer = window.setTimeout(flush, FLUSH_MS);
    };

    const connect = () => {
      if (disposed) return;
      const url = `/api/runs/${encodeURIComponent(runId)}/events${follow ? "?follow=1" : ""}`;
      source = new EventSource(url);

      source.onopen = () => {
        attempt = 0;
        setState((prev) => ({ ...prev, connected: true, retries: 0 }));
      };

      source.onmessage = (message: MessageEvent<string>) => {
        let event: RunEvent;
        try {
          event = JSON.parse(message.data) as RunEvent;
        } catch {
          return;
        }
        if (event.seq <= lastSeq) return; // 重连后的重放，跳过
        lastSeq = event.seq;
        pending.push(event);
        schedule();
        if (event.seq <= after) return;

        // 实时状态以事件为准（列表里的 status 只是刷新那一刻的快照）
        const nextPhase = PHASE_BY_EVENT[event.type];
        if (nextPhase) {
          setState((prev) => (prev.phase === nextPhase ? prev : { ...prev, phase: nextPhase }));
        }

        if (isTerminal(event.type)) {
          ended = true;
          flush();
          setState((prev) => ({ ...prev, ended: true }));
          onTerminalRef.current?.(event);

          // run.paused 不是"结束"：用户还要点批准 / 回答，之后子进程会继续往
          // 同一个日志里写。这时关流，批准完界面就不动了（真踩过）。
          // 所以暂停时保持连接——follow=1 的服务端会继续推新事件。
          if (event.type === "run.paused") return;

          // 真终态：一个 run 接着聊之后会有多个 run.finished，收到第一个就关
          // 会把后面几轮丢掉，所以延后 600ms 关；期间来新事件就取消。
          cancelClose();
          closeTimer = window.setTimeout(() => {
            closeTimer = null;
            source?.close();
            source = null;
          }, 600);
          return;
        }

        // 新的一轮开始了（run.continued / 续跑的事件），回到"未结束"
        cancelClose();
        if (ended) {
          ended = false;
          setState((prev) => ({ ...prev, ended: false }));
        }
      };

      source.onerror = () => {
        source?.close();
        source = null;
        setState((prev) => ({ ...prev, connected: false }));
        if (disposed || ended) return;
        attempt += 1;
        const delay = Math.min(500 * 2 ** (attempt - 1), MAX_DELAY_MS);
        setState((prev) => ({ ...prev, retries: attempt }));
        retryTimer = window.setTimeout(connect, delay);
      };
    };

    // 静态演示模式：没有后端可订阅，录像里的事件一次性给全。
    // 刻意不模拟"逐条到达"——那是假动画，会让人以为它在真跑。
    if (demoMode()) {
      const recorded = demoEvents(runId);
      const last = recorded && recorded.length > 0 ? recorded[recorded.length - 1] : null;
      if (recorded && last) {
        setEvents(recorded);
        let phase: RunPhase | null = null;
        for (const event of recorded) {
          const next = PHASE_BY_EVENT[event.type];
          if (next) phase = next;
        }
        setState({
          connected: true,
          ended: isTerminal(last.type),
          retries: 0,
          phase,
        });
      }
      // 不要再去连 /api：它一定 404，连上就会进入无限退避重连
      return () => {
        disposed = true;
      };
    }

    connect();

    return () => {
      disposed = true;
      source?.close();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (flushTimer !== null) window.clearTimeout(flushTimer);
      if (closeTimer !== null) window.clearTimeout(closeTimer);
    };
  }, [runId, follow, nonce, after]);

  return { ...state, events };
}
