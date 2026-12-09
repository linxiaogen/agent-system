"""图状态定义。

学习要点（M0）：State 是 LangGraph 的核心。
- 每个字段都可以被 reducer 修饰
- ``messages`` 用 ``add_messages``：节点返回的新消息是**追加**，不是覆盖
- 其他字段没有 reducer：后写的值**覆盖**先写的（所以 budget 要整份返回）
"""

from __future__ import annotations

from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class Budget(TypedDict):
    """步数预算。没有 reducer，节点必须返回完整的新 dict。"""

    max_steps: int
    steps_used: int


class AgentState(TypedDict):
    """整个图的共享状态。

    注意 ``workspace`` 这类不可变配置也放在 State 里：节点读它不需要额外参数，
    而且 checkpoint 会把它们一起快照下来，恢复时不用重新注入。
    """

    messages: Annotated[list[AnyMessage], add_messages]
    workspace: str
    budget: Budget


def initial_state(*, workspace: str, max_steps: int) -> dict:
    """构造一次 run 的初始状态。"""
    return {
        "messages": [],
        "workspace": workspace,
        "budget": {"max_steps": max_steps, "steps_used": 0},
    }
