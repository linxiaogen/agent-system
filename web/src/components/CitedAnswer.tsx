import { answerParts, executionForClaim, resultLabels } from "../evidence";
import type { Claim, EvidenceIndex } from "../evidence";
import { Markdown } from "./Markdown";

export interface CitationProps {
  index: EvidenceIndex;
  onEvidence: (claim: Claim) => void;
}

export function CitedAnswer({ text, at, index, onEvidence, flagMissing = false }: CitationProps & {
  text: string; at: number; flagMissing?: boolean;
}) {
  const parts = answerParts(text, at, index);
  return parts.map(({ text, claim }, i) => {
    if (!claim) return <div key={i}>
      <Markdown text={text}/>
      {flagMissing && parts.length === 1 && <small className="evidence-note">未关联证据</small>}
    </div>;
    return <div className="cited-line" key={i}>
      <Markdown text={claim.text}/>
      <div className="evidence-links">
        {claim.reads.map((read, j) => {
          const label = read.kind === "document" ? "资料原文" : read.kind === "source" ? "已读源码" : "已读测试";
          const range = read.start === read.end ? `L${read.start}` : `L${read.start}–${read.end}`;
          const location = `${read.path} · ${range}`;
          return <button type="button" key={j} title={location} aria-label={`${label} · ${location}`}
            onClick={() => onEvidence({ ...claim, reads: [read], targets: [], unmatched: [] })}>
            {label} <span>{range}</span>
          </button>;
        })}
        {claim.targets.map(target => {
          const execution = executionForClaim(index, target, at);
          const name = claim.targets.length > 1 ? `${target.split("::").at(-1)} · ` : "";
          if (!execution) return <span className="evidence-note" key={target} title={target}>
            {name}用例本次尚未运行
          </span>;
          const label = (execution.seq > at ? "后续实际运行" : "实际运行测试") + " · " + resultLabels[execution.status];
          return <button type="button" key={target} title={target} aria-label={label + " · " + target}
            onClick={() => onEvidence({ ...claim, targets: [target], reads: [], unmatched: [] })}>{name}{label}</button>;
        })}
        {claim.unmatched.map((marker, j) => <span className="evidence-unmatched" key={j}>
          未匹配的引用 <code>{marker}</code>
        </span>)}
      </div>
    </div>;
  });
}
