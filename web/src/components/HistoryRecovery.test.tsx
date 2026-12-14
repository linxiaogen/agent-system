import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { RunEvent } from "../types";
import { historyIndex, citations } from "../history";
import { HistorySummary, HistoryLink } from "./HistoryRecovery";

const ref = "【历史:123456abcdef】";
const hit = { message_id:"u1", turn:1, role:"user", start:1, end:3, excerpt:"林工", length:4, ref };
function rows(item = hit): RunEvent[] {
  return [
    {type:"run.started", data:{task:"💡林工。"}},
    {type:"run.continued", data:{text:"负责人？"}},
    {type:"tool.call", data:{name:"search_history",args:{query:"夜场"},call_id:"a"}},
    {type:"tool.result", data:{name:"search_history",call_id:"a",ok:true,output:JSON.stringify({hits:[item]})}},
    {type:"msg.completed",data:{text:"林工"+ref,tool_calls:[]}},
  ].map((e,i)=>({...e,run_id:"sample",ts:"",seq:i+1})) as RunEvent[];
}

describe("历史引用",()=>{
  it("按 Unicode 字符对照原文，区分命中与引用并定位前后请求",()=>{
    const index=historyIndex(rows());
    const [match]=citations(index,"林工"+ref,5);
    expect(match?.hit?.source.seq).toBe(1);
    const html=renderToStaticMarkup(<HistorySummary index={index} calls={[{seq:3},{seq:6}]} select={()=>{}}/>);
    for(const label of ["已搜索","已引用","恢复前","恢复后","林工"]) expect(html).toContain(label);
    expect(renderToStaticMarkup(<HistoryLink hit={match!.hit!}/>)).toContain("第 1 轮");
  });
  it("拒绝原文不一致、其他会话、未来或伪造的引用",()=>{
    const mixed=rows();
    mixed[3]!.run_id="other";
    for(const bad of [mixed,rows({...hit,start:0}),rows({...hit,excerpt:"张工"}),rows({...hit,turn:2})])
      expect(citations(historyIndex(bad),ref,5)[0]?.hit).toBeUndefined();
    expect(citations(historyIndex(rows()),ref,3)[0]?.hit).toBeUndefined();
    expect(citations(historyIndex(rows()),"【历史:不存在】",5)[0]?.hit).toBeUndefined();
  });
  it("不同关键词命中同一消息的同一段时，保留两次检索且只计一次引用",()=>{
    const events=rows();
    const more=rows().slice(2).map(e=>({...e,seq:e.seq+2}));
    const index=historyIndex([...events.slice(0,4),...more]);
    expect(index.records).toHaveLength(2);
    expect(citations(index,ref,7)[0]?.hit?.source.seq).toBe(1);
    expect(index.records.flatMap(r=>r.hits).filter(h=>h.cited)).toHaveLength(1);
  });
});
