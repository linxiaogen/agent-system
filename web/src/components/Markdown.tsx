import { Fragment } from "react";
import type { ReactNode } from "react";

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

function parseBlocks(text: string): ReactNode[] {
  const lines = text.split("\n");
  const out: ReactNode[] = [];
  let code: string[] | null = null;
  let key = 0;

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i] ?? "";

    if (raw.trim().startsWith("```")) {
      if (code) {
        out.push(
          <pre key={key++}>
            <code>{code.join("\n")}</code>
          </pre>,
        );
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
      continue;
    }

    // 表格：表头行 + 分隔行
    if (isTableRow(raw) && isSeparator(lines[i + 1] ?? "")) {
      const header = cells(raw);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && isTableRow(lines[i] ?? "")) {
        rows.push(cells(lines[i] ?? ""));
        i += 1;
      }
      i -= 1; // 外层循环还会 i++，退回一格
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
      out.push(<h3 key={key++}>{inline(heading[1])}</h3>);
      continue;
    }

    const bullet = raw.match(/^\s*[-*+]\s+(.*)$/);
    if (bullet?.[1]) {
      out.push(<li key={key++}>• {inline(bullet[1])}</li>);
      continue;
    }

    const numbered = raw.match(/^\s*(\d+)[.)]\s+(.*)$/);
    if (numbered?.[2]) {
      out.push(
        <li key={key++}>
          {numbered[1]}. {inline(numbered[2])}
        </li>,
      );
      continue;
    }

    out.push(<p key={key++}>{inline(raw)}</p>);
  }

  if (code) {
    out.push(
      <pre key={key++}>
        <code>{code.join("\n")}</code>
      </pre>,
    );
  }
  return out;
}
