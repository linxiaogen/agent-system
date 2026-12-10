import { Fragment } from "react";
import type { ReactNode } from "react";

import { CopyButton } from "./CopyButton";

/**
 * 极简 Markdown。
 *
 * 上一版是"拼 HTML 字符串 + innerHTML"，安全全靠自己记得转义；这版解析成 React
 * 节点，浏览器天然不会把文本当标签执行——这就是换 React 最实在的收益之一。
 *
 * 只支持模型写结论时最常用的几种：标题 / 列表 / 表格 / 代码块 / 粗体 / 行内代码。
 */
export function Markdown({ text }: { text: string }) {
  return <div className="md">{parseBlocks(text)}</div>;
}

const INLINE_RE = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;

/** 行内：`code` 与 **粗体** */
function inline(text: string): ReactNode[] {
  return text
    .split(INLINE_RE)
    .filter((part) => part !== "")
    .map((part, index) => {
      if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
        return <code key={index}>{part.slice(1, -1)}</code>;
      }
      if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
        return <strong key={index}>{part.slice(2, -2)}</strong>;
      }
      return <Fragment key={index}>{part}</Fragment>;
    });
}

const isTableRow = (line: string) => line.trim().startsWith("|") && line.trim().endsWith("|");
// 注意字符类里 `-` 必须放最后：写成 [\s:-|] 会被解析成「: 到 |」的范围，
// 而 '-' 是 0x2D、在 ':'(0x3A) 之前，于是连字符匹配不到，表格分隔行永远识别失败。
const isSeparator = (line: string) => /^\|[\s:|-]+\|$/.test(line.trim());
const cells = (line: string) =>
  line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());

/** 代码块 + 悬停出现的复制按钮 */
function CodeBlock({ code }: { code: string }) {
  return (
    <div className="group relative">
      <CopyButton
        text={code}
        className="absolute right-2 top-2 opacity-0 transition-opacity group-hover:opacity-100"
      />
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

function parseBlocks(text: string): ReactNode[] {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  let code: string[] | null = null;
  let list: { ordered: boolean; items: string[] } | null = null;
  let key = 0;

  // 连续的列表项攒成一个 ul / ol 再输出：裸 <li> 语义不对，缩进也全靠猜
  const flushList = () => {
    if (!list) return;
    const items = list.items;
    const ordered = list.ordered;
    out.push(
      ordered ? (
        <ol key={key++}>
          {items.map((item, index) => (
            <li key={index}>{inline(item)}</li>
          ))}
        </ol>
      ) : (
        <ul key={key++}>
          {items.map((item, index) => (
            <li key={index}>{inline(item)}</li>
          ))}
        </ul>
      ),
    );
    list = null;
  };

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i] ?? "";

    if (raw.trim().startsWith("```")) {
      flushList();
      if (code) {
        out.push(<CodeBlock key={key++} code={code.join("\n")} />);
        code = null;
      } else {
        code = [];
      }
      continue;
    }
    if (code) {
      code.push(raw);
      continue;
    }

    if (!raw.trim()) {
      flushList();
      continue;
    }

    // 表格：表头行 + 分隔行
    if (isTableRow(raw) && isSeparator(lines[i + 1] ?? "")) {
      flushList();
      const header = cells(raw);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && isTableRow(lines[i] ?? "")) {
        rows.push(cells(lines[i] ?? ""));
        i += 1;
      }
      i -= 1; // 外层循环还会 i++，退回一格

      if (header.length >= 5) {
        // 列太多（比如审计表）就别硬排了：1120px 里六列每列只有 ~175px，
        // 长文本会被拆成"12 / 0"这种碎片。改成一张卡一行，读起来顺得多。
        out.push(
          <div key={key++} className="space-y-2">
            {rows.map((row, rowIndex) => (
              <div
                key={rowIndex}
                className="rounded-md border border-line bg-panel2/40 px-3 py-2"
              >
                <div className="font-mono text-[11.5px] text-text">{inline(row[0] ?? "")}</div>
                <div className="mt-1 space-y-0.5">
                  {row.slice(1).map((cell, cellIndex) => (
                    <div key={cellIndex} className="flex gap-2 text-[11.5px] leading-relaxed">
                      <span className="w-[76px] shrink-0 text-dim">{header[cellIndex + 1]}</span>
                      <span className="min-w-0 flex-1 text-text/85">{inline(cell)}</span>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>,
        );
        continue;
      }

      out.push(
        <div key={key++} className="overflow-x-auto">
          <table>
            <thead>
              <tr>
                {header.map((cell, index) => (
                  <th key={index}>{inline(cell)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, rowIndex) => (
                <tr key={rowIndex}>
                  {row.map((cell, cellIndex) => (
                    <td key={cellIndex}>{inline(cell)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    const heading = raw.match(/^\s*#{1,6}\s+(.*)$/);
    if (heading?.[1]) {
      flushList();
      out.push(<h3 key={key++}>{inline(heading[1])}</h3>);
      continue;
    }

    const bullet = raw.match(/^\s*[-*+]\s+(.*)$/);
    if (bullet?.[1]) {
      if (list?.ordered) flushList();
      list ??= { ordered: false, items: [] };
      list.items.push(bullet[1]);
      continue;
    }

    const numbered = raw.match(/^\s*(\d+)[.)]\s+(.*)$/);
    if (numbered?.[2]) {
      if (list && !list.ordered) flushList();
      list ??= { ordered: true, items: [] };
      list.items.push(`${numbered[1]}. ${numbered[2]}`);
      continue;
    }

    flushList();
    out.push(<p key={key++}>{inline(raw)}</p>);
  }

  flushList();

  if (code) {
    out.push(<CodeBlock key={key++} code={(code as string[]).join("\n")} />);
  }
  return out;
}
