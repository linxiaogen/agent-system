"""条件边：决定 agent 节点之后往哪走。

学习要点（M0）：条件边返回的是**节点名字符串**，LangGraph 用映射表翻译成目标节点。
把映射表写全（包括 END），比返回裸字符串更好读，也能避免拼写错误。
"""

from __future__ import annotations

from typing import Literal

from langchain_core.messages import AIMessage
from langgraph.graph import END

from server.graph.state import AgentState

Route = Literal["tools", "__end__"]


def route_after_agent(state: AgentState) -> Route:
    """有工具调用就去执行工具，否则结束。"""
    last = state["messages"][-1] if state["messages"] else None
    if isinstance(last, AIMessage) and last.tool_calls:
        return "tools"
    return END
