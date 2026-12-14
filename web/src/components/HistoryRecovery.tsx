import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { HistoryIndex, Hit, Recovery } from "../history";
import "./history-recovery.css";

type Jump = (seq: number) => void;

function Original({hit,close,jump}: {hit:Hit;close:()=>void;jump?:Jump}) {
  const dialog=useRef<HTMLDialogElement>(null);
  const mark=useRef<HTMLElement>(null);
  const [full,setFull]=useState(false);
  const chars=Array.from(hit.source.text);
  useEffect(()=>{
    const el=dialog.current!;
    el.showModal();
    return ()=>el.close();
  },[]);
  useEffect(()=>{mark.current?.scrollIntoView({block:"center"});},[full]);
  return createPortal(<dialog ref={dialog} aria-label="历史对话原文" className="history-reader"
    onCancel={close} onClick={e=>{if(e.target===dialog.current) close();}}>
    <section>
      <header><strong>历史对话原文</strong><button type="button" onClick={close} aria-label="关闭">×</button></header>
      <p>第 {hit.turn} 轮 · {hit.role === "user" ? "用户消息" : "助手回答"} · 第 {hit.start+1}–{hit.end} 字符</p>
      <small>高亮部分是工具返回的片段。{hit.role==="assistant" && "历史回答不能代替执行回执。"}</small>
      <pre>{full && chars.slice(0,hit.start).join("")}<mark ref={mark}>{hit.excerpt}</mark>{full && chars.slice(hit.end).join("")}</pre>
      <footer>{chars.length>hit.end-hit.start && <button type="button" onClick={()=>setFull(!full)}>
        {full?"仅看片段":"查看完整消息"}</button>}
        {jump && <button type="button" onClick={()=>{close();jump(hit.source.seq);}}>定位到时间线 ↗</button>}
      </footer>
    </section>
  </dialog>,document.body);
}

export function HistoryLink({hit,jump}: {hit:Hit;jump?:Jump}) {
  const [open,setOpen]=useState(false);
  return <><button className="history-link" type="button" onClick={()=>setOpen(true)}>
    第 {hit.turn} 轮 · {hit.role==="user"?"用户原文":"助手回答"} ↗</button>
    {open && <Original hit={hit} jump={jump} close={()=>setOpen(false)}/>}</>;
}

export function HistoryRecord({record,jump}: {record:Recovery;jump?:Jump}) {
  const search=record.name==="search_history";
  const tool=record.name==="recall_tool_result";
  const title=search?"检索历史对话":tool?"回读工具结果":"读取历史原文";
  return <div className="history-record">
    <div className="history-line"><strong>{title}</strong> <span>{record.query}</span>
      <small>{!record.ok?"未完成":tool?"已回读":search?"已搜索 · "+record.hits.length+" 条可核对":"已读取"}</small></div>
    {record.hits.map(h=><div className="history-row" key={h.ref}>
      <HistoryLink hit={h} jump={jump}/>{h.cited && <em>已引用</em>}
      <p>{h.excerpt}</p>
    </div>)}
    {!record.ok && <p>{record.output}</p>}
    {record.ok && <details><summary>查看工具回执</summary><pre>{record.output}</pre></details>}
  </div>;
}

export function HistorySummary({index,calls,select,jump}: {
  index:HistoryIndex;calls:{seq:number}[];select:Jump;jump?:Jump;
}) {
  if (!index.records.length) return null;
  const hits=index.records.flatMap(r=>r.hits);
  const chars=hits.reduce((n,h)=>n+h.end-h.start,0);
  const encoder=new TextEncoder();
  const estimate=index.records.reduce((n,r)=>r.ok ? n+4+Math.ceil(encoder.encode(r.output).length/3) : n,0);
  return <details className="history-summary">
    <summary>历史恢复 · 检索 {index.records.filter(r=>r.name==="search_history").length} 次
      {" · "}回读 {index.records.filter(r=>r.name!=="search_history" && r.ok).length} 次
      {" · "}已引用 {hits.filter(h=>h.cited).length} 条 · 对话片段 {chars} 字符</summary>
    <p className="history-cost">工具返回内容约 {estimate.toLocaleString()} token，含重复命中和引用信息。实际模型用量以请求回执为准。</p>
    {index.records.map(record=>{
      const before=calls.filter(c=>c.seq<record.seq && c.seq>index.starts[record.turn-1]!).at(-1);
      const after=calls.find(c=>c.seq>record.seq && c.seq<(index.starts[record.turn]??Infinity));
      return <div key={record.seq}>
        <HistoryRecord record={record} jump={jump}/>
        <div className="history-switch">
          {before && <button type="button" onClick={()=>select(before.seq)}>恢复前 · #{before.seq}</button>}
          {after && <button type="button" onClick={()=>select(after.seq)}>恢复后 · #{after.seq}</button>}
        </div>
      </div>;
    })}
  </details>;
}
