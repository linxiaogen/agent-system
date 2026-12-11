import { useEffect, useState } from "react";
import { api, request } from "../api";
import type { Check, CollisionCase, Recording } from "./recording";

type Run = {version: string; checks: Check[]};
type Trial = {problem: CollisionCase; runs: Run[]};
type Props = {packet: Recording; version: string; onDispatch?: () => void; onDiff: (version: string) => void};

export default function ChallengePanel({packet, version, onDispatch, onDiff}: Props) {
  const challenge = packet.challenge;
  const url = `/api/studio/runs/${encodeURIComponent(packet.id)}/regressions`;
  const versions = Object.keys(packet.versions);
  const latest = packet.steps.filter(s => s.kind === "workspace.version").at(-1)?.version ?? version;
  const [library, setLibrary] = useState<CollisionCase[]>([]);
  const [sequence, setSequence] = useState(challenge?.problem?.sequence ?? "");
  const [trial, setTrial] = useState<Trial | null>(null);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [focus, setFocus] = useState<number | null>(null);
  const [compared, setCompared] = useState(false);
  const saved = library.find(c => c.sequence === sequence);
  const rules = Object.values(packet.rule_docs ?? {})[0]?.split(/(?=^## )/m)
    .filter(section => /^## 1\.[12]\s/.test(section)).join("").trim();
  const selecting = Boolean(challenge && packet.question && packet.status === "paused");

  useEffect(() => {
    let active = true;
    request<CollisionCase[]>(url).then(items => {if (active) setLibrary(items);})
      .catch(e => {if (active) setError(String(e));});
    return () => {active = false;};
  }, [url]);
  useEffect(() => {setTrial(null); setFocus(null);}, [version]);

  function change(value: string) {
    setSequence(value); setTrial(null); setError(""); setFocus(null);
  }
  async function perform(action: () => Promise<void>) {
    setBusy(true); setError("");
    try {await action();} catch(e) {setError(String(e));} finally {setBusy(false);}
  }
  async function run(which: string[], spec = saved) {
    const data = await request<Trial>(url + "/trial", {method:"POST", body:JSON.stringify({
      ...(spec?.id ? {case_id: spec.id} : {sequence}), versions: which,
    })});
    setSequence(data.problem.sequence); setTrial(data); setName(data.problem.name); setFocus(null);
    setCompared(which.length === 2);
  }
  async function save() {
    const item = await request<CollisionCase>(url, {method:"POST", body:JSON.stringify({sequence, name:name.trim()})});
    setLibrary(old => [...old.filter(c => c.id !== item.id), item]);
    setTrial(old => old && {...old, problem:item});
  }
  const evidence = trial?.runs ?? [];
  const failed = evidence.some(r => r.checks.some(c => !c.ok));
  const versionLabel = (id: string) => `v${versions.indexOf(id)} · ${id.slice(0,7)}`;
  return <section className="collision-panel" aria-label={challenge ? "碰撞挑战" : "回归用例"}>
    {challenge && <><h3>重复计分挑战</h3>
      <p className="collision-hint">点砖块编排同一局的碰撞顺序，每次试跑都从 0 分开始。</p>
      <fieldset disabled={busy}><legend className="sr-only">编排碰撞顺序</legend>
        <button onClick={() => change(sequence+"A")} disabled={sequence.length >= 16}>砖 A</button>
        <button onClick={() => change(sequence+"B")} disabled={sequence.length >= 16}>砖 B</button>
        <button disabled={!sequence} onClick={() => change(sequence.slice(0,-1))}>撤销上一步</button>
        <button disabled={!sequence} onClick={() => change("")}>清空</button>
      </fieldset>
      <p className="collision-sequence" aria-live="polite">{[...sequence].join(" → ") || "等待选择砖块"}</p>
      {rules && <details><summary>计分依据 · 手册 1.1、1.2</summary>
        <pre>{rules}</pre></details>}
    </>}
    {(library.length > 0 || !challenge) && <label className="collision-library">已保存的回归用例
      <select aria-label="已保存的回归用例" disabled={busy || !library.length} value={saved?.id ?? ""}
        onChange={e => {const c = library.find(item => item.id === e.target.value); if(c) change(c.sequence);}}>
        <option value="">{library.length ? "选择用例…" : "当前项目暂无用例"}</option>
        {library.map(c => <option key={c.id} value={c.id!}>{c.name}</option>)}</select></label>}
    <div className="collision-actions">
      <button disabled={busy || !sequence} onClick={() => perform(() => run([version]))}>
        {saved ? "运行已保存用例" : "试跑题目"}</button>
      {(versions.length > 1 || (packet.status === "finished" && packet.dispatch?.status === "approved")) &&
        <button disabled={busy || !sequence} onClick={() => perform(() => run([versions[0]!, latest]))}>对比修复前后</button>}
    </div>
    {trial && <div className="collision-result">
      <p role="status">{compared && evidence.length === 1 && "修复前后为同一版本 · "}
        {evidence.map(r => `${versionLabel(r.version)} ${r.checks.every(c => c.ok) ? "通过" : "未通过"}`).join(" ／ ")}</p>
      <table><caption className="sr-only">每一步的预期分和版本实测分</caption><thead><tr>
        <th scope="col">碰撞</th><th scope="col">预期</th>{evidence.map(r =>
          <th scope="col" key={r.version}>v{versions.indexOf(r.version)} 实测</th>)}</tr></thead>
        <tbody>{[...trial.problem.sequence].map((brick,i) => <tr key={i} data-focused={focus === i}>
          <th scope="row"><button aria-pressed={focus === i} onClick={() => setFocus(i)}>第 {i+1} 步 · 砖 {brick}</button></th>
          <td>{trial.problem.expected[i]}</td>{evidence.map(r => <td key={r.version} data-pass={r.checks[i]!.ok}>
            {String(r.checks[i]!.actual ?? "执行失败")} · {r.checks[i]!.ok ? "通过" : "失败"}</td>)}</tr>)}</tbody></table>
      {focus !== null && <p>第 {focus+1} 步预期 {trial.problem.expected[focus]} 分，实测
        {evidence.map(r => String(r.checks[focus]?.actual ?? "执行失败")).join(" → ")}。</p>}
      {evidence.length > 1 && <button onClick={() => onDiff(evidence[1]!.version)}>查看修改差异</button>}
      {!saved ? <form onSubmit={e => {e.preventDefault(); void perform(save);}}>
        <label>用例名称<input value={name} maxLength={80} name="caseName" autoComplete="off"
          onChange={e => setName(e.target.value)}/></label>
        <button disabled={busy || !name.trim()}>保存为回归用例</button></form>
        : <small>已保存 · 用例 <code title={saved.id!}>{saved.id?.slice(0,8)}</code></small>}
      {selecting && failed && <button className="collision-handoff" disabled={busy}
        onClick={() => perform(async () => {await api.resume(packet.id, {answer:sequence}); onDispatch?.();})}>交给 Agent 修复</button>}
    </div>}
    {challenge?.conclusion && <details><summary>worker 的结论</summary><p>{challenge.conclusion}</p></details>}
    {error && <p className="studio-error" role="alert">{error}</p>}
  </section>;
}
