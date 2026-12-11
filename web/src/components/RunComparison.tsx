import { useEffect, useMemo, useState } from "react";
import { formatDuration } from "../blocks";
import { resultLabels } from "../evidence";
import type { EvidenceIndex, Execution } from "../evidence";
import {
  answerParts, comparisonCandidates, readComparisonSnapshot, modeName, privateNotice, summarizeComparison, taskMatch,
} from "../runComparison";
import type { ComparisonSummary, SnapshotResult } from "../runComparison";
import type { RunEvent, RunSummaryRow } from "../types";
import { Markdown } from "./Markdown";
import "./RunComparison.css";

export interface RunComparisonProps {
  current: RunSummaryRow;
  runs: RunSummaryRow[];
  events: RunEvent[];
  authenticated: boolean;
  demo: boolean;
}

const statuses: Record<string, string> = {
  running: "运行中", finished: "已结束", waiting: "等待处理", failed: "运行失败",
};
const number = new Intl.NumberFormat("zh-CN");

function TestReceipt({ test }: { test: Execution }) {
  return (
    <div className="rc-receipt">
      <small>测试事件 #{test.seq} · {resultLabels[test.status]} · 退出码 {test.exit_code ?? "未记录"}</small>
      {test.command?.length > 0 && <pre>{test.command.map(arg => /\s/.test(arg) ? JSON.stringify(arg) : arg).join(" ")}</pre>}
      <pre>{test.output || "（无输出）"}</pre>
    </div>
  );
}

function Conclusion({ event, index }: { event: NonNullable<ComparisonSummary["conclusion"]>; index: EvidenceIndex }) {
  const parts = answerParts(event.data.text, event.seq, index);
  return (
    <div className="rc-conclusion">
      {parts.map(({ text, claim }, i) => (
        <div key={i}>
          <Markdown text={text} />
          {claim && <details>
            <summary>查看本条依据</summary>
            {claim.invalid && <p className="rc-muted">有引用未能匹配到本次运行的原始记录。</p>}
            {claim.reads.map((read, j) => (
              <div className="rc-receipt" key={j}>
                <code>{read.path} · L{read.start}–{read.end}</code>
                <small>读取事件 #{read.seq} · {read.kind === "test_file" ? "测试文件" : "源码"}</small>
                <pre>{read.excerpt.split("\n").map((line, n) => (read.start + n) + "  " + line).join("\n")}</pre>
              </div>
            ))}
            {claim.targets.map(target => {
              const test = index.tests.filter(t => t.node_id === target && t.seq < event.seq).at(-1);
              return <div className="rc-receipt" key={target}>
                <code>{target}</code>
                {test ? <TestReceipt test={test} /> : <p className="rc-muted">作答时尚无该用例的执行回执。</p>}
              </div>;
            })}
          </details>}
        </div>
      ))}
    </div>
  );
}

function Evidence({ data }: { data: ComparisonSummary }) {
  return (
    <section className="rc-section">
      <h4>工具执行记录</h4>
      <div className="rc-subhead">实际读取 · {data.reads.size} 个路径</div>
      {data.reads.size === 0 && <p className="rc-muted">未记录可定位的成功读取。</p>}
      {Array.from(data.reads, ([path, entries]) => (
        <details key={path}>
          <summary>{path} <small>· {entries.length} 次读取</small></summary>
          {entries.map(entry => (
            <div className="rc-receipt" key={entry.seq}>
              <small>读取事件 #{entry.seq}
                {entry.worker != null && ` · Worker ${entry.worker + 1}`}
                {entry.round != null && ` · 第 ${entry.round} 轮`}
                {entry.range && ` · ${entry.range}`}
                {entry.version && ` · 版本 ${entry.version.slice(0, 8)}`}
                {entry.truncated && " · 原记录已截断"}
              </small>
              <pre>{entry.output || "（无输出）"}</pre>
            </div>
          ))}
        </details>
      ))}
      <div className="rc-subhead">测试执行 · {data.tests.length} 次回执</div>
      {data.tests.length === 0 && <p className="rc-muted">未记录测试执行回执。</p>}
      {data.tests.map(test => (
        <details key={test.seq}>
          <summary>{test.node_id} <strong data-result={test.status}>{resultLabels[test.status]}</strong></summary>
          <TestReceipt test={test} />
        </details>
      ))}
    </section>
  );
}

function RunColumn({ label, row, data, notice, retry }: {
  label: string;
  row: RunSummaryRow;
  data?: ComparisonSummary | null;
  notice?: string;
  retry?: () => void;
}) {
  const status = data?.status ?? row.status;
  const missing = status === "failed" ? "运行失败，未产生最终结论。" :
    status === "waiting" || status === "running" ? "尚无最终结论。" : "记录中缺少最终结论。";
  const conclusion = data?.conclusion;
  return (
    <article className="rc-column" aria-label={label}>
      <header className="rc-column-head">
        <span>{label}</span>
        <h3>{modeName(data?.mode ?? row.mode)} <small data-status={status}>{statuses[status] ?? "状态未知"}</small></h3>
        <code>{row.run_id}</code>
      </header>
      {notice || !data?.hasEvents ? (
        <div className="rc-notice" role="status">
          {notice ?? (data === null ? privateNotice : "尚未收到这次运行的公开事件。")}
          {retry && <button type="button" onClick={retry}>重新读取</button>}
        </div>
      ) : (
        <>
          <dl className="rc-metrics">
            <div><dt>活动时长</dt><dd>{data.duration == null ? "未知" : formatDuration(data.duration / 1000)}</dd></div>
            <div><dt>Token 总用量</dt><dd>{data.tokens == null ? "未知" : number.format(data.tokens)}</dd></div>
          </dl>
          <section className="rc-section">
            <h4>起始任务</h4>
            <p>{data.task || "任务未记录"}</p>
            {data.initialConclusion && (
              <details>
                <summary>查看起始任务的结论 · 事件 #{data.initialConclusion.seq}</summary>
                <Conclusion event={data.initialConclusion} index={data.index} />
              </details>
            )}
            {data.followUps.length > 0 && (
              <details>
                <summary>追加指令 · {data.followUps.length} 条</summary>
                <ol className="rc-prompts">
                  {data.followUps.map(item => <li key={item.seq}><small>事件 #{item.seq}</small><p>{item.text || "指令正文未记录"}</p></li>)}
                </ol>
              </details>
            )}
          </section>
          <section className="rc-section">
            <h4>最终结论 {conclusion && <small>事件 #{conclusion.seq}</small>}</h4>
            {conclusion ? <Conclusion event={conclusion} index={data.index} /> : <p className="rc-muted">{missing}</p>}
            {data.failure && <p className="rc-failure">{data.failure}</p>}
          </section>
          <section className="rc-section">
            <h4>工作目录与选材</h4>
            <code>{data.workspace || "工作目录未记录"}</code>
            {data.files.length ? (
              <details><summary>选中的文件 · {data.files.length} 个</summary>
                <ul>{data.files.map(file => <li key={file}><code>{file}</code></li>)}</ul>
              </details>
            ) : <p className="rc-muted">无文件选择记录。</p>}
          </section>
          <Evidence data={data} />
        </>
      )}
    </article>
  );
}

function sameList(a: string[], b: string[]) {
  return a.length === b.length && a.every((item, i) => item === b[i]);
}

function Pair({ current, events, authenticated, demo, right }: Omit<RunComparisonProps, "runs"> & { right: RunSummaryRow }) {
  const locked = !!right.has_workspace_files && !authenticated;
  const [response, setResponse] = useState<SnapshotResult | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (locked) return;
    return readComparisonSnapshot(right.run_id, demo, setResponse);
  }, [right.run_id, demo, locked, attempt]);

  const leftData = useMemo(() => summarizeComparison(current, events, authenticated), [current, events, authenticated]);
  const rightData = useMemo(() => response && "events" in response ? summarizeComparison(right, response.events, authenticated) : undefined,
    [right, response, authenticated]);
  const differences: string[] = [];
  if (leftData?.hasEvents && rightData?.hasEvents) {
    if (leftData.workspace && rightData.workspace && leftData.workspace !== rightData.workspace) differences.push("工作目录不同");
    if (leftData.hasStart && rightData.hasStart && !sameList(leftData.files, rightData.files)) differences.push("选材记录不同");
    if (!sameList(leftData.followUps.map(f => f.text), rightData.followUps.map(f => f.text))) differences.push("追加指令不同");
  }
  const error = response && "error" in response ? response.error : undefined;
  const notice = locked ? privateNotice : error ?? (response ? undefined : "正在读取对照记录…");
  return (
    <>
      <p className="rc-conditions">
        {taskMatch(leftData ?? current, rightData ?? right)}{differences.length > 0 && " · " + differences.join(" · ")}
      </p>
      <div className="rc-pair">
        <RunColumn label="当前运行" row={current} data={leftData} />
        <RunColumn label="对照运行" row={right} data={rightData} notice={notice} retry={error && error !== privateNotice ? () => {
          setResponse(null);
          setAttempt(value => value + 1);
        } : undefined} />
      </div>
    </>
  );
}

function ComparisonPicker(props: RunComparisonProps) {
  const { current, runs, authenticated, demo } = props;
  const options = useMemo(() => comparisonCandidates(current, runs, authenticated), [current, runs, authenticated]);
  const [choice, setChoice] = useState<string>();
  const right = options.find(r => r.run_id === choice) ?? options[0];
  return (
    <section className="run-comparison" aria-label="两次运行对照">
      <div className="rc-toolbar">
        <h2>两次运行对照 {demo && <small>静态录像</small>}</h2>
        {right && (
          <label>对照记录
            <select name="comparison-run" value={right.run_id} onChange={e => setChoice(e.target.value)} onKeyDown={e => e.stopPropagation()}>
              {options.map(r => (
                <option key={r.run_id} value={r.run_id}>
                  {modeName(r.mode)} · {r.has_workspace_files && !authenticated ? "需登录" : r.task || "任务未记录"} · {r.run_id}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      {right ? (
        <Pair key={JSON.stringify([right.run_id, right.events, right.status, right.updated_at, right.has_workspace_files, authenticated, demo])}
          current={current} events={props.events} authenticated={authenticated} demo={demo} right={right} />
      ) : <p className="rc-notice">还没有其他运行记录可供对照。</p>}
    </section>
  );
}

export function RunComparison(props: RunComparisonProps) {
  return <ComparisonPicker key={props.current.run_id} {...props} />;
}
