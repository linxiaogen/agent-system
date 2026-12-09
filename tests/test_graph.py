"""M0 的端到端测试：不调用真实模型，用脚本化的假模型验证整张图。

这是「不需要 API key 也能证明图是通的」的那一层。
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import NullLogger
from server.tools import build_default_tools


class ScriptedModel:
    """按顺序返回预设回复的假模型。

    只需要实现两个方法：``bind_tools``（被 build_agent 调用）和 ``ainvoke``。
    """

    def __init__(self, replies: list[AIMessage]) -> None:
        self._replies = list(replies)
        self.calls = 0
        self.seen: list[list] = []

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ARG002
        return self

    async def ainvoke(self, messages, **kwargs):  # noqa: ANN001, ARG002
        self.seen.append(list(messages))
        index = min(self.calls, len(self._replies) - 1)
        self.calls += 1
        return self._replies[index]


def _tool_call(name: str, args: dict, call_id: str = "call_1") -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def _config(thread: str = "t-1") -> dict:
    return {"configurable": {"thread_id": thread}, "recursion_limit": 20}


async def test_agent_writes_file_then_finishes(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    model = ScriptedModel([
        _tool_call("write_file", {"path": "hello.txt", "content": "hi there"}),
        AIMessage(content="done"),
    ])
    graph = build_agent(
        model=model,
        tools=build_default_tools(str(workspace)),
        checkpointer=MemorySaver(),
        logger=NullLogger(),
    )

    state = initial_state(workspace=str(workspace), max_steps=10)
    state["messages"] = [HumanMessage(content="创建 hello.txt")]

    result = await graph.ainvoke(state, config=_config())

    assert (workspace / "hello.txt").read_text(encoding="utf-8") == "hi there"
    assert result["messages"][-1].content == "done"
    assert result["budget"]["steps_used"] == 2
    # 系统提示 + 用户消息 + 工具调用 + 工具结果，说明 ToolNode 真的跑了
    assert any(getattr(m, "type", "") == "tool" for m in result["messages"])


async def test_budget_stops_the_loop(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    # 永远要求调工具；靠预算把它拦住
    model = ScriptedModel([_tool_call("list_files", {"path": "."})])
    graph = build_agent(
        model=model,
        tools=build_default_tools(str(workspace)),
        checkpointer=MemorySaver(),
        logger=NullLogger(),
    )

    state = initial_state(workspace=str(workspace), max_steps=1)
    state["messages"] = [HumanMessage(content="无限循环")]

    result = await graph.ainvoke(state, config=_config("t-2"))

    assert result["budget"]["steps_used"] == 1
    assert "步数上限" in str(result["messages"][-1].content)


async def test_system_prompt_carries_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    model = ScriptedModel([AIMessage(content="ok")])
    graph = build_agent(
        model=model,
        tools=build_default_tools(str(workspace)),
        checkpointer=MemorySaver(),
        logger=NullLogger(),
    )

    state = initial_state(workspace=str(workspace), max_steps=3)
    state["messages"] = [HumanMessage(content="hi")]
    await graph.ainvoke(state, config=_config("t-3"))

    system_message = model.seen[0][0]
    assert system_message.type == "system"
    assert str(workspace) in system_message.content
