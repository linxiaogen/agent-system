"""图状态定义。

学习要点（M0）：State 是 LangGraph 的核心。
- 每个字段都可以被 reducer 修饰
- ``messages`` 用 ``add_messages``：节点返回的新消息是**追加**，不是覆盖
- 其他字段没有 reducer：后写的值**覆盖**先写的（所以 budget 要整份返回）
"""

from __future__ import annotations

from typing import Annotated, NotRequired, TypedDict

from langchain_core.messages import AnyMessage, HumanMessage
from langgraph.graph.message import add_messages


class Budget(TypedDict):
    """预算。没有 reducer，节点必须返回完整的新 dict。

    ``max_tokens <= 0`` 表示不限制 token（只按步数停）。
    """

    max_steps: int
    steps_used: int
    max_tokens: int
    tokens_used: int


class AgentState(TypedDict):
    """整个图的共享状态。

    注意 ``workspace`` 这类不可变配置也放在 State 里：节点读它不需要额外参数，
    而且 checkpoint 会把它们一起快照下来，恢复时不用重新注入。
    """

    messages: Annotated[list[AnyMessage], add_messages]
    workspace: str
    selected_files: NotRequired[list[str]]
    budget: Budget
    approvals: list[dict]
    """审批记录。没有 reducer：gate 节点自己把新记录拼上去（DESIGN.md §5）。"""

    digest: NotRequired[dict]
    """被折叠掉的历史的确定性摘记（目标 / 读过 / 改过 / 执行过 / 失败过）。

    没有 reducer：每次压缩返回整份新的。它让"发给模型的上下文"有界，
    而会话本身仍然完整地留在 ``messages`` 里。
    """


def initial_state(
    *,
    workspace: str,
    max_steps: int,
    max_tokens: int = 0,
    task: str | None = None,
) -> dict:
    """构造一次 run 的初始状态。

    ``task`` 给了就把用户消息一起放进 ``messages``：让调用方（CLI / 将来的 Web）
    不必自己 import LangChain 的消息类型。
    """
    return {
        "messages": [HumanMessage(content=task)] if task else [],
        "workspace": workspace,
        "budget": {
            "max_steps": max_steps,
            "steps_used": 0,
            "max_tokens": max_tokens,
            "tokens_used": 0,
        },
        "approvals": [],
        "digest": {},
    }
