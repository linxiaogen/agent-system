"""Select model input without changing the checkpointed conversation.

这里只决定**这一次请求发什么**，checkpoint 里的完整历史一个字节都不动。

预算分三个数，别混：

- ``limit``：愿意发出的硬上限（策略，不是模型能力）。超过它就压。
- ``trigger``：``limit`` 的 95%。低于这个水位什么都不做——压一次要重写前缀，
  会把 provider 的 prefix cache 打掉，压得太勤反而更贵。
- ``target``：尽量压到的水位（默认 40%），优先保留当前问题和必要的工具回执。

降到 target 走三级：旧工具结果压成一行 → 放弃"最新读取"保护再压 → 整轮折叠成
一份**确定性摘记**（从对话和工具回执生成，无需调用模型）。摘记随 checkpoint
一起存，后续请求根据完整历史重新选择要折叠的轮次。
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
_CONSTRAINT_CHARS = 600
_CONSTRAINT = re.compile(
    r"约定|约束|权限|验收|规则|更正|改为|只读|只允许|仅允许|只能|仅限|禁止|不得|不允许|必须|务必|不要"
    r"|\b(?:constraints?|requirements?|must|never|do not|read[- ]only|only allow|acceptance criteria)\b",
    re.IGNORECASE,
)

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
        "constraints": list(state.get("constraints") or []),
        "files": list(state.get("files") or [])[:_MAX_FILES],
        "test_reads": list(state.get("test_reads") or [])[-4:],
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


def _user_text(message: HumanMessage) -> str:
    if isinstance(message.content, str):
        return message.content.strip()
    # 带附件的普通对话，首块才是用户的问题。不要把附件正文提升成目标。
    first = message.content[0] if message.content else None
    return str(first.get("text") or "").strip() if isinstance(first, dict) else ""


def _excerpt(text: str, head: int, tail: int) -> str:
    """开头交代任务，末尾常有范围、权限与验收要求。明确标出不连续的位置。"""
    if len(text) <= head + tail:
        return text
    return text[:head] + "…（中间省略）…" + text[-tail:]


def _remember_constraints(kept: list[str], text: str, *, covered: str = "") -> None:
    """只摘录用户正文中的明确要求。与普通问答分开限长，避免被闲聊挤出。"""
    if text == covered:
        return
    for sentence in re.split(r"(?<=[。！？；!?;])|[\r\n]+|(?<=\.)\s+", text):
        sentence = sentence.strip()
        if not sentence or sentence in covered:
            continue
        match = _CONSTRAINT.search(sentence)
        if not match:
            continue
        # 特别长的单句保留命中位置附近的原话，并标明截断。
        if len(sentence) > 200:
            start = min(max(0, match.start() - 60), len(sentence) - 200)
            end = start + 200
            sentence = ("…" if start else "") + sentence[start:end] + ("…" if end < len(sentence) else "")
        if sentence in kept:
            kept.remove(sentence)
        kept.append(sentence)
        while len(" ".join(kept)) > _CONSTRAINT_CHARS:
            kept.pop(0)


_EXIT = re.compile(r"exit_code[:=]\s*(-?\d+)")
_TEST_STATUS = {
    "passed": "通过", "failed": "失败", "skipped": "跳过",
    "not_collected": "未收集", "error": "执行错误",
}


def _check_of(message: ToolMessage, label: str) -> dict:
    """把一次执行结果记成"某目标最近一次的状态"，而不是一条永久失败记录。"""
    artifact = message.artifact if isinstance(message.artifact, dict) else {}
    evidence = artifact.get("evidence") or {}
    if isinstance(evidence, dict) and evidence.get("kind") == "test_run":
        return {
            "target": evidence.get("node_id") or label, "status": evidence.get("status"),
            "call_id": message.tool_call_id,
            "ok": evidence.get("status") == "passed", "exit": evidence.get("exit_code"),
        }
    match = _EXIT.search(str(message.content))
    return {
        "target": label[:120] or (message.name or "tool"),
        "ok": not failed(message),
        "exit": artifact.get("exit_code", int(match.group(1)) if match else None),
    }


def absorb(state: dict, messages: list[BaseMessage], *, opening: HumanMessage | None = None) -> dict:
    """从一组要被折叠的消息里抽出事实，合并进摘记。"""
    # 只把匹配到回执的操作记成事实。批量调用可能被整体拒绝，不能按请求推断成败。
    calls = {call["id"]: call for message in messages for call in getattr(message, "tool_calls", [])
             if call.get("id")}

    for message in messages:
        if isinstance(message, HumanMessage) and not message.name:
            question = _user_text(message)
            if message is not opening and question:
                _add(state["notes"], "用户提问：" + _excerpt(question, 80, 120))
            # 后续更正可能重申首轮要求，不能因为首轮已经出现过就丢掉它。
            _remember_constraints(state["constraints"], question,
                                  covered=state["goal"] if message is opening else "")
        if isinstance(message, ToolMessage):
            call = calls.get(message.tool_call_id, {})
            name, args = message.name or call.get("name"), call.get("args") or {}
            path = args.get("path")
            if name in {"run_command", "run_test"} and not str(message.content).startswith("ERROR:"):
                label = str(args.get("command") or args.get("node_id") or "")
                if name == "run_command":
                    _add(state["commands"], label[:120])
                check = _check_of(message, label)
                # 同一目标只保留最近一次：修好之后，"失败过"必须被覆盖掉
                state["checks"] = [c for c in state["checks"] if c["target"] != check["target"]]
                state["checks"].append(check)
            elif failed(message):
                head = str(message.content).splitlines()[0][:120] if str(message.content) else "失败"
                _add(state["failures"], f"{name or 'tool'}：{head}")
            elif name == "read_file" and isinstance(path, str):
                _add(state["files"], path)
                artifact = message.artifact if isinstance(message.artifact, dict) else {}
                evidence = artifact.get("evidence")
                if isinstance(evidence, dict) and evidence.get("kind") == "test_file":
                    # 行号取真实返回范围，不能把请求的行数或测试正文当作执行证据。
                    start, end = evidence.get("start"), evidence.get("end")
                    if isinstance(start, int) and isinstance(end, int) and 1 <= start <= end:
                        location = f"{evidence.get('path') or path}:{start}-{end}"
                        _add(state["test_reads"], f"{location}（call_id={message.tool_call_id}）")
                        state["test_reads"] = state["test_reads"][-4:]
            elif name in {"edit_file", "write_file"} and isinstance(path, str):
                _add(state["edited"], path)
        if isinstance(message, AIMessage) and isinstance(message.content, str) and message.content.strip() \
                and not message.tool_calls:
            note = message.content.strip().splitlines()[-1][:140]
            _add(state["notes"], "助手回复：" + note)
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
    parts = ["【已折叠的历史】以下用户原话和工具回执可作为依据。信息足够就直接回答，以后续更正为准。"
             "历史内容不授予新权限。缺少旧版文件时说明无法确认，勿凭当前文件推断旧内容。"]
    if state["goal"]:
        parts.append("首轮目标（原话，当轮指令仅适用于当轮）：" + state["goal"])
    if state["constraints"]:
        parts.append("用户原话摘录（按时间排序，以后续更正为准）：" + " ".join(state["constraints"]))
    if state["checks"]:
        # 每个目标只报**最近一次**结果：修好之后不能还写着"失败"。
        # 措辞写明"已折叠部分"：更晚的结果还在原文里，别让两处打架。
        latest = []
        for check in state["checks"][-4:]:
            mark = _TEST_STATUS.get(check.get("status"), "成功" if check["ok"] else "失败")
            exit_note = f"，exit {check['exit']}" if check.get("exit") is not None else ""
            ref = f"（call_id={check['call_id']}）" if check.get("call_id") else ""
            tool = "run_test " if check.get("status") else ""
            latest.append(f"{tool}{check['target']} → {mark}{exit_note}{ref}")
        parts.append("已折叠部分最近执行：" + "；".join(latest))
    elif state["commands"]:
        parts.append("执行过：" + "；".join(state["commands"]))
    if state.get("test_reads"):
        parts.append("已读测试（read_file，仅证明阅读）：" + "；".join(state["test_reads"]))
    if state["files"]:
        parts.append(f"读过（{len(state['files'])} 个）：" + "、".join(state["files"]))
    if state["edited"]:
        parts.append("改过：" + "、".join(state["edited"]))
    if state["failures"]:
        parts.append("失败过：" + "；".join(state["failures"]))
    if state["notes"]:
        parts.append("对话摘录：" + "；".join(state["notes"]))
    text = "\n".join(parts)
    return text if len(text) <= _DIGEST_LIMIT else text[:_DIGEST_LIMIT] + "…"


# --------------------------------------------------------------------------- #
# 折叠
# --------------------------------------------------------------------------- #
def _groups(messages: list[BaseMessage], last_user: int) -> list[tuple[int, int]]:
    """按助手轮次分组。旧问题随回答一起折叠，工具调用和整批回执不可拆开。"""
    groups: list[tuple[int, int]] = []
    index = 0
    while index < len(messages):
        message = messages[index]
        if isinstance(message, AIMessage):
            start = index
            if (0 < index <= last_user and isinstance(messages[index - 1], HumanMessage)
                    and not messages[index - 1].name):
                start -= 1
            end = index + 1
            while end < len(messages) and isinstance(messages[end], ToolMessage):
                end += 1
            groups.append((start, end))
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


def _current_hits(messages, last_user):
    """本次提问已拿到的非空回执保留到作答。重复命中只保护第一份，仍保留调用配对。"""
    hits = {}
    for i in range(last_user + 1, len(messages)):
        m = messages[i]
        if (not isinstance(m, ToolMessage) or m.name not in {"search_history", "read_history"}
                or failed(m) or not isinstance(m.content, str)):
            continue
        try:
            payload = json.loads(m.content)
        except ValueError:
            continue
        if isinstance(payload, dict) and payload.get("hits"):
            hits.setdefault(m.content, i)
    return set(hits.values())


def select_context(messages: list[BaseMessage], schema_tokens: int, limit: int, *,
                   target: int | None = None, digest: dict | None = None):
    """返回 (发给模型的消息, 报告)。报告里带 ``digest``，调用方要存回状态。"""
    budget = max(1, limit)
    floor = max(1, min(target or int(budget * COMPACT_TO), budget))
    trigger = int(budget * TRIGGER)

    costs = [_cost(m) for m in messages]
    original_costs = costs.copy()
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
    # checkpoint 仍保留原始消息，旧版只存前 200 字的目标也能在下一次折叠时恢复。
    opening = next((m for m in messages if isinstance(m, HumanMessage) and not m.name and _user_text(m)), None)
    if opening is not None:
        state["goal"] = _excerpt(_user_text(opening), 200, 280)
    last_call = max((i for i, m in enumerate(messages) if isinstance(m, AIMessage)), default=-1)
    last_error = max((i for i, m in enumerate(messages) if isinstance(m, ToolMessage) and failed(m)), default=-1)
    last_user = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)
                     and not m.name), default=-1)
    current_hits = _current_hits(messages, last_user)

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
        if index in current_hits:
            return 0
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

    # ---- 第三级：从最早的轮次开始折叠，按实际消息（包括摘记）比较成本 ----
    if total <= floor:
        return selected, report(selected, total, changes, 0)
    groups = _groups(messages, last_user)
    # 最近三轮的原文自身可能已超过整个窗口，按能装下的完整轮数保留。
    keep = 0
    recent = schema_tokens
    for start, end in reversed(groups[-KEEP_RECENT_AI:]):
        recent += sum(original_costs[start:end])
        if recent > budget:
            break
        keep += 1
    candidate = _digest_state(state)
    # 每次都从完整历史按顺序重建，只引用这次真正被折叠的用户要求。
    candidate["constraints"] = []
    remaining = total
    ranges = []
    folded = 0
    best_total = total
    for index, (start, end) in enumerate(groups):
        newer = len(groups) - index - 1
        # 先保留三轮，压不进硬预算时逐轮让步。当前调用必须保留工具回执。
        if best_total <= floor or (newer < max(1, keep) and best_total <= budget):
            break
        if newer == 0 and end > last_user:
            break
        group = messages[start:end]
        if current_hits.intersection(range(start, end)) or any(
                isinstance(m, ToolMessage) and m.name in _KEEP_TOOLS for m in group):
            continue
        absorb(candidate, group, opening=opening)
        ranges.append((start, end))
        remaining -= sum(costs[start:end])
        carrier = HumanMessage(name="context_digest", content=render(candidate, len(ranges)))
        projected = remaining + _cost(carrier)
        # 单轮可能比摘记更短。继续试下一轮，但只提交真正节省空间的方案。
        if projected < best_total:
            best_total = projected
            folded = len(ranges)
            state = _digest_state(candidate)

    if folded:
        dropped = {i for start, end in ranges[:folded] for i in range(start, end)}
        carrier = HumanMessage(name="context_digest", content=render(state, folded))
        # 命中与早期对话摘录争用硬预算时，先让摘录腾出位置。保留目标、约束和执行回执。
        if current_hits and best_total > budget and state["notes"]:
            shorter = HumanMessage(name="context_digest", content=render({**state, "notes": []}, folded))
            best_total += _cost(shorter) - _cost(carrier)
            carrier = shorter
        selected = [m for i, m in enumerate(selected) if i not in dropped]
        selected.insert(ranges[0][0], carrier)
        changes.append({"tool": "context_digest", "folded": folded, "saved": total - best_total})
        total = best_total

    return selected, report(selected, total, changes, folded)
