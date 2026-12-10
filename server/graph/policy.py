"""审批策略：哪些工具调用必须先问人（对应 DESIGN.md §9 的安全表）。

M0 的唯一安全边界是 fs 工具的路径沙箱——它们碰不到工作区外面。但 ``run_command``
是 ``shell=True``、继承完整环境变量、能联网，等于无约束的 RCE。所以在 Web 暴露
之前，M2 先把它守住：**命中危险模式的命令一律挂起等审批**。

策略保持「少而明确」：宁可漏一点，也不要造一张假的安全感——真正要跑不可信代码
时需要容器隔离（DESIGN.md §9 最后一行），这里只是防手滑与防误操作。
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AIMessage

#: (正则, 给用户看的理由)。顺序敏感：先匹配到哪个就用哪个理由。
DANGEROUS_PATTERNS: list[tuple[str, str]] = [
    (
        r"\b(pip|pip3)\s+install\b|\bpython\w*\s+-m\s+pip\s+install\b"
        r"|\buv\s+(add|pip\s+install)\b|\bpoetry\s+add\b|\bnpm\s+(i|install)\b",
        "安装依赖",
    ),
    (
        r"\brm\s+-[a-z]*[rf]|\bRemove-Item\b[^|;]*-Recurse|\brmdir\s+/s\b"
        r"|\bdel\s+/[sq]\b|\bgit\s+clean\s+-[a-z]*f",
        "删除文件或目录",
    ),
    (
        # 真机踩过：rm 失败后模型改用 python -c os.remove 绕过审批。
        # 只匹配"解释器 + 删除调用"同现的情况，避免 grep os.remove 被误拦。
        r"(?s)\bpython\w*\s+-c\b.*\b(os\.(remove|unlink|rmdir)|shutil\.rmtree)\b"
        r"|\bnode\s+-e\b.*\b(unlinkSync|unlink|rmSync|rmdirSync|rimraf)\b",
        "用脚本解释器删除文件",
    ),
    (
        r"\bgit\s+(push|reset\s+--hard|checkout\s+--\s+\.)",
        "改写远端或丢弃本地改动",
    ),
    (
        r"\b(curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|ssh|scp|nc|telnet)\b",
        "访问网络",
    ),
    (r"\b(shutdown|reboot|Stop-Computer|Restart-Computer)\b", "操作系统电源状态"),
]


def approval_reason(call: dict[str, Any]) -> str | None:
    """这次工具调用要不要审批？要就返回理由，不要返回 ``None``。"""
    if call.get("name") != "run_command":
        return None
    args = call.get("args") or {}
    command = str(args.get("command") or "")
    if not command:
        return None
    for pattern, reason in DANGEROUS_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return f"{reason}：{command.strip()}"
    return None


def pending_tool_calls(state: dict[str, Any]) -> list[dict[str, Any]]:
    """取出最后一条 AI 消息里等待执行的工具调用（已经是「我们自己的」结构）。"""
    messages = state.get("messages") or []
    last = messages[-1] if messages else None
    if not (isinstance(last, AIMessage) and last.tool_calls):
        return []
    return [
        {
            "call_id": call.get("id"),
            "name": call.get("name"),
            "args": call.get("args") or {},
        }
        for call in last.tool_calls
    ]


#: 这些回答算「批准」；其余一律按拒绝处理
APPROVED_WORDS = frozenset({"approve", "approved", "allow", "allowed", "yes", "ok", "true"})


def decision_status(decision: Any) -> str:
    """把用户/前端的回答归一成 ``approved`` 或 ``denied``。

    默认 **拒绝**：拿不准的回答（None、空串、乱码 dict）都不该放行危险操作。
    """
    if isinstance(decision, dict):
        verdict = str(
            decision.get("type") or decision.get("status") or decision.get("decision") or ""
        ).lower()
        return "approved" if verdict in APPROVED_WORDS else "denied"
    if decision is True:
        return "approved"
    return "denied"
