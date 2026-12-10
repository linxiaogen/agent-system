import type { Block } from "../blocks";
import { ApprovalCard } from "./ApprovalCard";
import { AskCard } from "./AskCard";
import { DiffView } from "./DiffView";
import { Markdown } from "./Markdown";
import { ToolCard } from "./ToolCard";

interface Props {
  blocks: Block[];
  canAct: boolean;
  onDecide: (decision: "approve" | "deny") => void;
  onAnswer: (text: string) => void;
}

const toneClass: Record<string, string> = {
  ok: "text-ok",
  warn: "text-warn",
  err: "text-err",
  info: "text-dim",
};

export function Timeline({ blocks, canAct, onDecide, onAnswer }: Props) {
  if (blocks.length === 0) {
    return <div className="p-6 text-[13px] text-dim">选一个 run 开始回放。</div>;
  }

  return (
    <div className="space-y-3 p-4">
      {blocks.map((block) => {
        switch (block.kind) {
          case "agent":
            return (
              <div
                key={block.id}
                className="rounded-lg border border-line bg-panel2 px-3 py-2 text-[13px]"
              >
                {block.streaming ? (
                  <div className="whitespace-pre-wrap break-words">
                    {block.text}
                    <span className="ml-0.5 inline-block h-[13px] w-[7px] animate-pulse bg-accent/80 align-middle" />
                  </div>
                ) : (
                  <Markdown text={block.text} />
                )}
              </div>
            );

          case "tool":
            return (
              <div key={block.id}>
                <ToolCard name={block.name} args={block.args} result={block.result} />
              </div>
            );

          case "approval":
            return (
              <ApprovalCard
                key={block.id}
                reason={block.reason}
                calls={block.calls}
                resolved={block.resolved}
                canAct={canAct}
                onDecide={onDecide}
              />
            );

          case "ask":
            return (
              <AskCard
                key={block.id}
                question={block.question}
                canAct={canAct}
                onAnswer={onAnswer}
              />
            );

          case "status":
            return (
              <div
                key={block.id}
                className={`py-1 text-center text-[12px] ${toneClass[block.tone] ?? "text-dim"}`}
              >
                {block.text}
              </div>
            );

          case "fanout":
            return (
              <div key={block.id} className="rounded-lg border border-line bg-panel px-3 py-2">
                <div className="mb-1 text-[12.5px] text-text">⤴ 拆成 {block.subtasks.length} 路并发</div>
                <ol className="space-y-1 text-[12.5px] text-dim">
                  {block.subtasks.map((task, index) => (
                    <li key={index}>
                      {index + 1}. {task}
                    </li>
                  ))}
                </ol>
              </div>
            );

          case "worker":
            return (
              <div
                key={block.id}
                className={`rounded-lg border bg-panel ${
                  block.stopped ? "border-err/50" : "border-line"
                }`}
              >
                <div className="flex items-baseline gap-2 border-b border-line px-3 py-1.5">
                  <span className="text-dim">├</span>
                  <span className="text-[12.5px] text-text">
                    [{block.index}] {block.title}
                  </span>
                  <span className="ml-auto font-mono text-[11.5px] text-dim">{block.meta}</span>
                </div>
                <div className="px-3 py-2 text-[13px]">
                  {block.stopped && (
                    <div className="mb-1 text-[12px] text-err">⚠ 预算耗尽，这份调研不算数</div>
                  )}
                  {block.text ? (
                    <Markdown text={block.text} />
                  ) : (
                    <div className="text-[12px] text-dim">（这一路没有产出结论）</div>
                  )}
                </div>
              </div>
            );

          case "teamPlan":
            return (
              <div key={block.id} className="rounded-lg border border-line bg-panel px-3 py-2">
                <div className="mb-1 text-[12.5px] text-text">
                  👥 派活（第 {block.round} 轮，{block.assignments.length} 个 worker）
                </div>
                <ol className="space-y-1 text-[12.5px] text-dim">
                  {block.assignments.map((item, index) => (
                    <li key={index}>
                      {index + 1}. <span className="text-text">{item.role}</span>：{item.brief}
                    </li>
                  ))}
                </ol>
              </div>
            );

          case "teamReview": {
            const pass = block.verdict === "accept";
            return (
              <div
                key={block.id}
                className={`rounded-lg border bg-panel px-3 py-2 ${
                  pass ? "border-ok/40" : "border-warn/50"
                }`}
              >
                <div className={`text-[12.5px] ${pass ? "text-ok" : "text-warn"}`}>
                  🔍 评审（第 {block.round} 轮）：{pass ? "通过" : "要返工"}
                </div>
                {block.feedback && (
                  <div className="mt-1 whitespace-pre-wrap text-[12.5px] text-dim">
                    {block.feedback}
                  </div>
                )}
              </div>
            );
          }

          case "teamAccepted":
            return (
              <div key={block.id} className="py-1 text-center text-[12px] text-ok">
                ✅ 收尾{block.forced ? "（轮数到顶，强制收尾）" : ""}
              </div>
            );

          case "summary":
            return (
              <div key={block.id} className="rounded-lg border border-ok/40 bg-ok/5 px-3 py-2">
                <div className="mb-1 text-[12px] text-ok">结论</div>
                <div className="text-[13px]">
                  <Markdown text={block.text} />
                </div>
              </div>
            );

          case "artifact":
            return (
              <div key={block.id} className="rounded-lg border border-line bg-panel">
                <div className="border-b border-line px-3 py-1.5 font-mono text-[12.5px]">
                  {block.path}
                </div>
                <div className="p-2">
                  <DiffView diff={block.diff} />
                </div>
              </div>
            );

          case "failure":
            return (
              <div
                key={block.id}
                className="rounded-lg border border-err/50 bg-err/10 px-3 py-2 text-[12.5px] text-err"
              >
                run 失败：{block.text}
              </div>
            );

          default:
            return null;
        }
      })}
    </div>
  );
}
