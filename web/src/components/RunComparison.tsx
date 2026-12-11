import { useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { formatDuration } from "../blocks";
import { answerParts, resultLabels } from "../evidence";
import type { EvidenceIndex, Execution } from "../evidence";
import {
  comparisonCandidates, readComparisonSnapshot, modeName, privateNotice, summarizeComparison, taskMatch,
} from "../runComparison";
import type { ComparisonSummary, FileRead, SnapshotResult } from "../runComparison";
import type { RunEvent, RunSummaryRow } from "../types";
import { Markdown } from "./Markdown";
import "./RunComparison.css";

export interface RunComparisonProps {
  current: RunSummaryRow;
  runs: RunSummaryRow[];
  events: RunEvent[];
  authenticated: boolean;
  demo: boolean;
  actions?: ReactNode;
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
            {claim.unmatched.length > 0 && <p className="rc-muted">有引用未能匹配到本次运行的原始记录。</p>}
            {claim.reads.map((read, j) => (
              <div className="rc-receipt" key={j}>
                <code>{read.path} · L{read.start}–{read.end}</code>
                <small>读取事件 #{read.seq} · {read.kind === "document" ? "资料原文" : read.kind === "test_file" ? "测试文件" : "源码"}</small>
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

function ReadFiles({ data, kind }: { data: ComparisonSummary; kind?: FileRead["kind"] }) {
  const files = Array.from(data.reads).flatMap(([path, entries]) => {
    const matching = entries.filter(entry => entry.kind === kind);
    return matching.length ? [{ path, entries: matching }] : [];
  });
  if (!files.length) return <span className="rc-muted">无读取记录</span>;
  return files.map(({path, entries}) => (
    <details key={path}>
      <summary title={path}>{path.split("/").at(-1)} <small>{entries.length} 次</small></summary>
      <code>{path}</code>
      {entries.map(entry => (
        <div className="rc-receipt" key={entry.seq}>
          <small>读取事件 #{entry.seq}
            {entry.worker != null && ` · Worker ${entry.worker + 1}`}
            {entry.round != null && ` · 第 ${entry.round} 轮`}
            {entry.range && ` · ${entry.range}`}{entry.version && ` · 版本 ${entry.version.slice(0, 8)}`}
            {entry.truncated && " · 原记录已截断"}
          </small>
          <pre>{entry.output || "（无输出）"}</pre>
        </div>
      ))}
    </details>
  ));
}

function Answer({ data, initial = false }: {data: ComparisonSummary; initial?: boolean}) {
  const event = initial && data.followUps.length ? data.initialConclusion : data.conclusion;
  if (event) return <Conclusion event={event} index={data.index}/>;
  const pending = data.status === "running" || data.status === "waiting";
  return <p className="rc-muted">{data.failure || (pending ? "尚无作答记录" : "未记录作答")}</p>;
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
  const sides = [
    { label: "当前运行", run: current, data: leftData },
    { label: "对照运行", run: right, data: rightData },
  ];
  const bothLoaded = leftData?.hasEvents && rightData?.hasEvents;
  const commonTask = bothLoaded && taskMatch(leftData, rightData) === "起始任务相同" ? leftData.task : null;
  const differences: string[] = [];
  if (bothLoaded) {
    if (leftData.workspace && rightData.workspace && leftData.workspace !== rightData.workspace) differences.push("工作目录不同");
    if (leftData.hasStart && rightData.hasStart && !sameList(leftData.files, rightData.files)) differences.push("选材记录不同");
    if (!sameList(leftData.followUps.map(f => f.text), rightData.followUps.map(f => f.text))) {
      const recipients = sides.filter(side => side.data?.followUps.length);
      const only = recipients.length === 1 ? recipients[0] : undefined;
      differences.push(only
        ? `只有「${current.mode === right.mode ? only.label : modeName(only.run.mode)}」收到追加指令`
        : "两次运行收到的追加指令不同");
    }
  }
  const hasFollowUps = sides.some(s => s.data?.followUps.length);
  const otherReads = sides.some(s => s.data && Array.from(s.data.reads.values()).some(entries => entries.some(e => !e.kind)));
  const error = response && "error" in response ? response.error : undefined;
  const rightNotice = locked ? privateNotice : error ?? (response ? undefined : "正在读取对照记录…");

  function dimension(label: string, content: (data: ComparisonSummary) => ReactNode) {
    return <tr><th scope="row">{label}</th>{sides.map(({run, data}) =>
      <td key={run.run_id}>{data?.hasEvents ? content(data) : <span className="rc-muted">—</span>}</td>)}</tr>;
  }

  return <>
    {commonTask && <section className="rc-task"><h3>共同任务</h3><p>{commonTask}</p></section>}
    {differences.length > 0 && <p className="rc-conditions">{differences.join(" · ")}</p>}
    <table className="rc-matrix" aria-label="运行逐项对照">
      <thead><tr><th scope="col">对照项目</th>{sides.map(({label, run, data}, i) => {
        const status = data?.status ?? run.status;
        const notice = (i === 1 && rightNotice) || (!data?.hasEvents && (data === null ? privateNotice : "尚未收到公开事件。"));
        return <th scope="col" key={run.run_id}>
          <small>{label}</small><div>{modeName(data?.mode ?? run.mode)} <small data-status={status}>{statuses[status] ?? "状态未知"}</small></div>
          {notice && <p className="rc-notice" role="status">{notice}
            {i === 1 && error && error !== privateNotice && <button type="button" onClick={() => {
              setResponse(null); setAttempt(value => value + 1);
            }}>重新读取</button>}
          </p>}
        </th>;
      })}</tr></thead>
      <tbody>
        {!commonTask && dimension("起始任务", data => data.task || "任务未记录")}
        {dimension("首次结论", data => <Answer data={data} initial/>)}
        {dimension("已读源码", data => <ReadFiles data={data} kind="source"/>)}
        {dimension("已读测试", data => <ReadFiles data={data} kind="test_file"/>)}
        {otherReads && dimension("未分类的读取", data => <ReadFiles data={data}/>)}
        {dimension("追加指令", data => data.followUps.length ? <ol>
          {data.followUps.map(item => <li key={item.seq}>{item.text || "指令正文未记录"} <small>#{item.seq}</small></li>)}
        </ol> : <span className="rc-muted">无追加指令</span>)}
        {dimension("实际执行测试", data => data.tests.length ? data.tests.map(test =>
          <details key={test.seq}><summary>{test.node_id.split("::").at(-1)} <strong data-result={test.status}>{resultLabels[test.status]}</strong>
            {data.followUps.some(f => f.seq < test.seq) && <small> · 追问后</small>}
          </summary><code>{test.node_id}</code><TestReceipt test={test}/></details>
        ) : <span className="rc-muted">无测试执行回执</span>)}
        {hasFollowUps && dimension("追问后的结论", data => data.followUps.length
          ? <Answer data={data}/> : <span className="rc-muted">无追问</span>)}
        {dimension("耗时与用量", data => <div className="rc-metrics">
          <span>活动时长 <b>{data.duration == null ? "未知" : formatDuration(data.duration / 1000)}</b></span>
          <span>Token 总用量 <b>{data.tokens == null ? "未知" : number.format(data.tokens)}</b></span>
        </div>)}
        {dimension("运行详情", data => <details><summary>工作目录与选材</summary>
          <code>{data.workspace || "工作目录未记录"}</code>
          {data.files.length ? <ul>{data.files.map(path => <li key={path}>{path}</li>)}</ul> : <p>无文件选择记录</p>}
        </details>)}
        <tr><th scope="row">运行 ID</th>{sides.map(({run}) => <td key={run.run_id}><code>{run.run_id}</code></td>)}</tr>
      </tbody>
    </table>
  </>;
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
        {props.actions && <div className="rc-actions" role="group" aria-label="对照操作">{props.actions}</div>}
      </div>
      {right && (
        <label className="rc-picker">对照记录
          <select name="comparison-run" value={right.run_id} onChange={e => setChoice(e.target.value)} onKeyDown={e => e.stopPropagation()}>
            {options.map(r => (
              <option key={r.run_id} value={r.run_id}>
                {modeName(r.mode)} · {r.has_workspace_files && !authenticated ? "需登录" :
                  taskMatch(current, r) === "起始任务相同" ? "同题" : r.task || "任务未记录"} · {r.run_id}
              </option>
            ))}
          </select>
        </label>
      )}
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
