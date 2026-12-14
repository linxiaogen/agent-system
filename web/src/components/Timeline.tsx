import { useEffect, useState } from "react";

import type { Block } from "../blocks";
import { ApprovalCard } from "./ApprovalCard";
import { AskCard } from "./AskCard";
import { DiffView } from "./DiffView";
import { Markdown } from "./Markdown";
import { PlanCard } from "./PlanCard";
import { ToolCard } from "./ToolCard";
import { CitedAnswer } from "./CitedAnswer";
import { citations, marker, type HistoryIndex } from "../history";
import { HistoryLink, HistoryRecord } from "./HistoryRecovery";
import type { Claim, EvidenceIndex } from "../evidence";

interface Props {
  history?: HistoryIndex;
  jump?: (seq: number) => void;
  evidence?: EvidenceIndex;
  onEvidence?: (claim: Claim) => void;
  blocks: Block[];
  canAct: boolean;
  /** run 停在审批 / 反问上 */
  waiting?: boolean;
  /** 关掉就看"对话"：隐藏工具调用卡片 */
  showTools?: boolean;
  /** 有选中的 run（但可能还没收到任何事件——刚发起的那几秒） */
  hasRun?: boolean;
  /** run 已经结束（finished / failed）：此时还没有块，说明日志里没有可渲染的事件 */
  finished?: boolean;
  onDecide: (decision: "approve" | "deny") => void;
  onAnswer: (text: string) => void;
  /** 失败后重跑（同一个任务/模式，新开一个 run） */
  onRetry?: () => void;
  onSaveQuestion?: (text:string, seq:number)=>void;
}

const TONE: Record<string, string> = {
  ok: "text-ok",
  warn: "text-warn",
  err: "text-err",
  info: "text-dim",
};

function Status({ text, tone, meta }: { text: string; tone: string; meta?: string }) {
  return (
    <div className="flex items-center gap-3 py-1">
      <span className="h-px flex-1 bg-line-soft" />
      <span className={`text-[11.5px] tracking-wide ${TONE[tone] ?? "text-dim"}`}>
        {text}
        {meta && <span className="tnum ml-2 text-dim/60">{meta}</span>}
      </span>
      <span className="h-px flex-1 bg-line-soft" />
    </div>
  );
}

/** worker 内部用过哪些工具，按名字合并计数：read_file ×3、list_files ×1 ✗ */
function toolChips(calls: { name: string; ok: boolean | null }[]) {
  const map = new Map<string, { ok: number; bad: number }>();
  for (const call of calls) {
    const entry = map.get(call.name) ?? { ok: 0, bad: 0 };
    if (call.ok === false) entry.bad += 1;
    else entry.ok += 1;
    map.set(call.name, entry);
  }
  return [...map.entries()].map(([name, counts]) => ({ name, ...counts }));
}

/** 已经结束、但日志里没有可渲染内容时的解释（早期格式的 JSONL）。 */
function EmptyLogHint() {
  return (
    <div className="flex flex-col items-center justify-center gap-3 py-16">
      <div className="grid h-11 w-11 place-items-center rounded-xl border border-line bg-panel2 text-[16px] text-dim">
        ∅
      </div>
      <div className="text-[13px] text-text/70">这个 run 没有可回放的事件</div>
      <div className="max-w-[420px] text-center text-[11.5px] leading-relaxed text-dim/70">
        它可能是早期版本写下的日志（只有完整的 prompt / 响应，没有拆成工具调用等事件）。
        任务和最终状态仍然有效；重新跑一次就能看到完整时间线。
      </div>
    </div>
  );
}

/** 刚发起、还没有事件时的等待提示：带秒数，让"在动"这件事看得见 */
function WaitingHint() {
  const [seconds, setSeconds] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => setSeconds((value) => value + 1), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <div className="flex flex-col items-center justify-center gap-3 py-20">
      <span className="dot-live inline-block h-2 w-2 rounded-full bg-accent" />
      <div className="text-[13px] text-text/70">
        已发起 {seconds}s，等 agent 的第一次响应…
      </div>
      <div className="text-[11.5px] text-dim/70">
        {seconds < 20
          ? "首字通常在 2–15 秒之间（取决于模型），事件一到这里就开始回放"
          : "比平时久：模型可能排隊或网络慢，等不及可以点右上角「取消运行」"}
      </div>
    </div>
  );
}

export function Timeline({
  history, jump,
  blocks,
  canAct,
  waiting = false,
  showTools = true,
  hasRun = false,
  finished = false,
  onDecide,
  onAnswer,
  onRetry, onSaveQuestion,
  evidence, onEvidence,
}: Props) {
  if (blocks.length === 0) {
    // 选了 run 但还没有事件：刚发起的那几秒（模型首字要等），
    // 不能显示"左边选一个 run"——那会让人以为没生效
    if (hasRun) {
      // 已经结束了却还没有任何块：这不是"在等"，是这条日志里没有可渲染的事件
      // （早期版本的 JSONL 只把整段 prompt/响应写进 llm.*，没有拆成领域事件）。
      // 不给解释的话，用户只会看到一片空白 + 一直转的"已发起 Ns"。
      if (finished) {
        return <EmptyLogHint />;
      }
      return <WaitingHint />;
    }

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

  const visible = showTools ? blocks : blocks.filter((block) => block.kind !== "tool");
  // "run 结束"这类状态块不算内容：只剩它们时，页面看起来是一片空白
  const hasContent = visible.some((block) => block.kind !== "status");

  return (
    <div className="mx-auto w-full max-w-[1120px] px-5 py-4">
      {finished && !hasContent && <EmptyLogHint />}
      <div className="space-y-2.5">
        {visible.map((block) => (
          <div key={block.id} className="block-enter" tabIndex={-1}
            id={"proof-event-"+(block.kind==="tool" ? block.result?.seq ?? block.id : block.id)}>
            {renderBlock(block)}
          </div>
        ))}
      </div>
    </div>
  );

  function answer(block: {text: string; id: number}) {
    const links=history ? citations(history,block.text,block.id) : [];
    const text=links.length ? block.text.replace(marker,"") : block.text;
    return <>
      {!evidence || (!evidence.files.length && !evidence.reads.length) || !onEvidence
        ? <Markdown text={text}/>
        : <CitedAnswer text={text} at={block.id} index={evidence} onEvidence={onEvidence} flagMissing={evidence.files.length > 0}/>}
      {!!links.length && <div className="history-links">{links.map(({ref,hit})=>hit
        ? <HistoryLink key={ref} hit={hit} jump={jump}/>
        : <span key={ref} className="evidence-unmatched">未匹配的历史引用 {ref}</span>)}</div>}
    </>;
  }

  function renderBlock(block: Block) {
    switch (block.kind) {
      case "materials": {
        const {files, notes, sources} = block.data;
        return <details className="chat-receipt">
          <summary>本轮资料 <small>{[files.length && `附件 ${files.length}`, sources.length && `检索片段 ${sources.length}`, notes.length && `项目记忆 ${notes.length}`].filter(Boolean).join(" · ")}</small></summary>
          {files.map(file => <p key={file.id}>附件 · {file.name}</p>)}
          {notes.map((note, i) => <p key={i}>记忆 · {note.text} <small>{note.source_run || "工作区设置"}</small></p>)}
          {sources.map(source => <details key={source.id}><summary>{source.path} · L{source.start}–{source.end}</summary><pre>{source.excerpt}</pre></details>)}
        </details>;
      }
      case "agent":
        return (
          <div className="rounded-lg border border-line border-l-2 border-l-accent/50 bg-panel2/60 px-3.5 py-2.5">
            {block.streaming ? <div className="caret whitespace-pre-wrap break-words text-[13px]">{block.text}</div> : answer(block)}
            {!block.streaming && onSaveQuestion && <button className="work-draft-link" onClick={()=>onSaveQuestion(block.text,block.id)}>保存为评测题</button>}
          </div>
        );

      case "user":
        return (
          <div className="flex justify-end">
            <div className="max-w-[78%] whitespace-pre-wrap break-words rounded-lg rounded-br-sm border border-accent/25 bg-accent/[0.09] px-3.5 py-2 text-[13px] text-text/90">
              {block.text}
            </div>
          </div>
        );

      case "tool": {
        const item=history?.records.find(r=>r.seq===block.result?.seq);
        if(item) return <HistoryRecord record={item} jump={jump}/>;
        return (
          <ToolCard
            name={block.name}
            args={block.args}
            result={block.result}
            pending={waiting && !block.result}
          />
        );
      }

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
        return <Status text={block.text} tone={block.tone} meta={block.meta} />;

      case "fanout":
        return (
          <PlanCard
            kind="fanout"
            items={block.subtasks.map((text, index) => ({ key: `s${index}`, text }))}
          />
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

            {block.toolCalls.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 border-b border-line/60 px-3.5 py-1 text-[10.5px] text-dim/80">
                <span className="text-dim/50">用过</span>
                {toolChips(block.toolCalls).map((chip) => (
                  <span
                    key={chip.name}
                    className="rounded border border-line px-1.5 py-0.5 font-mono"
                    title={`${chip.name}：成功 ${chip.ok} 次${chip.bad ? `，失败 ${chip.bad} 次` : ""}`}
                  >
                    {chip.name}
                    {chip.ok > 1 && <span className="text-dim/60"> ×{chip.ok}</span>}
                    {chip.bad > 0 && <span className="text-err"> ×{chip.bad} ✗</span>}
                  </span>
                ))}
              </div>
            )}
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
          <PlanCard
            kind="team"
            round={block.round}
            items={block.assignments.map((item, index) => ({
              key: `a${index}`,
              title: item.role,
              text: item.brief,
            }))}
          />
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
              {answer(block)}
              {onSaveQuestion && <button className="work-draft-link" onClick={()=>onSaveQuestion(block.text,block.id)}>保存为评测题</button>}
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

      case "anomaly":
        // 运行时护栏：结论和验证结果对不上。刻意做得比普通状态块更显眼——
        // 这种时候界面必须让人停下来，而不是继续相信那段结论
        return (
          <div className="rounded-lg border border-err/50 bg-err/[0.10] px-3.5 py-2.5">
            <div className="flex items-center gap-2 text-[12px] font-medium text-err">
              <span aria-hidden>⚠</span>
              <span>结论与验证结果不一致</span>
            </div>
            <div className="mt-1 text-[12.5px] leading-relaxed text-text/85">{block.detail}</div>
          </div>
        );

      case "failure":
        return (
          <div className="rounded-lg border border-err/40 bg-err/[0.08] px-3.5 py-2.5">
            <div className="flex items-center gap-2">
              <span className="text-[12px] text-err">run 失败</span>
              {onRetry && (
                <button
                  type="button"
                  onClick={onRetry}
                  className="ml-auto rounded border border-err/40 px-2 py-0.5 text-[11px] text-err transition-colors hover:bg-err/10"
                >
                  重试
                </button>
              )}
            </div>
            <div className="mt-0.5 font-mono text-[12px] text-dim">{block.text}</div>
          </div>
        );

      default:
        return null;
    }
  }
}
