import { useState } from "react";

export interface PlanItem {
  key: string;
  /** 角色名（team）；fanout 没有 */
  title?: string;
  text: string;
}

interface Props {
  kind: "fanout" | "team";
  round?: number;
  items: PlanItem[];
}

/** 超过这个长度就值得折叠——派活的 brief 常常三四行 */
const LONG = 90;

/** 拆任务 / 派活的卡片：长 brief 默认折两行，点开看全。 */
export function PlanCard({ kind, round, items }: Props) {
  const collapsible = items.length > 3 || items.some((item) => item.text.length > LONG);
  const [open, setOpen] = useState(false);

  return (
    <div className="overflow-hidden rounded-lg border border-line bg-panel">
      <div className="flex items-center gap-2 border-b border-line px-3.5 py-1.5">
        <span className="text-accent">{kind === "team" ? "◈" : "⤴"}</span>
        <span className="text-[12px] text-text">
          {kind === "team"
            ? `派活 · 第 ${round} 轮 · ${items.length} 个 worker`
            : `拆成 ${items.length} 路并发`}
        </span>
        {collapsible && (
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            className="ml-auto rounded border border-line px-1.5 text-[10.5px] text-dim transition-colors hover:border-dim/40 hover:text-text"
          >
            {open ? "收起" : "展开"}
          </button>
        )}
      </div>

      <ol className="list-none space-y-2 px-3.5 py-2.5">
        {items.map((item, index) => (
          <li key={item.key} className="flex gap-2 text-[12.5px] leading-relaxed">
            <span className="tnum shrink-0 text-dim/60">{String(index + 1).padStart(2, "0")}</span>
            <span className={`min-w-0 text-dim ${!open && collapsible ? "line-clamp-2" : ""}`}>
              {item.title && (
                <>
                  <span className="text-text">{item.title}</span>
                  <span className="text-dim/50"> · </span>
                </>
              )}
              {item.text}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
