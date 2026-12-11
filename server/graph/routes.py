"""条件边：决定每一步往哪走。

M0 只有一条判断（有工具调用就去执行，否则结束）；M2 多了一条**安全**判断：
命中危险模式的调用先绕到 ``gate`` 节点等审批，而不是直接执行。

学习要点（M0）：条件边返回的是**节点名字符串**，LangGraph 用映射表翻译成目标节点。
把映射表写全（包括 END），比返回裸字符串更好读，也能避免拼写错误。
"""

from __future__ import annotations

from typing import Literal

from langgraph.graph import END

from server.graph.policy import approval_reason, pending_tool_calls
from server.graph.state import AgentState

Route = Literal["tools", "gate", "__end__"]


def route_after_agent(state: AgentState, *, has_command: bool = True) -> Route:
    """有工具调用就去执行工具；危险调用先过 gate；否则结束。"""
    calls = pending_tool_calls(state)
    if not calls:
        return END
    if has_command and any(approval_reason(call) for call in calls):
        return "gate"
    return "tools"


def route_after_gate(state: AgentState) -> Literal["tools", "agent"]:
    """审批通过就执行工具，被拒绝就回到 agent 让它换个办法。

    整个消息里的调用**一起决定**：批准=全跑，拒绝=全不跑。这样比逐个审批简单，
    也避免「批了一半」导致的半吊子状态。
    """
    approvals = state.get("approvals") or []
    if approvals and approvals[-1].get("status") == "approved":
        return "tools"
    return "agent"
