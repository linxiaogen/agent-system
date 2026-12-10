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
 * 和"发起新 run"共用同一个位置，同一时刻只显示一个；布局也刻意保持一致
 * （两行 textarea + 一行控制条），切换时不会有"缩水"感。
 * 区别只在语义：这里是同一个 thread 里接着聊。
 */
export function ContinueBox({ runId, onSend, onExit }: Props) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);

  const submit = async () => {
    if (!text.trim() || sending) return;
    setSending(true);
    try {
      await onSend(text.trim());
      setText("");
    } finally {
      setSending(false);
    }
  };

  return (
    <form
      className="space-y-2 border-t border-line bg-panel/30 px-5 py-3"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          // Enter 发送、Shift+Enter 换行——聊天窗口的直觉
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            void submit();
          }
        }}
        rows={2}
        placeholder="在这个 run 的上下文里接着说…（Enter 发送，Shift+Enter 换行）"
        className="w-full resize-y rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] leading-relaxed outline-none transition-colors placeholder:text-dim/60 focus:border-accent/60"
      />

      <div className="flex items-center gap-2">
        <span className="rounded border border-accent/30 bg-accent/10 px-1.5 py-0.5 text-[10.5px] text-accent">
          接着聊
        </span>
        <span className="min-w-0 truncate font-mono text-[10.5px] text-dim/60">{runId}</span>

        <button
          type="button"
          onClick={onExit}
          title="结束这个对话，回到发起新任务"
          className="ml-auto shrink-0 rounded-md border border-line px-2 py-1 text-[11.5px] text-dim transition-colors hover:border-dim/40 hover:text-text"
        >
          ✕ 新对话
        </button>

        <button
          type="submit"
          disabled={sending}
          className="shrink-0 rounded-md bg-accent px-4 py-1.5 text-[12.5px] font-medium text-on-accent shadow-[0_0_18px_color-mix(in_srgb,var(--color-accent)_28%,transparent)] transition-all hover:brightness-110 disabled:opacity-50"
        >
          {sending ? "发送中…" : "发送"}
        </button>
      </div>
    </form>
  );
}
