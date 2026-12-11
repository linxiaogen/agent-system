import { useMemo } from "react";
import { resolveClaim } from "../evidence";
import type { Reading } from "../evidence";
import { buildTeamView, readReceipt } from "../teamView";
import type { TeamMember, TeamRound, TeamTool } from "../teamView";
import type { RunEvent } from "../types";
import { Markdown } from "./Markdown";
import "./team-investigation.css";

function readings(member: TeamMember, round: TeamRound): Reading[] {
  return member.tools.flatMap((tool) => {
    const proof = readReceipt(tool);
    if (!proof || !tool.result) return [];
    return [{ ...proof, seq: tool.result.seq, worker: member.index ?? undefined, round: round.number ?? undefined }];
  });
}

function CitedText({ text, at, reads }: { text: string; at: number; reads: Reading[] }) {
  if (!/【(?:读取|用例):/.test(text)) return <Markdown text={text} />;
  return text.split("\n").map((line, i) => {
    const claim = resolveClaim(line, at, { reads, files: [], tests: [] });
    return <div className="team-claim" key={i}>
      <Markdown text={claim.text} />
      {claim.reads.map((read, j) => (
        <a key={j} href={`#team-line-${read.seq}-${read.start}`}
          onClick={() => document.getElementById(`team-event-${read.seq}`)?.focus({ preventScroll: true })}>
          {read.round != null && `第 ${read.round} 轮 · `}
          {read.worker != null && `Worker ${read.worker + 1} · `}
          {read.path} · L{read.start}–L{read.end}
        </a>
      ))}
      {claim.invalid && <small>引用未匹配到读取记录</small>}
    </div>;
  });
}

function ToolRecord({ tool, closed }: { tool: TeamTool; closed: boolean }) {
  const call = tool.call?.data;
  const result = tool.result?.data;
  const proof = readReceipt(tool);
  const path = proof?.path || result?.path || call?.args?.path;
  const status = result ? (result.ok === true ? "已完成" : result.ok === false ? "失败" : "状态未记录")
    : closed ? "缺少结果" : "等待结果";
  const tone = result?.ok === true ? "ok" : result?.ok === false ? "error" : "pending";
  const name = result?.name || call?.name || "工具名称未记录";
  const resultSeq = tool.result?.seq;

  return (
    <details
      className="team-tool"
      id={resultSeq != null ? `team-event-${resultSeq}` : undefined}
      tabIndex={-1}
      onFocus={(e) => {
        // Links from the workbench evidence panel focus the result directly.
        if (e.target === e.currentTarget) e.currentTarget.open = true;
      }}
    >
      <summary>
        <span className="team-tool-name">{name}</span>
        {typeof path === "string" && path && <code>{path}{proof && ` · L${proof.start}–L${proof.end}`}</code>}
        <span className="team-status" data-tone={tone}>{status}</span>
      </summary>
      <div className="team-tool-body">
        {proof ? (
          <>
            <p>{proof.kind === "test_file" ? "测试文件" : "源码"}读取记录 #{resultSeq}
              {proof.truncated && " · 返回内容已截断"}</p>
            <pre>{proof.excerpt.split(/\r?\n/).map((line, i) => (
              <span id={`team-line-${resultSeq}-${proof.start + i}`} key={i}>{proof.start + i}  {line}{"\n"}</span>
            ))}</pre>
          </>
        ) : (
          <>
            {call?.args && Object.keys(call.args).length > 0 && (
              <><p>调用参数</p><pre>{JSON.stringify(call.args, null, 2)}</pre></>
            )}
            {result && <p>工具返回 #{resultSeq}</p>}
            {typeof result?.output === "string" && result.output.length > 0
              ? <pre>{result.output}</pre>
              : <p>{result ? result.output === "" ? "返回内容为空" : "日志缺少返回内容"
                : closed ? "日志缺少此次调用的结果" : "等待工具返回"}</p>}
          </>
        )}
      </div>
    </details>
  );
}

function Worker({ member, reads, closed }: { member: TeamMember; reads: Reading[]; closed: boolean }) {
  const finding = member.finding?.data;
  const label = member.index === null ? "成员编号未记录" : `Worker ${member.index + 1}`;
  const status = finding?.stopped ? "预算耗尽" : finding?.text ? "已提交结论"
    : closed || finding ? "缺少结论" : "待提交结论";
  return (
    <article className="team-member">
      <header className="team-member-head">
        <h4>{member.role || label}</h4>
        {member.role && <span>{label}</span>}
        <span className="team-status" data-tone={finding?.stopped ? "error" : undefined}>{status}</span>
      </header>
      <div className="team-brief">
        {member.brief ? <CitedText text={member.brief} at={member.seq} reads={reads} /> : "分工未记录"}
      </div>
      {member.finding && finding?.text && <section className="team-finding">
        <h5>调研结论</h5>
        <CitedText text={finding.text} at={member.finding.seq} reads={reads} />
      </section>}
      <section className="team-tools">
        <h5>工具记录</h5>
        {member.tools.map((tool) => <ToolRecord key={tool.seq} tool={tool} closed={closed || !!finding} />)}
        {!member.tools.length && <p className="team-note">{
          finding?.tools === 0 ? "本次未调用工具"
            : finding?.tools ? `共调用 ${finding.tools} 次，日志缺少逐次明细`
            : "暂无工具记录"
        }</p>}
      </section>
    </article>
  );
}

function Review({ round, ended, reads }: { round: TeamRound; ended: boolean; reads: Reading[] }) {
  const verdict = round.review?.data.verdict;
  const decision = verdict === "accept" ? "通过" : verdict === "revise" ? "要求补充调研" : verdict;
  const closed = round.accepted?.forced === true ? "达到轮数上限，强制收尾"
    : round.accepted ? "已收尾" : round.revised ? "已派发下一轮" : "";
  return (
    <footer className="team-review">
      <h4>Supervisor 评审</h4>
      <span className="team-status" data-tone={
        round.accepted?.forced || verdict === "revise" ? "pending" : verdict === "accept" ? "ok" : undefined
      }>{decision || (ended || closed || round.review ? "评审意见未记录" : "待评审")}</span>
      {closed && <strong>{closed}</strong>}
      {round.review?.data.feedback && <div className="team-feedback">
        <CitedText text={round.review.data.feedback} at={round.review.seq} reads={reads} />
      </div>}
    </footer>
  );
}

export function TeamInvestigation({ events }: { events: RunEvent[] }) {
  const view = useMemo(() => buildTeamView(events), [events]);
  const byMember = new Map(view.rounds.flatMap((r) => r.workers.map((w) => [w, readings(w, r)] as const)));
  const allReads = [...byMember.values()].flat();
  return (
    <section className="team-investigation" aria-label="Team 协作">
      {!view.rounds.length && <p className="team-note">{view.ended ? "日志中没有团队分工记录" : "等待 Supervisor 分工"}</p>}
      {view.rounds.map((round) => (
        <section className="team-round" key={`${view.runId}-${round.key}`}>
          <h3>{round.number === null ? "轮次未记录" : `第 ${round.number} 轮`}</h3>
          <div className="team-members">
            {round.workers.map((member) => (
              <Worker key={member.index ?? `unknown-${member.seq}`} member={member} reads={byMember.get(member)!}
                closed={!!(view.ended || round.review || round.accepted || round.revised)} />
            ))}
          </div>
          {!round.workers.length && <p className="team-note">日志中没有成员分工记录</p>}
          <Review round={round} ended={view.ended} reads={allReads} />
        </section>
      ))}
      {view.summary?.text && <section className="team-summary"><h3>团队结论</h3>
        <CitedText text={view.summary.text} at={view.summary.seq} reads={allReads} />
      </section>}
      {view.failure !== undefined && <p className="team-failure" role="status">运行失败{view.failure && ` · ${view.failure}`}</p>}
    </section>
  );
}
