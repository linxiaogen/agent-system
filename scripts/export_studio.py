"""Export only the shareable projection of a completed Studio run (no prompts or credentials)."""
import argparse
import hashlib
import json
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from server.graph.context import select_context
from server.studio.recording import events, project


def compare_context(log: Path):
    """Re-budget one recorded request offline; this does not make a model call."""
    types = {"ai": AIMessage, "human": HumanMessage, "system": SystemMessage, "tool": ToolMessage}
    manifest = None
    comparison = None
    for row in events(log):
        data = row["data"]
        if row["type"] == "context.selected":
            manifest = data
        if row["type"] != "llm.request" or not manifest:
            continue
        messages = [types[m["type"]].model_validate(m) for m in data["messages"]]
        _, report = select_context(messages, manifest["schema_tokens"], manifest["estimate_after"] - 64)
        if report["fits"] and report["changes"]:
            comparison = {**report, "step": data["step"]}
    return comparison


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    packet = project(args.log)
    packet.pop("project_memory", None)  # Project settings belong to the local workspace.
    if any(hashlib.sha256(source.encode()).hexdigest() != version
           for version, source in packet["versions"].items()):
        parser.error("源码指纹与记录不匹配，无法导出该版本")
    reports = [s for s in packet["steps"] if s["kind"] == "verification.finished"]
    if (packet["status"] != "finished" or len(packet["versions"]) < 2 or not reports
            or all(c["ok"] for c in reports[0]["checks"]) or not all(c["ok"] for c in reports[-1]["checks"])):
        parser.error("精选修复需要完整的初始失败、文件变更和最终通过记录")
    packet["context_comparison"] = compare_context(args.log)
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    args.destination.write_text(json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
