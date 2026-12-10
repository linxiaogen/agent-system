import type { Block } from "../blocks";
import { ApprovalCard } from "./ApprovalCard";
import { AskCard } from "./AskCard";
import { DiffView } from "./DiffView";
import { Markdown } from "./Markdown";
import { ToolCard } from "./ToolCard";

interface Props {
  blocks: Block[];
  canAct: boolean;
  /** run 停在审批 / 反问上 */
  waiting?: boolean;
  onDecide: (decision: "approve" | "deny") => void;
  onAnswer: (text: string) => void;
}

const TONE: Record<string, string> = {
  ok: "text-ok",
  warn: "text-warn",
  err: "text-err",
  info: "text-dim",
};

function Status({ text, tone }: { text: string; tone: string }) {
  return (
    <div className="flex items-center gap-3 py-1">
      <span className="h-px flex-1 bg-line-soft" />
      <span className={`text-[11.5px] tracking-wide ${TONE[tone] ?? "text-dim"}`}>{text}</span>
      <span className="h-px flex-1 bg-line-soft" />
    </div>
  );
}

export function Timeline({ blocks, canAct, waiting = false, onDecide, onAnswer }: Props) {
  if (blocks.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3">
        <div className="grid h-11 w-11 place-items-center rounded-xl border border-line bg-panel2 text-[16px] text-dim">
          ⌘
        </div>
        <div className="text-[13px] text-text/70">左边选一个 run，或者登录后直接发起一个</div>
        <div className="text-[11.5px] text-dim/70">
          每次运行的事件都会落到 data/logs/，这里只是回放
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-[1120px] px-5 py-4">
      <div className="space-y-2.5">
        {blocks.map((block) => (
          <div key={block.id} className="block-enter">
            {renderBlock(block)}
          </div>
        ))}
      </div>
    </div>
  );

  function renderBlock(block: Block) {
    switch (block.kind) {
      case "agent":
        return (
          <div className="rounded-lg border border-line border-l-2 border-l-accent/50 bg-panel2/60 px-3.5 py-2.5">
            {block.streaming ? (
              <div className="caret whitespace-pre-wrap break-words text-[13px]">{block.text}</div>
            ) : (
              <Markdown text={block.text} />
            )}
          </div>
        );

      case "tool":
        return (
          <ToolCard
            name={block.name}
            args={block.args}
            result={block.result}
            pending={waiting && !block.result}
          />
        );

      case "approval":
        return (
          <ApprovalCard
            reason={block.reason}
            calls={block.calls}
            resolved={block.resolved}
            canAct={canAct}
            onDecide={onDecide}
          />
        );

      case "ask":
        return <AskCard question={block.question} canAct={canAct} onAnswer={onAnswer} />;

      case "status":
        return <Status text={block.text} tone={block.tone} />;

      case "fanout":
        return (
          <div className="overflow-hidden rounded-lg border border-line bg-panel">
            <div className="flex items-center gap-2 border-b border-line px-3.5 py-1.5">
              <span className="text-accent">⤴</span>
              <span className="text-[12px] text-text">拆成 {block.subtasks.length} 路并发</span>
            </div>
            <ol className="space-y-1.5 px-3.5 py-2.5">
              {block.subtasks.map((task, index) => (
                <li key={index} className="flex gap-2 text-[12.5px] text-dim">
                  <span className="tnum text-dim/60">{String(index + 1).padStart(2, "0")}</span>
                  <span>{task}</span>
                </li>
              ))}
            </ol>
          </div>
        );

      case "worker":
        return (
          <div
            className={`overflow-hidden rounded-lg border bg-panel ${
              block.stopped ? "border-err/40" : "border-line"
            }`}
          >
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 border-b border-line px-3.5 py-1.5">
              <span className="text-dim/70">├</span>
              <span className="text-[12px] text-text">
                <span className="tnum text-dim">[{block.index}]</span> {block.title}
              </span>
              <span className="tnum ml-auto font-mono text-[11px] text-dim">{block.meta}</span>
            </div>
            <div className="px-3.5 py-2.5">
              {block.stopped && (
                <div className="mb-1.5 inline-flex items-center gap-1 rounded border border-err/30 bg-err/10 px-1.5 py-0.5 text-[11px] text-err">
                  ⚠ 预算耗尽，这份调研不算数
                </div>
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
          <div className="overflow-hidden rounded-lg border border-line bg-panel">
            <div className="flex items-center gap-2 border-b border-line px-3.5 py-1.5">
              <span className="text-accent">◈</span>
              <span className="text-[12px] text-text">
                派活 · 第 {block.round} 轮 · {block.assignments.length} 个 worker
              </span>
            </div>
            <ol className="space-y-2 px-3.5 py-2.5">
              {block.assignments.map((item, index) => (
                <li key={index} className="flex gap-2 text-[12.5px]">
                  <span className="tnum text-dim/60">{String(index + 1).padStart(2, "0")}</span>
                  <span className="text-dim">
                    <span className="text-text">{item.role}</span>
                    <span className="text-dim/60"> · </span>
                    {item.brief}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        );

      case "teamReview": {
        const pass = block.verdict === "accept";
        return (
          <div
            className={`rounded-lg border px-3.5 py-2 ${
              pass ? "border-ok/30 bg-ok/[0.06]" : "border-warn/30 bg-warn/[0.06]"
            }`}
          >
            <div className={`flex items-center gap-2 text-[12px] ${pass ? "text-ok" : "text-warn"}`}>
              <span>{pass ? "◇" : "◆"}</span>
              评审 · 第 {block.round} 轮 · {pass ? "通过" : "要返工"}
            </div>
            {block.feedback && (
              <div className="mt-1.5 whitespace-pre-wrap text-[12.5px] text-dim">
                {block.feedback}
              </div>
            )}
          </div>
        );
      }

      case "teamAccepted":
        return <Status text={`收尾${block.forced ? " · 轮数到顶" : ""}`} tone="ok" />;

      case "summary":
        return (
          <div className="overflow-hidden rounded-lg border border-ok/25 bg-gradient-to-b from-ok/[0.09] to-transparent">
            <div className="flex items-center gap-2 border-b border-ok/15 px-3.5 py-1.5">
              <span className="text-ok">◆</span>
              <span className="text-[11.5px] font-medium tracking-wide text-ok">结论</span>
              {block.findings > 0 && (
                <span className="tnum ml-auto text-[11px] text-dim">{block.findings} 份材料</span>
              )}
            </div>
            <div className="px-3.5 py-2.5">
              <Markdown text={block.text} />
            </div>
          </div>
        );

      case "artifact":
        return (
          <div className="overflow-hidden rounded-lg border border-line bg-panel">
            <div className="flex items-center gap-2 border-b border-line px-3.5 py-1.5 font-mono text-[12px]">
              <span className="text-dim">✎</span>
              <span>{block.path}</span>
              <span className="ml-auto text-[11px] text-dim">{block.artifactKind}</span>
            </div>
            <div className="p-2.5">
              <DiffView diff={block.diff} />
            </div>
          </div>
        );

      case "failure":
        return (
          <div className="rounded-lg border border-err/40 bg-err/[0.08] px-3.5 py-2.5">
            <div className="text-[12px] text-err">run 失败</div>
            <div className="mt-0.5 font-mono text-[12px] text-dim">{block.text}</div>
          </div>
        );

      default:
        return null;
    }
  }
}
