"""M3：``Send`` 扇出、reducer 合并、并行工具调用。

并发的验证只能看**墙钟时间**：3 路各睡 0.25s，串行要 0.75s，并发应该接近 0.25s。
所以这里的断言都是「明显小于串行总和」，留了足够余量给慢机器。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver

from cli.main import _fanout
from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.fanout import build_fanout_agent, parse_subtasks, workspace_context
from server.graph.state import initial_state
from server.obs import NullLogger
from server.tools import build_default_tools

WORKER_DELAY = 0.25


class RoutingModel:
    """按 system prompt 决定是哪个角色，因此不受 Send 的并发顺序影响。"""

    def __init__(self, subtasks: list[str] | None = None, worker_delay: float = WORKER_DELAY):
        self.subtasks = subtasks or ["梳理模块划分", "检查错误处理", "评估部署边界"]
        self.worker_delay = worker_delay
        self.roles: list[str] = []

    async def ainvoke(self, messages, **kwargs):  # noqa: ANN001, ARG002
        system = str(messages[0].content)
        human = str(messages[-1].content)

        if "任务拆分器" in system:
            self.roles.append("planner")
            return AIMessage(content=json.dumps({"subtasks": self.subtasks}, ensure_ascii=False))
        if "并行工作的子 agent" in system:
            self.roles.append("worker")
            await asyncio.sleep(self.worker_delay)
            return AIMessage(content=f"结论：{human.split('你负责的子任务：')[1].splitlines()[0]}")
        self.roles.append("reduce")
        return AIMessage(content="最终总结：三方面都没有致命问题。")


# --------------------------------------------------------------------------- #
# 扇出主流程
# --------------------------------------------------------------------------- #
async def test_fanout_splits_into_three_and_merges(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "main.py").write_text("print(1)\n", encoding="utf-8")

    model = RoutingModel()
    sink = MemorySink()
    bus = EventBus("fanout-1", [sink])
    graph = build_fanout_agent(model=model, logger=bus, n=3, checkpointer=MemorySaver())

    start = time.perf_counter()
    result = await graph.ainvoke(
        {"task": "评审这个项目的架构", "workspace": str(workspace),
         "subtasks": [], "findings": [], "summary": ""},
        config={"configurable": {"thread_id": "fanout-1"}},
    )
    elapsed = time.perf_counter() - start

    assert result["subtasks"] == ["梳理模块划分", "检查错误处理", "评估部署边界"]
    assert len(result["findings"]) == 3, "reducer 必须把 3 路结果都合并进来"
    assert {item["index"] for item in result["findings"]} == {0, 1, 2}
    assert all(item["text"].startswith("结论：") for item in result["findings"])
    assert result["summary"].startswith("最终总结")

    # 3 路各 0.25s：串行要 0.75s，并发应该接近 0.25s
    assert elapsed < 0.6, f"扇出没有并发执行，耗时 {elapsed:.2f}s"

    assert model.roles.count("worker") == 3
    assert model.roles[0] == "planner"
    assert model.roles[-1] == "reduce"

    # 事件：拆解一次、每路一条结果、汇总一次
    assert sink.types.count("fanout.planned") == 1
    assert sink.types.count("worker.result") == 3
    assert sink.types.count("fanout.joined") == 1


async def test_fanout_width_is_capped(tmp_path: Path) -> None:
    """planner 给了 4 个，--tasks 2 就只发 2 路。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    model = RoutingModel(subtasks=["a 子任务", "b 子任务", "c 子任务", "d 子任务"])

    graph = build_fanout_agent(model=model, n=2, checkpointer=MemorySaver())
    result = await graph.ainvoke(
        {"task": "随便", "workspace": str(workspace),
         "subtasks": [], "findings": [], "summary": ""},
        config={"configurable": {"thread_id": "fanout-2"}},
    )

    assert len(result["subtasks"]) == 2
    assert len(result["findings"]) == 2


# --------------------------------------------------------------------------- #
# 解析与上下文（纯函数，单独钉住）
# --------------------------------------------------------------------------- #
def test_parse_subtasks_handles_common_shapes() -> None:
    fallback = "原任务"
    assert parse_subtasks('{"subtasks": ["甲", "乙"]}', limit=3, fallback=fallback) == ["甲", "乙"]
    assert parse_subtasks('["甲", "乙", "丙"]', limit=2, fallback=fallback) == ["甲", "乙"]
    assert parse_subtasks("1. 甲\n2. 乙\n3. 丙", limit=3, fallback=fallback) == ["甲", "乙", "丙"]
    assert parse_subtasks("- 甲\n- 乙", limit=3, fallback=fallback) == ["甲", "乙"]

    # 解析不出来就退化成「一个子任务」：宁可少拆，也不要拆坏
    assert parse_subtasks("我觉得这个任务不用拆。", limit=3, fallback=fallback) == [fallback]
    assert parse_subtasks("", limit=3, fallback=fallback) == [fallback]


def test_workspace_context_shows_files_and_readme(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "README.md").write_text("# demo\n\n说明文字\n", encoding="utf-8")
    (workspace / "a.py").write_text("x = 1\n", encoding="utf-8")
    (workspace / ".venv").mkdir()
    (workspace / ".venv" / "junk.py").write_text("noise\n", encoding="utf-8")

    context = workspace_context(str(workspace))
    assert "a.py" in context
    assert "《README 节选》" in context
    assert "说明文字" in context
    assert "junk.py" not in context, ".venv 这类目录不该出现在概览里"


# --------------------------------------------------------------------------- #
# 并行工具调用（ToolNode 对一条消息里的多个调用并发执行）
# --------------------------------------------------------------------------- #
@tool
def sleepy(seconds: float) -> str:
    """睡一会儿，用来观察并发。"""
    time.sleep(seconds)
    return f"slept {seconds}"


async def test_parallel_tool_calls_run_concurrently(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    class TwoCalls:
        def __init__(self) -> None:
            self.calls = 0

        def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ARG002
            return self

        async def ainvoke(self, messages, **kwargs):  # noqa: ANN001, ARG002
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "sleepy", "args": {"seconds": 0.4}, "id": "c1"},
                        {"name": "sleepy", "args": {"seconds": 0.4}, "id": "c2"},
                    ],
                )
            return AIMessage(content="done")

    graph = build_agent(
        model=TwoCalls(),
        tools=[sleepy],
        checkpointer=MemorySaver(),
        logger=NullLogger(),
    )
    state = initial_state(workspace=str(workspace), max_steps=5)
    state["messages"] = [HumanMessage(content="并行睡一下")]

    start = time.perf_counter()
    result = await graph.ainvoke(state, config={"configurable": {"thread_id": "par-1"}})
    elapsed = time.perf_counter() - start

    tool_messages = [m for m in result["messages"] if m.type == "tool"]
    assert len(tool_messages) == 2
    # 两次 0.4s：串行 0.8s，并发≈0.4s
    assert elapsed < 0.7, f"ToolNode 没有并发执行，耗时 {elapsed:.2f}s"


# --------------------------------------------------------------------------- #
# CLI 接线
# --------------------------------------------------------------------------- #
async def test_cli_fanout_writes_events(tmp_path: Path, monkeypatch) -> None:
    from evals.context_stats import load

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_CONTEXT_STATS", str(tmp_path / "stats.jsonl"))
    workspace = tmp_path / "ws"
    workspace.mkdir()

    result = await _fanout("评审这个项目的架构", workspace, 3, RoutingModel())

    assert result["final"].startswith("最终总结")
    assert len(result["findings"]) == 3

    log = Path("data/logs") / f"{result['run_id']}.jsonl"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    types = [row["type"] for row in rows]
    assert types[0] == "run.started"
    assert rows[0]["data"]["mode"] == "fanout"
    assert types.count("worker.result") == 3
    assert types[-1] == "run.finished"
    assert [row["seq"] for row in rows] == list(range(1, len(rows) + 1))
    [row] = load()
    assert row["mode"] == "fanout" and row["steps"] == 5
    assert row["peak_after"] > 0
