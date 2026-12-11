"""Reconstruct the four public experiment replays from locally recorded requests and responses."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path


def load(path):
    return json.loads(path.read_bytes())


def project_run(directory, label):
    run = directory / label
    result = load(run / "result.json")
    events = [json.loads(line) for line in (run / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    selected = {e["data"]["step"]: e["data"] for e in events if e["type"] == "context.selected"}
    requests = [e["data"] for e in events if e["type"] == "llm.request"]
    responses = [e["data"] for e in events if e["type"] == "llm.response"]
    following = {r["step"] - 1: r["messages"] for r in requests}
    turns = []
    for response in responses:
        step, usage = response["step"], response["usage"]
        calls = []
        for call in response["message"]["tool_calls"]:
            output = next((m["content"] for m in following.get(step, [])
                           if m.get("tool_call_id") == call["id"]), None)
            calls.append({"name": call["name"], "args": call["args"], "output": output})
        turns.append({"step": step, "input": usage["input_tokens"], "output": usage["output_tokens"],
                      "cache": usage.get("input_token_details", {}).get("cache_read"),
                      "before": selected[step]["estimate_before"], "after": selected[step]["estimate_after"],
                      "tools": calls})
    trace = next(m["content"] for m in requests[0]["messages"] if m.get("tool_call_id") == "collision_trace")
    diff = []
    for name in ("game.js", "controls.js"):
        initial = (directory / "start" / name).read_text(encoding="utf-8").splitlines()
        final = (run / "workspace" / name).read_text(encoding="utf-8").splitlines()
        diff.extend(difflib.unified_diff(initial, final, "start/" + name, label + "/" + name, lineterm=""))
    return {**{k: result[k] for k in ("model", "seconds", "recalls", "checks", "answer")},
            "label": label, "turns": turns, "trace_length": len(trace), "trace_header": trace.splitlines()[0],
            "diff": "\n".join(diff)}


def replay(result):
    label = result["label"]
    lines = [f"# {label} · {'完整历史' if label.startswith('A') else '开启压缩'}", "",
             f"模型 `{result['model']}`。从首次模型调用到 Agent 结束用时 {result['seconds']} 秒。", "",
             "| 轮次 | 选择前估算 | 选择后估算 | 平台输入 | 其中缓存读取 | 平台输出 | 调用工具 |",
             "|---|---:|---:|---:|---:|---:|---|"]
    for turn in result["turns"]:
        names = [tool["name"] for tool in turn["tools"]]
        cache = turn["cache"] if turn["cache"] is not None else "未报告"
        lines.append(f"| {turn['step']} | {turn['before']} | {turn['after']} | "
                     f"{turn['input']} | {cache} | {turn['output']} | {', '.join(names) or '终答'} |")
    lines.extend(["", "## 首轮输入和历史回读", ""])
    lines.extend([f"旧碰撞日志进入首轮请求的长度为 {result['trace_length']} 字符。首行原文如下。", "",
                  "> " + result["trace_header"], ""])
    for r in result["turns"]:
        for call in r["tools"]:
            if call["name"] == "recall_tool_result":
                args = call["args"]
                lines.append(f"- 第 {r['step']} 轮回读 `{args.get('call_id')}`，起始字符 {args.get('offset', 0)}。")
    if result["recalls"] == 0:
        lines.append("本次回读次数为 0。")
    lines.extend(["", "## 工具调用回放", ""])
    for r in result["turns"]:
        for call in r["tools"]:
            output = call["output"]
            lines.extend([f"<details><summary>第 {r['step']} 轮 · {call['name']}</summary>", "", "调用参数",
                          "", "```json", json.dumps(call["args"], ensure_ascii=False, indent=2), "```", "",
                          "下一轮模型实际收到的结果", "", "```text",
                          output if output is not None else "没有后续请求记录。", "```", "", "</details>", ""])
    lines.extend(["", "## 独立验收", "", "| 项目 | 预期 | 实测 | 结果 |", "|---|---|---|---|"])
    for c in result["checks"]:
        lines.append(f"| {c['id']} | {c['expected']} | {c['actual']} | {'通过' if c['ok'] else '失败'} |")
    lines.extend(["", "## 从共同起点到最终版本的差异", "", "```diff"])
    lines.extend(result["diff"].splitlines())
    lines.extend(["```", "", "## 模型最终原答", "", result["answer"], ""])
    return "\n".join(lines)


def export(directory, destination, studio_json=None):
    destination.mkdir(parents=True, exist_ok=True)
    spec = load(directory / "case.json")
    runs = [project_run(directory, label) for label in spec["order"]]
    for run in runs:
        (destination / f"{run['label']}.md").write_text(replay(run), encoding="utf-8")
    if studio_json:
        packet = {"initial": spec["initial"], "task": spec["followup"], "runs": runs}
        studio_json.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = load(directory / "manifest.json")
    manifest["preflight"] = load(directory / "preflight.json")
    manifest["journal_sha256"] = {label: hashlib.sha256((directory / label / "events.jsonl").read_bytes()).hexdigest()
                                  for label in load(directory / "case.json")["order"]}
    (destination / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                               encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--studio-json", type=Path, help="导出工作台使用的四次回放")
    args = parser.parse_args()
    export(args.directory, args.destination, args.studio_json)
