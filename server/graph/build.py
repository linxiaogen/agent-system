"""图的装配。

这是整个项目「唯一知道图长什么样」的地方。M1 加 checkpointer、M2 插审批节点，
都只改这个文件 + nodes/routes。
"""

from __future__ import annotations

from typing import Any

from langchain_core.tools import BaseTool
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode

from server.graph.nodes import SYSTEM_PROMPT, make_call_model
from server.graph.routes import route_after_agent
from server.graph.state import AgentState
from server.obs import NullLogger


def build_agent(
    *,
    model: Any,
    tools: list[BaseTool],
    system_prompt: str = SYSTEM_PROMPT,
    checkpointer: Any | None = None,
    logger: Any | None = None,
):
    """装配并编译 agent 图。

    Args:
        model: 任意有 ``ainvoke`` 且支持 ``bind_tools`` 的聊天模型（真实或假模型）。
        tools: 工具列表。
        checkpointer: M0 传 None 或在内存里；M1 换 AsyncSqliteSaver。
        logger: 实现 ``.log(event, **data)`` 的对象。
    """
    logger = logger or NullLogger()

    # 工具绑定放在这里，调用方不用操心：真实模型会走原生 function calling，
    # 假模型（测试用）实现一个返回自身的 bind_tools 即可。
    bound_model = model.bind_tools(tools) if (tools and hasattr(model, "bind_tools")) else model

    builder = StateGraph(AgentState)
    builder.add_node("agent", make_call_model(model=bound_model, logger=logger,
                                             system_prompt=system_prompt))
    builder.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    builder.add_edge(START, "agent")
    builder.add_conditional_edges(
        "agent",
        route_after_agent,
        {"tools": "tools", END: END},
    )
    builder.add_edge("tools", "agent")

    return builder.compile(checkpointer=checkpointer)
