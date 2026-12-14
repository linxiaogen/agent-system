import type { RunEvent } from "./types";

export const marker = /【历史:[^】\n]{1,100}】/g;
type Source = { seq: number; text: string };
export type Hit = {
  ref: string; message_id: string; turn: number; role: "user" | "assistant";
  start: number; end: number; length: number; excerpt: string;
  source: Source; result: number; cited: boolean;
};
export type Recovery = {
  seq: number; name: string; ok: boolean; query: string; output: string; hits: Hit[];
  turn: number;
};
export type HistoryIndex = { records: Recovery[]; starts: number[] };

function proof(raw: unknown, sources: Map<string,Source>, seq: number, turn: number): Hit | null {
  if (!raw || typeof raw !== "object") return null;
  const h = raw as Hit;
  const origin = sources.get(h.message_id);
  if (!origin || typeof origin.text !== "string" || origin.seq >= seq || !Number.isInteger(h.turn) || h.turn < 1 || h.turn >= turn ||
      !["user","assistant"].includes(h.role) || h.message_id !== h.role[0] + String(h.turn) ||
      typeof h.ref !== "string" || !/^【历史:[a-f0-9]{12}】$/.test(h.ref) ||
      !Number.isInteger(h.start) || !Number.isInteger(h.end) || h.start < 0 || h.end <= h.start) return null;
  // Python offsets count Unicode code points, not JS UTF-16 units.
  const chars = Array.from(origin.text);
  if (chars.length !== h.length || h.end > chars.length || chars.slice(h.start,h.end).join("") !== h.excerpt) return null;
  return {...h, source:origin, result:seq, cited:false};
}

export function citations(index: HistoryIndex, text: string, at: number) {
  const turn = index.starts.filter(seq => seq < at).length;
  return [...new Set(text.match(marker) ?? [])].map(ref => {
    const hits = index.records.filter(r => r.seq < at && r.turn === turn).flatMap(r => r.hits).filter(h => h.ref === ref);
    const first = hits[0];
    // 并行检索不同关键词可能返回完全相同的片段。标记只指向原文，不代表独立证据。
    const unique = first && hits.every(h => h.source.seq === first.source.seq &&
      h.start === first.start && h.end === first.end && h.excerpt === first.excerpt);
    return {ref, hit: unique ? first : undefined};
  });
}

export function historyIndex(events: RunEvent[]): HistoryIndex {
  const index: HistoryIndex = {records:[],starts:[]};
  const sources = new Map<string,Source>();
  const pending = new Map<string,{name:string;query:string}>();
  const run = events.find(e => e.type === "run.started")?.run_id;
  let streaming: number | undefined;
  for (const e of events) {
    if (!run || e.run_id !== run) continue;
    if (e.type === "run.started" || e.type === "run.continued") {
      streaming=undefined;
      pending.clear();
      const n=index.starts.push(e.seq);
      sources.set("u"+n,{seq:e.seq,text:e.type==="run.started" ? e.data.task : e.data.text});
    } else if (e.type === "msg.delta") {
      streaming ??= e.seq;
    } else if (e.type === "msg.completed") {
      const seq=streaming??e.seq;
      streaming=undefined;
      if (e.data.tool_calls?.length || !e.data.text) continue;
      sources.set("a"+index.starts.length,{seq,text:e.data.text});
      for (const {hit} of citations(index,e.data.text,e.seq)) if (hit) hit.cited=true;
    } else if (e.type === "tool.call" && e.data.call_id &&
        ["search_history","read_history","recall_tool_result"].includes(e.data.name)) {
      pending.set(e.data.call_id,{name:e.data.name,query:String(e.data.args?.query || e.data.args?.message_id || e.data.args?.call_id || "")});
    } else if (e.type === "tool.result" && e.data.call_id) {
      const request = pending.get(e.data.call_id);
      if (!request || request.name !== e.data.name) continue;
      pending.delete(e.data.call_id);
      const {ok,output}=e.data;
      const turn=index.starts.length;
      const hits: Hit[]=[];
      if (ok && request.name !== "recall_tool_result") {
        try {
          const entries: unknown = JSON.parse(output).hits;
          if (Array.isArray(entries)) for (const raw of entries) {
            const match = proof(raw,sources,e.seq,turn);
            if (match) hits.push(match);
          }
        } catch { /* 无法解析的旧回执只能查看原始输出 */ }
      }
      index.records.push({...request,seq:e.seq,turn,ok,output,hits});
    }
  }
  return index;
}
