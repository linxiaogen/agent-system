"""Select model input without changing the checkpointed conversation."""
from __future__ import annotations

import json
import os
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage


def estimate(value: Any) -> int:
    """A UTF-8 heuristic. Provider-reported usage is recorded separately."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return 4 + (len(text.encode("utf-8")) + 2) // 3


def settings_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


def failed(message: ToolMessage) -> bool:
    artifact = message.artifact
    return (message.status == "error" or str(message.content).startswith("ERROR:")
            or (isinstance(artifact, dict) and artifact.get("ok") is False))


def select_context(messages: list[BaseMessage], schema_tokens: int, limit: int):
    costs = [estimate([m.type, m.content, getattr(m, "tool_calls", []),
                       getattr(m, "tool_call_id", None)]) for m in messages]
    for i, message in enumerate(messages):
        if isinstance(message, HumanMessage) and isinstance(message.content, list):
            costs[i] += sum(b.get("estimated_tokens", 0) for b in message.content
                            if isinstance(b, dict) and b.get("type") == "image_url")
    before = sum(costs) + schema_tokens
    total = before
    selected = list(messages)
    changes = []
    last_call = max((i for i, m in enumerate(messages) if isinstance(m, AIMessage)), default=-1)
    last_error = max((i for i, m in enumerate(messages) if isinstance(m, ToolMessage)
                      and failed(m)), default=-1)
    # Protect the latest read of each range until a successful edit supersedes it.
    latest_reads: dict[tuple, str] = {}
    writes = {}
    for message in messages:
        for call in getattr(message, "tool_calls", []):
            if call.get("name") == "read_file":
                args = call["args"]
                latest_reads[(args.get("path"), args.get("start_line"), args.get("end_line"))] = call.get("id")
            if call.get("name") in {"edit_file", "write_file"}:
                writes[call.get("id")] = call["args"].get("path")
        if isinstance(message, ToolMessage) and message.tool_call_id in writes and not failed(message):
            path = writes[message.tool_call_id]
            latest_reads = {key: value for key, value in latest_reads.items() if key[0] != path}
    latest_ids = set(latest_reads.values())
    candidates = [(i, m) for i, m in enumerate(messages) if isinstance(m, ToolMessage)
                  and i < last_call and i != last_error and m.tool_call_id not in latest_ids]
    for i, message in candidates:
        if total <= limit:
            break
        excerpt = str(message.content).splitlines()[:1]
        limit_chars = 200 if message.name == "search_rules" else 100
        summary = f"[历史工具结果 {message.tool_call_id}，原文保存在会话记录] " + " ".join(excerpt)[:limit_chars]
        cost = estimate([message.type, summary, [], message.tool_call_id])
        if cost >= costs[i]:
            continue
        total -= costs[i] - cost
        selected[i] = message.model_copy(update={"content": summary})
        changes.append({"tool": message.name, "call_id": message.tool_call_id, "saved": costs[i] - cost})
    report = {
        "estimate_before": before, "estimate_after": total, "limit": limit,
        "schema_tokens": schema_tokens, "messages": len(messages),
        "user_messages": sum(isinstance(m, HumanMessage) and m.name not in {"project_memory", "workspace_context"}
                             for m in messages),
        "changes": changes, "fits": total <= limit,
        "sources": [{"kind": m.type, "name": m.name, "call_id": getattr(m, "tool_call_id", None)}
                    for m in selected if not isinstance(m, SystemMessage)],
    }
    return selected, report
