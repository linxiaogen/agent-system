"""翻译层测试：LangGraph 的流形状 → 领域事件。

这一层是唯一允许 import 框架消息类型的地方，所以它的行为要钉死：
事件顺序、``seq`` 连续、工具结果的结构化字段。
"""

from __future__ import annotations

from pathlib import Path

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import NullLogger
from server.stream.translate import Translator
from server.tools import build_default_tools


def _bus() -> tuple[EventBus, MemorySink]:
    sink = MemorySink()
    bus = EventBus("run-test", [sink])
    return bus, sink


def test_feed_translates_stream_shapes() -> None:
    bus, sink = _bus()
    translator = Translator(bus)

    # 1) messages 流：模型 token 增量 → msg.delta
    translator.feed("messages", (AIMessageChunk(content="你好"), {"langgraph_node": "agent"}))
    # 2) messages 流里混进来的 ToolMessage 必须被忽略（工具输出走 updates 分支）
    translator.feed(
        "messages",
        (ToolMessage(content="工具输出", tool_call_id="c1", name="read_file"), {}),
    )
    # 3) updates 流：agent 节点产出工具调用意图
    translator.feed(
        "updates",
        {"agent": {"messages": [AIMessage(
            content="",
            tool_calls=[{"name": "read_file", "args": {"path": "a.txt"}, "id": "c1"}],
        )]}},
    )
    # 4) updates 流：tools 节点回报结果（带结构化 artifact）
    translator.feed(
        "updates",
        {"tools": {"messages": [ToolMessage(
            content="已写入 a.txt（3 字符）",
            tool_call_id="c1",
            name="write_file",
            artifact={
                "ok": True,
                "duration_ms": 1.5,
                "path": "a.txt",
                "diff": "--- a/a.txt\n+++ b/a.txt\n@@ -0,0 +1 @@\n+abc",
            },
        )]}},
    )

    assert sink.types == [
        "msg.delta",
        "msg.completed",
        "tool.call",
        "tool.result",
        "artifact.created",
    ]
    assert [e.seq for e in sink.events] == [1, 2, 3, 4, 5]

    delta = sink.of_type("msg.delta")[0]
    assert delta.data["text"] == "你好"

    call = sink.of_type("tool.call")[0]
    assert call.data == {"call_id": "c1", "name": "read_file", "args": {"path": "a.txt"}}

    result = sink.of_type("tool.result")[0]
    assert result.data["ok"] is True
    assert result.data["duration_ms"] == 1.5
    assert result.data["output"].startswith("已写入")

    artifact = sink.of_type("artifact.created")[0]
    assert artifact.data["path"] == "a.txt"
    assert artifact.data["kind"] == "file"
    assert artifact.data["diff"].startswith("--- a/a.txt")


def test_error_tool_result_is_marked_not_ok() -> None:
    """没有 artifact 时靠 ``ERROR:`` 前缀判断成败——模型靠它决定要不要重试。"""
    bus, sink = _bus()
    translator = Translator(bus)

    translator.feed(
        "updates",
        {"tools": {"messages": [ToolMessage(
            content="ERROR: 文件不存在：a.txt", tool_call_id="c9", name="read_file",
        )]}},
    )

    assert sink.types == ["tool.result"]
    assert sink.events[0].data["ok"] is False


def test_final_text_only_from_answer_without_tool_calls() -> None:
    bus, _sink = _bus()
    translator = Translator(bus)

    translator.feed("updates", {"agent": {"messages": [AIMessage(
        content="我准备读文件",
        tool_calls=[{"name": "read_file", "args": {"path": "a"}, "id": "c1"}],
    )]}})
    assert translator.final_text == ""

    translator.feed("updates", {"agent": {"messages": [AIMessage(content="全部通过")]}})
    assert translator.final_text == "全部通过"


async def test_translate_real_graph_run(tmp_path: Path) -> None:
    """跑真图（假模型驱动），确认事件流能覆盖一轮完整的 ReAct。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()

    from tests.test_graph import ScriptedModel

    model = ScriptedModel([
        AIMessage(content="", tool_calls=[{
            "name": "write_file",
            "args": {"path": "hello.txt", "content": "hi"},
            "id": "c1",
        }]),
        AIMessage(content="done"),
    ])
    bus, sink = _bus()
    translator = Translator(bus)
    graph = build_agent(
        model=model,
        tools=build_default_tools(str(workspace)),
        checkpointer=MemorySaver(),
        logger=NullLogger(),
    )

    state = initial_state(workspace=str(workspace), max_steps=5, task="创建 hello.txt")
    async for mode, payload in graph.astream(
        state, config={"configurable": {"thread_id": "t-1"}}, stream_mode=["messages", "updates"]
    ):
        translator.feed(mode, payload)

    assert "tool.call" in sink.types
    assert "tool.result" in sink.types
    assert "artifact.created" in sink.types
    assert translator.final_text == "done"
    assert [e.seq for e in sink.events] == list(range(1, len(sink.events) + 1))
    assert (workspace / "hello.txt").read_text(encoding="utf-8") == "hi"
