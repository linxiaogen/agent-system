import { useState } from "react";

interface Props {
  runId: string;
  onSend: (text: string) => Promise<void>;
  /** 退出"接着聊"，回到发起新 run */
  onExit: () => void;
}

/**
 * 底部的对话输入框。
 *
 * 和"发起新 run"共用同一个位置，同一时刻只显示一个：
 * 选中已结束的 run 时它是"接着聊"（同一个 thread，历史接着算），
 * 否则是新建任务的 Composer。这样底部永远只有一个输入框。
 */
export function ContinueBox({ runId, onSend, onExit }: Props) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);

  return (
    <form
      className="flex items-center gap-2 border-t border-line bg-panel/30 px-5 py-3"
      onSubmit={async (event) => {
        event.preventDefault();
        if (!text.trim() || sending) return;
        setSending(true);
        try {
          await onSend(text.trim());
          setText("");
        } finally {
          setSending(false);
        }
      }}
    >
      <span className="shrink-0 rounded border border-accent/30 bg-accent/10 px-1.5 py-0.5 text-[10.5px] text-accent">
        接着聊
      </span>
      <span className="shrink-0 font-mono text-[10.5px] text-dim/60">{runId.slice(-6)}</span>

      <input
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="在这个 run 的上下文里说一句…"
        className="flex-1 rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] outline-none transition-colors placeholder:text-dim/60 focus:border-accent/60"
      />

      <button
        type="submit"
        disabled={sending}
        className="rounded-md bg-accent px-4 py-1.5 text-[12.5px] font-medium text-[#08111d] transition-all hover:brightness-110 disabled:opacity-50"
      >
        {sending ? "发送中…" : "发送"}
      </button>

      <button
        type="button"
        onClick={onExit}
        title="结束这个对话，回到发起新任务"
        className="rounded-md border border-line px-2 py-1 text-[11.5px] text-dim transition-colors hover:border-dim/40 hover:text-text"
      >
        ✕
      </button>
    </form>
  );
}
