import { useState } from "react";

interface Props {
  question: string;
  canAct: boolean;
  onAnswer: (text: string) => void;
}

/** ask_user 的中断卡片：必须回一句话才能继续 */
export function AskCard({ question, canAct, onAnswer }: Props) {
  const [text, setText] = useState("");
  const [sent, setSent] = useState(false);

  return (
    <div className="rounded-lg border border-accent/50 bg-panel2">
      <div className="flex items-center gap-2 border-b border-line px-3 py-1.5">
        <span className="text-accent">?</span>
        <span className="text-[12.5px] text-accent">agent 在等你回答</span>
      </div>
      <div className="space-y-2 px-3 py-2">
        <div className="text-[13px]">{question}</div>
        {sent ? (
          <span className="text-[12px] text-ok">✓ 已提交</span>
        ) : canAct ? (
          <form
            className="flex gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              if (!text.trim()) return;
              onAnswer(text.trim());
              setSent(true);
            }}
          >
            <input
              value={text}
              onChange={(event) => setText(event.target.value)}
              placeholder="回答…"
              className="flex-1 rounded-md border border-line bg-bg px-2 py-1 text-[12.5px] outline-none focus:border-accent"
            />
            <button
              type="submit"
              className="rounded-md bg-accent/20 px-3 py-1 text-[12px] text-accent hover:bg-accent/30"
            >
              提交
            </button>
          </form>
        ) : (
          <span className="text-[12px] text-dim">登录后可以回答</span>
        )}
      </div>
    </div>
  );
}
