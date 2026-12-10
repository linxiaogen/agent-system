import { useState } from "react";

interface Props {
  text: string;
  label?: string;
  className?: string;
}

/** 复制到剪贴板。http 下没权限时退回 prompt，不至于静默失败。 */
export function CopyButton({ text, label = "复制", className = "" }: Props) {
  const [copied, setCopied] = useState(false);

  return (
    <button
      type="button"
      title="复制"
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
        } catch {
          window.prompt("复制这段：", text);
        }
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1200);
      }}
      className={`rounded border border-line px-1.5 py-0.5 text-[10.5px] text-dim transition-colors hover:border-dim/40 hover:text-text ${className}`}
    >
      {copied ? "已复制" : label}
    </button>
  );
}
