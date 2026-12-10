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
    <div className="overflow-hidden rounded-lg border border-accent/35 bg-accent/[0.05]">
      <div className="flex items-center gap-2 px-3.5 py-1.5">
        <span className="text-accent">?</span>
        <span className="text-[11.5px] font-medium tracking-wide text-accent">
          agent 在等你回答
        </span>
      </div>
      <div className="space-y-2.5 border-t border-line/60 px-3.5 py-2.5">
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
              className="flex-1 rounded-md border border-line bg-bg px-2.5 py-1.5 text-[12.5px] outline-none transition-colors focus:border-accent/60"
            />
            <button
              type="submit"
              className="rounded-md border border-accent/40 bg-accent/15 px-3 py-1 text-[12px] text-accent transition-colors hover:bg-accent/25"
            >
              提交
            </button>
          </form>
        ) : (
          <span className="text-[11.5px] text-dim">登录后可以回答</span>
        )}
      </div>
    </div>
  );
}
