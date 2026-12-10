import { useEffect, useRef, useState } from "react";

import { isTerminal } from "./types";
import type { RunEvent } from "./types";

export interface StreamState {
  /** 已收到的全部事件（按 seq 递增） */
  events: RunEvent[];
  connected: boolean;
  /** 收到终态事件后为 true */
  ended: boolean;
  /** 第几次重连（0 = 没断过） */
  retries: number;
}

interface Options {
  /** 正在跑 / 等审批的 run 要追新事件；回放历史 run 就不用了 */
  follow: boolean;
  /** 递增这个值可以强制重新订阅（审批后事件会追加到同一个日志） */
  nonce?: number;
  /** 收到终态事件时回调一次，App 用它刷新列表 */
  onTerminal?: (event: RunEvent) => void;
}

/** 重连退避上限：1s → 2s → 4s → 8s → 10s 封顶 */
const MAX_DELAY_MS = 10_000;
/** 合批刷新间隔，约 30fps。delta 一秒能来几十条，逐条 setState 会按住主线程 */
const FLUSH_MS = 33;

/**
 * 订阅一个 run 的事件流。
 *
 * 三件设计里承诺过的事：
 * 1. **指数退避重连**——断了不会傻等浏览器默认的 3s 轮询，按 0.5s 起翻倍重试
 * 2. **30fps 合批**——事件先进缓冲，每 33ms 才 setState 一次
 * 3. **重放去重**——服务端重连时会从头重放，靠单调递增的 ``seq`` 过滤掉重复
 */
export function useRunStream(runId: string | null, options: Options): StreamState {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [state, setState] = useState({ connected: false, ended: false, retries: 0 });

  // 用 ref 拿最新的回调，避免它变化时重建连接
  const onTerminalRef = useRef(options.onTerminal);
  onTerminalRef.current = options.onTerminal;

  const follow = options.follow;
  const nonce = options.nonce ?? 0;

  useEffect(() => {
    setEvents([]);
    setState({ connected: false, ended: false, retries: 0 });
    if (!runId) return;

    let disposed = false;
    let ended = false;
    let source: EventSource | null = null;
    let retryTimer: number | null = null;
    let flushTimer: number | null = null;
    let pending: RunEvent[] = [];
    let lastSeq = 0;
    let attempt = 0;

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

        if (isTerminal(event.type)) {
          ended = true;
          flush();
          source?.close();
          source = null;
          setState((prev) => ({ ...prev, ended: true, connected: false }));
          onTerminalRef.current?.(event);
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

    connect();

    return () => {
      disposed = true;
      source?.close();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (flushTimer !== null) window.clearTimeout(flushTimer);
    };
  }, [runId, follow, nonce]);

  return { events, ...state };
}
