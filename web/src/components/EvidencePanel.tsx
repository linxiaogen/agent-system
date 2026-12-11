import { useLayoutEffect, useRef } from "react";
import { executionForClaim, resultLabels } from "../evidence";
import type { Claim, EvidenceIndex } from "../evidence";
import { Markdown } from "./Markdown";

export function EvidencePanel({
  claim,
  index,
  close,
  jump,
}: {
  claim: Claim;
  index: EvidenceIndex;
  close: () => void;
  jump: (seq: number) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = dialog.current!;
    const trigger = document.activeElement;
    el.showModal();
    return () => {
      el.close();
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({preventScroll: true});
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      className="work-proof"
      aria-labelledby="proof-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
    >
      <header>
        <h2 id="proof-title">结论依据</h2>
        <button onClick={close}>关闭</button>
      </header>
      <Markdown text={claim.text} />
      {claim.reads.map((r, i) => (
        <section key={i}>
          <h3>{r.kind === "document" ? "资料原文" : r.kind === "test_file" ? "已读测试" : "已读源码"}</h3>
          {r.worker !== undefined && <small>{r.round ? `第 ${r.round} 轮 · ` : ""}Worker {r.worker + 1}</small>}
          <code>
            {r.path} · L{r.start}–{r.end}
          </code>
          <small>
            {r.version && `读取版本 ${r.version.slice(0, 8)}`}
            {r.truncated && " · 工具返回的内容已截断"}
          </small>
          <pre className="work-source">
            {r.excerpt.split(/\r?\n/).map((line, n) => (
              <span className="work-source-line" key={n}>
                <span className="line-number">{r.start + n}</span>{" "}
                <code>{line}{"\n"}</code>
              </span>
            ))}
          </pre>
          <button onClick={() => jump(r.seq)}>定位{r.kind === "document" ? "检索" : "读取"}事件 #{r.seq}</button>
        </section>
      ))}
      {claim.targets.map((target) => {
        const t = executionForClaim(index, target, claim.at);
        return (
          <section key={target}>
            <h3>
              {t ? (t.seq > claim.at ? "结论之后实际运行" : "实际运行测试") + " · " + resultLabels[t.status] : "本次尚未运行"}
            </h3>
            <code>
              {target.split("::")[0]}
              <wbr />
              ::{target.split("::").slice(1).join("::")}
            </code>
            {t && (
              <>
                <small>退出码 {t.exit_code ?? "无"}</small>
                <small>执行命令</small>
                <pre className="work-command">
                  {t.command
                    .map((a) => (/\s/.test(a) ? JSON.stringify(a) : a))
                    .join(" ")}
                </pre>
                <small>运行输出</small>
                <pre>{t.output}</pre>
                <button onClick={() => jump(t.seq)}>
                  定位测试事件 #{t.seq}
                </button>
              </>
            )}
          </section>
        );
      })}
      {!claim.reads.length && !claim.targets.length && (
        <p>这条结论没有已核对的引用。</p>
      )}
    </dialog>
  );
}
