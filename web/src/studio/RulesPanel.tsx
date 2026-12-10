import { useEffect, useRef, useState } from "react";
import examples from "./rule-examples.json";
import { stepKey } from "./recording";
import type { Recording, RuleAnswer, RuleHit, RuleSearch, Step } from "./recording";

type Result = {search: RuleSearch; answer?: RuleAnswer; docs: Record<string,string>; error?: string};
type Passage = {hit: RuleHit; revision: string; source?: string};
const prompts = ["同砖连续碰撞", "两块不同的砖", "穿透球加成"];
const samples: Result[] = examples.examples.map(item => ({...item, docs: examples.docs}));

function Original({passage, close}: {passage: Passage; close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [verified, setVerified] = useState<boolean | null>(null);
  const {hit, source, revision} = passage;
  const lines = source?.split("\n") ?? [];
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    let active = true;
    async function validate() {
      if (!source || !crypto.subtle || !Number.isInteger(hit.start) || !Number.isInteger(hit.end) ||
          hit.start < 1 || hit.start > hit.end || hit.end > source.split("\n").length ||
          source.split("\n").slice(hit.start-1, hit.end).join("\n") !== hit.quote) return false;
      const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(source)));
      return [...hash].map(n => n.toString(16).padStart(2,"0")).join("") === revision;
    }
    void validate().then(ok => {if (active) setVerified(ok);}).catch(() => {if (active) setVerified(false);});
    return () => {active = false; el.close();};
  }, [hit, source, revision]);
  useEffect(() => {if (verified) dialog.current?.querySelector("mark")?.scrollIntoView({block:"nearest"});}, [verified]);
  function dismiss() {
    dialog.current?.close();
    close();
  }
  return <dialog ref={dialog} className="rule-drawer" aria-labelledby="rule-doc-title" onCancel={e => {e.preventDefault();dismiss();}}>
    <header><div><h2 id="rule-doc-title">打砖块规则手册</h2>
      <p>rules.md · <code title={revision}>{revision.slice(0,8)}</code> · 第 {hit.start}–{hit.end} 行</p>
    </div><button type="button" autoFocus onClick={dismiss}>关闭</button></header>
    {verified === true ? <div className="rule-source" tabIndex={0} aria-label="完整规则原文">{lines.map((line,i) => {
      const inside = i+1 >= hit.start && i+1 <= hit.end;
      return <div key={i} className={inside ? "rule-highlight" : ""}><small aria-hidden="true">{i+1}</small>
        {inside ? <mark>{line}</mark> : <span>{line}</span>}</div>;
    })}</div> : <p className="rule-notice">{verified === null ? "正在核对原文版本…" : "此版本原文不可用，请按上方版本和行号核对。"}</p>}
  </dialog>;
}

export default function RulesPanel({packet, step, live, onAnswered}: {
  packet: Recording; step: Step; live: string | null; onAnswered: (id: string, focus: boolean) => Promise<void>;
}) {
  const [demo,setDemo] = useState<Result>(samples[0]!);
  const [trialStep,setTrialStep] = useState<string | null>(null);
  const [question,setQuestion] = useState("");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [passage,setPassage] = useState<Passage | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const active = useRef(true);
  useEffect(() => {active.current = true; return () => {active.current = false;};}, []);
  const docs = packet.rule_docs ?? {};
  const hasRecord = packet.steps.some(s => s.search);
  const visible = packet.steps.slice(0,packet.steps.indexOf(step)+1);
  const latest = visible.filter(s => s.version === step.version && s.query_id).at(-1);
  const retrieved = latest && visible.find(s => s.search?.query_id === latest.query_id);
  const answered = latest && visible.find(s => s.kind === "rules.answered" && s.query_id === latest.query_id);
  const recorded = retrieved?.search && {search:retrieved.search, answer:answered?.answer, docs, error:answered?.error};
  const preview = !live && (!hasRecord || trialStep === stepKey(step));
  const result = preview ? demo : recorded;
  const checks = visible.filter(s => s.version === step.version && s.kind === "verification.finished"
    && s.seq <= (retrieved?.anchor_seq ?? step.seq)).at(-1)?.checks;
  const used = new Set(result?.answer?.citations);
  const cited = result?.search.hits.filter(hit => used.has(hit.id)) ?? [];
  const observations = checks?.filter(c => cited.some(h => h.check_id === c.id));
  function open(hit: RuleHit, button: HTMLButtonElement) {
    opener.current = button;
    if (result) setPassage({hit, revision:result.search.revision, source:result.docs[result.search.revision]});
  }
  async function submit() {
    const text = question.trim();
    if (!text || busy) return;
    setBusy(true); setError("");
    try {
      if (live) {
        const res = await fetch(`/api/studio/runs/${encodeURIComponent(live)}/questions`, {
          method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({question:text,step:step.anchor_seq ?? step.seq})});
        if (!res.ok) throw new Error((await res.json()).detail ?? "规则问答请求失败");
        const {query_id} = await res.json();
        await onAnswered(query_id, active.current);
      } else {
        const res = await fetch(`/api/studio/rules/search?q=${encodeURIComponent(text)}`);
        if (!res.ok) throw new Error("规则检索暂不可用，可继续查看示例问题。");
        const data: Result = await res.json();
        if (active.current) setDemo(data);
      }
      if (active.current) setQuestion("");
    } catch(e) {if (active.current) setError(e instanceof Error ? e.message : "请求失败");}
    finally {if (active.current) setBusy(false);}
  }
  return <div className="rule-panel">
    {!live && hasRecord && <div className="rule-presets"><button onClick={() => setTrialStep(preview ? null : stepKey(step))}>
      {preview ? "返回录制证据" : "独立试查规则"}</button></div>}
    {preview && <><p className="rule-note">独立试查使用当前手册。三个示例的引用由人工选定，也可输入问题检索原文。</p>
      <div className="rule-presets" aria-label="规则示例">{samples.map((s,i) =>
        <button key={s.search.query_id} disabled={busy} aria-pressed={result?.search.query_id === s.search.query_id}
          onClick={() => {setDemo(s);setError("");}}>{prompts[i]}</button>)}</div></>}
    {(preview || (live && Object.keys(docs).length > 0)) && <form className="rule-form" onSubmit={e => {e.preventDefault();void submit();}}>
      <input aria-label="规则问题" maxLength={500} value={question} onChange={e => setQuestion(e.target.value)}
        placeholder={live ? "针对所选版本提问…" : "输入问题查找条款…"}/>
      <button disabled={busy || !question.trim()}>{busy ? "查询中…" : live ? "问 Agent" : "检索"}</button>
    </form>}
    {error && <p role="alert" className="studio-error">{error}</p>}
    {result ? <section className="rule-result" aria-label="规则依据">
      <h3>{result.search.question}</h3>
      {!preview && answered?.model && <p className="rule-note">问答模型 · {answered.model}
        {answered.usage && <> · 输入 {answered.usage.input_tokens} / 输出 {answered.usage.output_tokens} token</>}</p>}
      {result.error ? <p role="alert">{result.error}</p> : result.answer ? <>
        {cited.map(hit => <p key={hit.id} className="rule-claim">{hit.quote.split("\n").slice(1).join("")}
          <button className="rule-cite" aria-haspopup="dialog" onClick={e => open(hit,e.currentTarget)}>§ {hit.id} 原文</button></p>)}
        {!cited.length && <p>当前规则中没有检索到足以回答这个问题的依据。</p>}
        {result.answer.partial && <p>以上条款仅覆盖部分问题，其余部分缺少规则依据。</p>}
      </> : <p className="rule-note">{!result.search.hits.length ? "没有找到足以回答这个问题的规则。" :
        preview ? "本次全文检索的匹配结果" : "这是检索步骤，以下为当时返回的条款。"}</p>}
      {cited.length > 0 && <div className="rule-observations">
        <strong>所选版本的验收 · <code>{step.version.slice(0,7)}</code></strong>
        {observations?.length ? observations.map(c => <div key={c.id}>{c.title} · {c.ok ? "通过" : "失败"}
          {typeof c.expected === "number" && <> · 预期 {c.expected}，实测 {String(c.actual ?? "执行失败")}</>}</div>)
          : <div>此步骤尚无对应验收结果。</div>}
      </div>}
      <h4>检索命中（{result.search.hits.length}）</h4>
      {result.search.hits.map(hit => <button key={hit.id} className="rule-hit" aria-haspopup="dialog" onClick={e => open(hit,e.currentTarget)}>
        <span><b>§ {hit.id}　{hit.title}</b><small>rules.md · 第 {hit.start}–{hit.end} 行{result.answer && (used.has(hit.id) ? " · 已引用" : " · 未引用")}</small></span>
        <span>查看原文 ↗</span></button>)}
    </section> : <p className="rule-note">{Object.keys(docs).length ? "当前步骤尚未记录规则检索。" : "本次运行未记录规则快照。"}</p>}
    {passage && <Original passage={passage} close={() => {setPassage(null);opener.current?.focus();}}/>}
  </div>;
}
