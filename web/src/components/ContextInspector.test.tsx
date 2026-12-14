import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { RunEvent } from "../types";
import { ContextInspector, ContextSnapshot } from "./ContextInspector";

describe("上下文检查器", () => {
  const events: RunEvent[] = [{
    run_id: "demo", seq: 1, ts: "", type: "llm.request",
    data: { messages: [{ content: "private snapshot" }] },
  }];
  it.each([
    { authenticated: false, demo: false, text: "登录后" },
    { authenticated: false, demo: true, text: "演示回放" },
    { authenticated: true, demo: true, text: "演示回放" },
  ])("访客或演示只显示可用性说明 %#", ({ authenticated, demo, text }) => {
    const html = renderToStaticMarkup(
      <ContextInspector runId="demo" events={events} authenticated={authenticated} demo={demo} />,
    );
    expect(html).toContain(text);
    expect(html).not.toContain("private snapshot");
    expect(html).not.toContain("正在读取");
  });

  it("按实际顺序展示提问、调用参数、文件输出及可归属的原文", () => {
    const html = renderToStaticMarkup(<ContextSnapshot snapshot={{
      seq: 9, requests: [{ seq: 1, text: "看一下 a.py" }], selected_files: ["a.py", "unread.py"],
      selection: { estimate_before: 900, estimate_after: 300 },
      messages: [
        { role: "human", content: "看一下 a.py", form: "original" },
        { role: "ai", content: "", form: "original",
          tool_calls: [{ id: "tool-1", name: "read_file", args: { path: "a.py" } }] },
        { role: "tool", name: "read_file", call_id: "tool-1", path: "a.py",
          content: "压缩后的内容", original_output: "<script>原始工具正文</script>", form: "compressed" },
      ],
    }} />);
    expect(html).toContain("截至本次调用的用户请求");
    expect(html).toContain("启动时选择的文件（2）");
    expect(html).toContain("unread.py");
    expect(html).toContain("模型输入");
    expect(html.indexOf("用户请求</strong>")).toBeLessThan(html.indexOf("助手消息"));
    expect(html.indexOf("助手消息")).toBeLessThan(html.indexOf("读文件输出"));
    for (const part of ["已压缩", "查看压缩前后", "900", "300", "压缩前 · 工具原文", "压缩后 · 模型输入", "压缩后的内容", "tool-1", "a.py"])
      expect(html).toContain(part);
    expect(html).not.toContain("未压缩");
    expect(html).toContain("&lt;script&gt;");
  });

  it("只有历史摘记时也能定位压缩，不将摘记当作工具输出", () => {
    const html = renderToStaticMarkup(<ContextSnapshot snapshot={{
      seq: 11, requests: [], selected_files: [], selection: { estimate_before: 5000, estimate_after: 800 },
      messages: [{ role: "human", name: "context_digest", form: "digest", content: "改过：game.js" }],
    }}/>);
    expect(html).toContain("本次调用已压缩");
    expect(html).toContain("查看历史摘记");
    expect(html).toContain("改过：game.js");
    expect(html).not.toContain("工具原文");
  });

  it("缺少快照或压缩记录时明确显示信息缺口", () => {
    const empty = { seq: 2, requests: [], selected_files: [], selection: null };
    expect(renderToStaticMarkup(<ContextSnapshot snapshot={{ ...empty, messages: null }} />))
      .toContain("没有保存输入消息快照");
    const html = renderToStaticMarkup(<ContextSnapshot snapshot={{ ...empty,
      messages: [{ role: "human", name: "project_memory", content: "项目约定", form: "unknown" }],
    }} />);
    expect(html).toContain("项目记忆");
    expect(html).toContain("压缩状态未知");
    expect(html).not.toContain("未压缩");
  });

  it("已压缩但缺少原始回执时保留模型输入", () => {
    const html = renderToStaticMarkup(<ContextSnapshot snapshot={{
      seq: 12, requests: [], selected_files: [], selection: null,
      messages: [{ role: "tool", form: "compressed", content: "模型看到的摘要" }],
    }}/>);
    expect(html).toContain("未记录可对应的原文");
    expect(html).toContain("模型看到的摘要");
    expect(html).not.toContain("估算输入");
  });
});
