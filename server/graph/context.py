"""Select model input without changing the checkpointed conversation.

这里只决定**这一次请求发什么**，checkpoint 里的完整历史一个字节都不动。

预算分三个数，别混：

- ``limit``：愿意发出的硬上限（策略，不是模型能力）。超过它就压。
- ``trigger``：``limit`` 的 95%。低于这个水位什么都不做——压一次要重写前缀，
  会把 provider 的 prefix cache 打掉，压得太勤反而更贵。
- ``target``：折到多低。一次折到底（默认 40%），换来之后几十轮都命中缓存。

降到 target 走三级：旧工具结果压成一行 → 放弃"最新读取"保护再压 → 整轮折叠成
一份**确定性摘记**（不调模型、不花钱，从事件本身就能拼出来）。摘记随 checkpoint
一起存，下一轮直接用，不重算。
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

#: 到这个水位（占 limit 的比例）才开始压缩
TRIGGER = 0.95
#: 压缩后降到这个水位
COMPACT_TO = 0.40
#: 最近几轮 AI 消息保持原文，不参与折叠。
#: 不要调太小：一次「读文件 + 读文件 + 跑测试」就把验证结果挤出窗口，
#: 模型会以为还没验证过，于是反复重跑（实测过：30 步全在重读同一批文件）。
KEEP_RECENT_AI = 3
#: 摘记里各列表的上限，防止摘记自己变成大块
_MAX_FILES, _MAX_COMMANDS, _MAX_FAILURES, _MAX_NOTES = 40, 15, 8, 6
_MAX_CHECKS = 8
_DIGEST_LIMIT = 1800

_HISTORY_TOOLS_SOFT = 100
_HISTORY_TOOLS_MEDIUM = 200

#: 这些工具的结果是**可引用的凭据**（规则检索要带 revision / query_id 才能引用），
#: 只允许压到 200 字符，不参与后续的"再压"和"整轮折叠"。
_KEEP_TOOLS = {"search_rules"}
_KEEP_CHARS = 200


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


def _cost(message: BaseMessage) -> int:
    cost = estimate([message.type, message.content, getattr(message, "tool_calls", []),
                     getattr(message, "tool_call_id", None)])
    if isinstance(message, HumanMessage) and isinstance(message.content, list):
        cost += sum(block.get("estimated_tokens", 0) for block in message.content
                    if isinstance(block, dict) and block.get("type") == "image_url")
    return cost


# --------------------------------------------------------------------------- #
# 摘记：把折叠掉的内容变成一段可复用的事实
# --------------------------------------------------------------------------- #
def _digest_state(digest: dict | None) -> dict:
    state = digest if isinstance(digest, dict) else {}
    return {
        "goal": str(state.get("goal") or ""),
        "files": list(state.get("files") or [])[:_MAX_FILES],
        "edited": list(state.get("edited") or [])[:_MAX_FILES],
        "commands": list(state.get("commands") or [])[-_MAX_COMMANDS:],
        "failures": list(state.get("failures") or [])[-_MAX_FAILURES:],
        "notes": list(state.get("notes") or [])[-_MAX_NOTES:],
        #: 命令的**最近一次**结果。只追加"失败"会让修好的东西在摘记里永远是坏的
        "checks": [dict(item) for item in (state.get("checks") or [])[-_MAX_CHECKS:]],
    }


def _add(target: list, value: str) -> None:
    value = value.strip()
    if value and value not in target:
        target.append(value)


def _goal_of(messages: list[BaseMessage]) -> str:
    """整段对话的目标。它不属于任何"工具轮"，所以永远轮不到被折叠——
    必须在压缩时主动记下来，否则摘记里会缺最关键的那一条。"""
    for message in messages:
        if isinstance(message, HumanMessage) and message.name not in {
            "project_memory", "workspace_context", "context_digest"
        } and isinstance(message.content, str) and message.content.strip():
            return message.content.strip()[:200]
    return ""


_EXIT = re.compile(r"exit_code:\s*(-?\d+)")


def _check_of(message: ToolMessage, label: str) -> dict:
    """把一次执行结果记成"某目标最近一次的状态"，而不是一条永久失败记录。"""
    match = _EXIT.search(str(message.content))
    return {
        "target": label[:120] or (message.name or "tool"),
        "ok": not failed(message),
        "exit": int(match.group(1)) if match else None,
    }


def absorb(state: dict, messages: list[BaseMessage]) -> dict:
    """从一组要被折叠的消息里抽出事实，合并进摘记。"""
    # 先建 call_id → 命令，再处理结果：ToolMessage 自己不带命令原文
    labels: dict[str, str] = {}
    for message in messages:
        for call in getattr(message, "tool_calls", []) or []:
            if call.get("name") in {"run_command", "run_test"}:
                args = call.get("args") or {}
                labels[str(call.get("id"))] = str(args.get("command") or args.get("node_id") or "")

    for message in messages:
        if isinstance(message, HumanMessage) and not state["goal"] and message.name not in {
            "project_memory", "workspace_context", "context_digest"
        }:
            if isinstance(message.content, str):
                state["goal"] = message.content.strip()[:200]
        for call in getattr(message, "tool_calls", []) or []:
            name, args = call.get("name"), call.get("args") or {}
            path = args.get("path")
            if name == "read_file" and isinstance(path, str):
                _add(state["files"], path)
            elif name in {"edit_file", "write_file"} and isinstance(path, str):
                _add(state["edited"], path)
            elif name == "run_command" and isinstance(args.get("command"), str):
                _add(state["commands"], args["command"].strip()[:120])
        if isinstance(message, ToolMessage):
            label = labels.get(str(message.tool_call_id), "")
            if label or message.name in {"run_command", "run_test"}:
                check = _check_of(message, label)
                # 同一目标只保留最近一次：修好之后，"失败过"必须被覆盖掉
                state["checks"] = [c for c in state["checks"] if c["target"] != check["target"]]
                state["checks"].append(check)
            elif failed(message):
                head = str(message.content).splitlines()[0][:120] if str(message.content) else "失败"
                _add(state["failures"], f"{message.name or 'tool'}：{head}")
        if isinstance(message, AIMessage) and isinstance(message.content, str) and message.content.strip() \
                and not message.tool_calls:
            note = message.content.strip().splitlines()[-1][:140]
            _add(state["notes"], note)
    for key, cap in (("files", _MAX_FILES), ("edited", _MAX_FILES),
                     ("commands", _MAX_COMMANDS), ("failures", _MAX_FAILURES),
                     ("notes", _MAX_NOTES), ("checks", _MAX_CHECKS)):
        state[key] = state[key][-cap:] if key in {"commands", "failures", "notes", "checks"} else state[key][:cap]
    return state


def render(state: dict, folded: int) -> str:
    """把摘记渲染成一条消息。内容全是已知事实，不做推断。"""
    if not folded and not any(state[k] for k in ("goal", "files", "edited", "commands", "checks", "failures")):
        return ""
    # 注意措辞要**稳定**：这条消息在折叠时会被重新渲染，
    # 每次变一个数字就会把它后面所有内容的 prefix cache 全部作废。
    parts = ["【已折叠的历史】下面这些轮次已经压缩成摘要。"
             "需要细节时用工具重新读取，不要凭这段文字编造。"
             "如果问的是**改动之前**的历史内容（例如改之前的原始代码），"
             "而文件已经被修改过，这些内容可能已经无法还原——直接说明这一点，"
             "不要反复尝试反编译或翻缓存。"]
    if state["goal"]:
        parts.append("目标：" + state["goal"])
    if state["files"]:
        parts.append(f"读过（{len(state['files'])} 个）：" + "、".join(state["files"]))
    if state["edited"]:
        parts.append("改过：" + "、".join(state["edited"]))
    if state["checks"]:
        # 每个目标只报**最近一次**结果：修好之后不能还写着"失败"。
        # 措辞写明"已折叠部分"：更晚的结果还在原文里，别让两处打架。
        latest = []
        for check in state["checks"][-4:]:
            mark = "成功" if check["ok"] else "失败"
            exit_note = f"，exit {check['exit']}" if check.get("exit") is not None else ""
            latest.append(f"{check['target']} → {mark}{exit_note}")
        parts.append("已折叠部分最近执行：" + "；".join(latest))
    elif state["commands"]:
        parts.append("执行过：" + "；".join(state["commands"]))
    if state["failures"]:
        parts.append("失败过：" + "；".join(state["failures"]))
    if state["notes"]:
        parts.append("当时的结论：" + "；".join(state["notes"]))
    text = "\n".join(parts)
    return text if len(text) <= _DIGEST_LIMIT else text[:_DIGEST_LIMIT] + "…"


# --------------------------------------------------------------------------- #
# 折叠
# --------------------------------------------------------------------------- #
def _groups(messages: list[BaseMessage]) -> list[tuple[int, int]]:
    """连续的一轮"AI 发起工具调用 + 它的结果"，返回 [start, end) 区间。"""
    groups: list[tuple[int, int]] = []
    index = 0
    while index < len(messages):
        message = messages[index]
        if isinstance(message, AIMessage) and message.tool_calls:
            end = index + 1
            while end < len(messages) and isinstance(messages[end], ToolMessage):
                end += 1
            groups.append((index, end))
            index = end
        else:
            index += 1
    return groups


def _shrink(message: ToolMessage, chars: int, *, keep_path: bool = True) -> BaseMessage:
    first = " ".join(str(message.content).splitlines()[:1])
    label = f"[历史工具结果 {message.tool_call_id}"
    if keep_path and message.name:
        label += f" · {message.name}"
    summary = f"{label}，原文保存在会话记录] {first[:chars]}"
    return message.model_copy(update={"content": summary})


def select_context(messages: list[BaseMessage], schema_tokens: int, limit: int, *,
                   target: int | None = None, digest: dict | None = None):
    """返回 (发给模型的消息, 报告)。报告里带 ``digest``，调用方要存回状态。"""
    budget = max(1, limit)
    floor = max(1, min(target or int(budget * COMPACT_TO), budget))
    trigger = int(budget * TRIGGER)

    costs = [_cost(m) for m in messages]
    before = sum(costs) + schema_tokens
    state = _digest_state(digest)

    def report(selected, total, changes, folded):
        return {
            "estimate_before": before, "estimate_after": total, "limit": budget,
            "target": floor, "trigger": trigger, "schema_tokens": schema_tokens,
            "messages": len(selected), "messages_before": len(messages),
            "user_messages": sum(isinstance(m, HumanMessage) and m.name not in {"project_memory", "workspace_context"}
                                 for m in messages),
            "changes": changes, "folded": folded, "digest": state,
            "fits": total <= budget, "compact": bool(folded or changes),
            "sources": [{"kind": m.type, "name": m.name, "call_id": getattr(m, "tool_call_id", None)}
                        for m in selected if not isinstance(m, SystemMessage)],
        }

    # 水位以下什么都不做：压一次就打掉一次前缀缓存
    if before <= trigger:
        return list(messages), report(list(messages), before, [], 0)

    selected = list(messages)
    total = before
    changes: list[dict] = []
    if not state["goal"]:
        state["goal"] = _goal_of(messages)
    last_call = max((i for i, m in enumerate(messages) if isinstance(m, AIMessage)), default=-1)
    last_error = max((i for i, m in enumerate(messages) if isinstance(m, ToolMessage) and failed(m)), default=-1)

    # ---- 第一级：旧工具结果压成一行（放过最后一次失败和最新读取） ----
    latest_reads: dict[tuple, str] = {}
    writes = {}
    for message in messages:
        for call in getattr(message, "tool_calls", []):
            args = call.get("args") or {}
            if call.get("name") == "read_file":
                latest_reads[(args.get("path"), args.get("start_line"), args.get("end_line"))] = call.get("id")
            if call.get("name") in {"edit_file", "write_file"}:
                writes[call.get("id")] = args.get("path")
        if isinstance(message, ToolMessage) and message.tool_call_id in writes and not failed(message):
            path = writes[message.tool_call_id]
            latest_reads = {key: value for key, value in latest_reads.items() if key[0] != path}
    protected = set(latest_reads.values())

    def apply(index: int, chars: int) -> int:
        nonlocal total
        message = selected[index]
        new = _shrink(message, chars)
        cost = _cost(new)
        saved = costs[index] - cost
        if saved <= 0:
            return 0
        selected[index] = new
        costs[index] = cost
        total -= saved
        return saved

    def record(index: int, saved: int) -> None:
        message = messages[index]
        changes.append({"tool": message.name, "call_id": message.tool_call_id, "saved": saved})

    for index, message in enumerate(messages):
        if total <= floor:
            break
        if not isinstance(message, ToolMessage) or index >= last_call or index == last_error:
            continue
        if message.tool_call_id in protected:
            continue
        chars = _KEEP_CHARS if message.name in _KEEP_TOOLS else _HISTORY_TOOLS_SOFT
        saved = apply(index, chars)
        if saved:
            record(index, saved)

    # ---- 第二级：连"最新读取"也放弃保护，只留路径和开头 ----
    for index, message in enumerate(messages):
        if total <= floor:
            break
        if not isinstance(message, ToolMessage) or index >= last_call or index == last_error:
            continue
        if message.name in _KEEP_TOOLS:
            continue
        saved = apply(index, _HISTORY_TOOLS_MEDIUM)
        if saved and not any(c["call_id"] == message.tool_call_id for c in changes):
            record(index, saved)

    # ---- 第三级：整轮折叠成摘记 ----
    # 先尽量保住最近 3 轮；装不下就退到 2 轮、1 轮。
    # 硬预算优先于"保留几轮"：能继续聊 > 保留得漂亮。
    folded = 0
    dropped: set[int] = set()
    first_dropped: int | None = None
    for keep in (KEEP_RECENT_AI, 2, 1):
        progressed = False
        for start, end in _groups(messages):
            if total <= floor:
                break
            if start > last_call - keep:
                continue
            room = [i for i in range(start, end) if i not in dropped]
            if not room:
                continue
            # 含可引用凭据的整轮不折：折了就引用不了（rules 的 query_id 只在那一轮里）
            if any(isinstance(messages[i], ToolMessage) and messages[i].name in _KEEP_TOOLS for i in room):
                continue
            absorb(state, [messages[i] for i in room])
            for i in room:
                dropped.add(i)
                total -= costs[i]
            if first_dropped is None:
                first_dropped = start
            folded += 1
            progressed = True
        if total <= floor or (total <= budget and folded):
            break
        if not progressed:
            break

    if dropped:
        text = render(state, folded)
        carrier = HumanMessage(name="context_digest", content=text)
        rebuilt: list[BaseMessage] = []
        for index, message in enumerate(selected):
            if index in dropped:
                if index == first_dropped:
                    rebuilt.append(carrier)
                    total += _cost(carrier)
                continue
            rebuilt.append(message)
        selected = rebuilt
        changes.append({"tool": "context_digest", "folded": folded, "saved": 0})

    return selected, report(selected, total, changes, folded)
