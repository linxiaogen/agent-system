import { useEffect, useState } from "react";

import { api } from "../api";
import type { Snapshot } from "../types";

interface Props {
  runId: string;
  onClose: () => void;
}

/** run_id 是位置参数（`agent replay <run_id> --step N`），别写成 --run-id */
const replayCommand = (runId: string, index: number) => `agent replay ${runId} --step ${index}`;

/** M5 的时间旅行入口：列出快照，并给出可以直接粘贴的 replay 命令。 */
export function HistoryPanel({ runId, onClose }: Props) {
  const [snapshots, setSnapshots] = useState<Snapshot[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState<number | null>(null);

  useEffect(() => {
    let alive = true;
    setSnapshots(null);
    setError(null);
    api
      .history(runId)
      .then((payload) => {
        if (alive) setSnapshots(payload.snapshots);
      })
      .catch((cause: unknown) => {
        if (alive) setError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => {
      alive = false;
    };
  }, [runId]);

  const copy = async (index: number) => {
    const command = replayCommand(runId, index);
    try {
      await navigator.clipboard.writeText(command);
      setCopied(index);
      window.setTimeout(() => setCopied(null), 1500);
    } catch {
      window.prompt("复制这条命令：", command);
    }
  };

  return (
    <div className="absolute inset-0 z-10 flex justify-end bg-black/30">
      <div className="flex h-full w-[440px] flex-col border-l border-line bg-panel">
        <div className="flex items-center gap-2 border-b border-line px-3 py-2">
          <span className="text-[12.5px] text-text">历史快照</span>
          <span className="text-[11.5px] text-dim">{runId}</span>
          <button
            type="button"
            onClick={onClose}
            className="ml-auto rounded border border-line px-1.5 text-[12px] hover:bg-panel2"
          >
            ✕
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto">
          {error && <div className="p-3 text-[12px] text-err">{error}</div>}
          {!error && snapshots === null && (
            <div className="p-3 text-[12px] text-dim">加载中…</div>
          )}
          {snapshots?.length === 0 && (
            <div className="p-3 text-[12px] text-dim">
              没有快照（这个 run 可能没开 checkpointer）。
            </div>
          )}

          {snapshots?.map((snapshot) => (
            <div key={snapshot.index} className="border-b border-line px-3 py-2">
              <div className="flex items-center gap-2 text-[12px]">
                <span className="text-text">#{snapshot.index}</span>
                <span className="tnum text-dim">
                  {snapshot.step != null && snapshot.step >= 0 ? `step ${snapshot.step}` : "起点"}
                </span>
                <span className="tnum text-dim">{snapshot.messages} 条消息</span>
                {snapshot.results > 0 && (
                  <span className="text-dim">{snapshot.results} 份结论</span>
                )}
                <button
                  type="button"
                  onClick={() => void copy(snapshot.index)}
                  className="ml-auto rounded border border-line px-1.5 text-[11px] hover:bg-panel2"
                >
                  {copied === snapshot.index ? "已复制" : "复制命令"}
                </button>
              </div>
              <div className="mt-1 font-mono text-[11px] text-dim">
                {replayCommand(runId, snapshot.index)}
              </div>
            </div>
          ))}
        </div>

        <div className="border-t border-line px-3 py-2 text-[11px] text-dim">
          回放会从选中快照分出新分支，原历史不受影响。
        </div>
      </div>
    </div>
  );
}
