import { useEffect, useRef } from "react";
import { DiffView } from "../components/DiffView";
import { Markdown } from "../components/Markdown";
import recording from "./context-trials.json";
import "./context-comparison.css";

const runs = recording.runs;
type Run = (typeof runs)[number];
const number = new Intl.NumberFormat("zh-CN");
const measurement = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 4});
const observed = (value: number | boolean) => typeof value === "number" ? measurement.format(value) : String(value);
const groupName = (label: string) => label.startsWith("A") ? "完整历史" : "开启压缩";
const totalInput = (run: Run) => run.turns.reduce((sum, t) => sum + t.input, 0);
const passed = (run: Run) => run.checks.filter(c => c.ok).length;

function url(label?: string) {
  const params = new URLSearchParams(location.search);
  params.set("panel", "context");
  if (label) params.set("contextReplay", label);
  else params.delete("contextReplay");
  return `?${params}${label ? "" : "#context-comparison"}`;
}

export default function ContextComparison() {
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (location.hash === "#context-comparison") section.current?.scrollIntoView();
  }, []);
  const groups = ["A", "B"].map(letter => runs.filter(r => r.label.startsWith(letter)));
  const [full = 0, compact = 0] = groups.map(group => group.reduce((sum, r) => sum + totalInput(r), 0));
  return <section ref={section} id="context-comparison" className="ctx-comparison" aria-labelledby="ctx-title">
    <h3 id="ctx-title">上下文压缩实测</h3>
    <p>同一份打砖块历史，两种策略各运行两次。压缩组累计输入减少 <strong>{((1 - compact / full) * 100).toFixed(1)}%</strong>。</p>
    <table><thead><tr><th scope="col">输入策略</th><th scope="col">累计输入 token</th><th scope="col">实测回放</th></tr></thead>
      <tbody>{groups.map(group => <tr key={group[0]!.label}>
        <th scope="row">{groupName(group[0]!.label)}</th>
        <td>{number.format(group.reduce((sum, r) => sum + totalInput(r), 0))}</td>
        <td><div className="ctx-links">{group.map(r => <a key={r.label} href={url(r.label)}
          aria-label={`${r.label} ${groupName(r.label)}回放`}>{r.label}</a>)}</div></td>
      </tr>)}</tbody>
    </table>
    <p className="ctx-note">每次独立验收均通过 11 项。两次压缩运行各回读一次日志，平均耗时更长。</p>
  </section>;
}

export function ContextReplay({label}: {label: string}) {
  const run = runs.find(r => r.label === label);
  const heading = run ? `${run.label} · ${groupName(run.label)}` : "找不到这次回放";
  useEffect(() => { document.title = `${heading} · Agent Studio`; }, [heading]);
  return <main className="studio-shell ctx-replay">
    <div className="ctx-reader">
      <nav aria-label="回放导航"><a href={url()}>返回上下文对照</a></nav>
      <h1>{heading}</h1>
      {run && <>
        <p className="ctx-meta">{run.model} · {run.seconds} 秒 · 回读 {run.recalls} 次</p>
        <section><h2>实验任务</h2><p><strong>共同起点</strong>　{recording.initial}</p>
          <p><strong>本轮追加</strong>　{recording.task}</p></section>
        <section><h2>模型调用</h2>
          <p>全程输入 <strong>{number.format(totalInput(run))}</strong> token，输出 <strong>{number.format(run.turns.reduce((sum, t) => sum + t.output, 0))}</strong> token。</p>
          <p>首轮收到的碰撞日志为 {number.format(run.trace_length)} 字符，首行为</p>
          <blockquote>{run.trace_header}</blockquote>
          <div className="ctx-turns">{run.turns.map(turn =>
            <details key={turn.step}><summary>
              第 {turn.step} 轮 · {turn.tools.map(tool => tool.name).join("、") || "终答"}
              <small>实报输入 {number.format(turn.input)} · 输出 {number.format(turn.output)}</small>
            </summary>
              <p>估算输入 {number.format(turn.before)} → {number.format(turn.after)} token。平台缓存读取 {turn.cache == null ? "未报告" : `${number.format(turn.cache)} token`}。</p>
              {turn.tools.map((tool, i) => <div key={i} className="ctx-call">
                <h3>{tool.name} 调用参数</h3><pre>{JSON.stringify(tool.args, null, 2)}</pre>
                <h3>下一轮模型收到的结果</h3><pre>{tool.output ?? "没有后续请求记录。"}</pre>
              </div>)}
              {!turn.tools.length && <a href="#ctx-answer">查看模型原答</a>}
            </details>)}</div>
        </section>
        <details className="ctx-evidence"><summary>独立验收 · {passed(run)}/{run.checks.length} 项通过</summary>
          <table><thead><tr><th>项目</th><th>预期</th><th>实测</th><th>结果</th></tr></thead>
            <tbody>{run.checks.map(c => <tr key={c.id}><th scope="row">{c.id}</th>
              <td title={String(c.expected)}>{observed(c.expected)}</td><td title={String(c.actual)}>{observed(c.actual)}</td><td>{c.ok ? "通过" : "失败"}</td>
            </tr>)}</tbody></table>
        </details>
        <details className="ctx-evidence"><summary>查看最终代码差异</summary><div className="studio-diff"><DiffView diff={run.diff}/></div></details>
        <section id="ctx-answer"><h2>模型最终原答</h2><Markdown text={run.answer}/></section>
      </>}
    </div>
  </main>;
}
