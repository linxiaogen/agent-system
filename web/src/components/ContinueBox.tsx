import { useState } from "react";

interface Props {
  onSend: (text: string) => Promise<void>;
}

/**
 * 「接着聊」输入框。
 *
 * 和底部的 Composer 是两件事：Composer 永远开一个**新 run**，
 * 这里是在**已有 run 的上下文**里追加一句话（同一个 thread，历史接着算）。
 * 只有 run 模式支持——fanout / team 是任务型的，没有对话上下文。
 */
export function ContinueBox({ onSend }: Props) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);

  return (
    <form
      className="flex items-center gap-2 border-t border-line bg-panel/30 px-5 py-2"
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
      <span className="shrink-0 text-[11px] text-dim/80">接着聊</span>
      <input
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="在这个 run 的上下文里说一句…"
        className="flex-1 rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] outline-none transition-colors placeholder:text-dim/60 focus:border-accent/60"
      />
      <button
        type="submit"
        disabled={sending}
        className="rounded-md border border-accent/40 bg-accent/15 px-3 py-1 text-[12px] text-accent transition-colors hover:bg-accent/25 disabled:opacity-50"
      >
        {sending ? "发送中…" : "发送"}
      </button>
    </form>
  );
}
