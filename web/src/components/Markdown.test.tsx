import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Markdown } from "./Markdown";

/** 把组件渲染成 HTML 字符串来断言——不用装 jsdom 和 testing-library */
const html = (text: string) => renderToStaticMarkup(<Markdown text={text} />);

describe("Markdown", () => {
  it("表格：分隔行能识别，渲染成 table", () => {
    const source = [
      "## 路由清单",
      "",
      "| 路由 | 写盘 |",
      "|---|---|",
      "| GET `/api/runs` | 只读 |",
      "| POST `/api/runs` | 起进程 |",
    ].join("\n");

    const out = html(source);

    expect(out).toContain("<table>");
    expect(out).toContain("<th>路由</th>");
    expect(out).toContain("<td>只读</td>");
    // 分隔行本身不能漏进正文
    expect(out).not.toContain("|---|");
  });

  it("表格：分隔行带空格和对齐冒号也能认（| :--- | ---: |）", () => {
    const out = html("| a | b |\n| :--- | ---: |\n| 1 | 2 |");

    expect(out).toContain("<table>");
    expect(out).toContain("<td>1</td>");
  });

  it("列太多的表格改成堆叠卡片（表格在窄容器里排不开）", () => {
    const out = html(
      [
        "| 文件 | 入口 | 内容 | 可控性 | 防护 | 边界 |",
        "|---|---|---|---|---|---|",
        "| shell.py:44 | 模型 | subprocess | 完全可控 | timeout | 无白名单 |",
      ].join("\n"),
    );

    expect(out).not.toContain("<table>");
    expect(out).toContain("shell.py:44");
    expect(out).toContain("无白名单");
  });

  it("列表渲染成 ul / ol，而不是散的 li", () => {
    const out = html("- 第一条\n- 第二条\n\n1. 甲\n2. 乙");

    expect(out).toContain("<ul>");
    expect(out).toContain("<ol>");
    expect(out.match(/<li>/g)).toHaveLength(4);
  });

  it("标题 / 粗体 / 列表 / 行内代码", () => {
    const out = html("## 检查结果\n\n- 第一条 **重点**\n- 第二条 `code`");

    expect(out).toContain("<h3>检查结果</h3>");
    expect(out).toContain("<strong>重点</strong>");
    expect(out).toContain("<code>code</code>");
    expect(out.match(/<li>/g)).toHaveLength(2);
  });

  it("代码块原样保留，内部不再解析", () => {
    const out = html("```python\nprint('**不是粗体**')\n```");

    expect(out).toContain("<pre>");
    expect(out).toContain("**不是粗体**");
    expect(out).not.toContain("<strong>");
  });

  it("文本里的标签会被转义，不会变成真的元素", () => {
    const out = html('<script>alert(1)</script> **粗体**');

    expect(out).not.toContain("<script>");
    expect(out).toContain("&lt;script&gt;");
    expect(out).toContain("<strong>粗体</strong>");
  });

  it("没有分隔行的竖线行不算表格（避免把 diff 之类误判）", () => {
    const out = html("| 这不是表格 |\n| 只是竖线 |");

    expect(out).not.toContain("<table>");
    expect(out).toContain("| 这不是表格 |");
  });
});
