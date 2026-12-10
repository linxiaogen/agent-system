"""M5：custom 流 + 时间旅行（get_state_history / 回到第 N 步重跑）。"""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from cli.main import _replay, _resume
from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import NullLogger
from server.store.checkpoints import list_history, open_checkpointer, thread_config
from server.stream.translate import Translator
from server.tools import build_default_tools
from tests.test_graph import ScriptedModel


def _write_call(path: str, content: str, call_id: str = "c1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": "write_file", "args": {"path": path, "content": content}, "id": call_id}],
    )


# --------------------------------------------------------------------------- #
# custom 流：节点主动发事件
# --------------------------------------------------------------------------- #
async def test_custom_stream_carries_budget_events(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()

    model = ScriptedModel([_write_call("a.txt", "hi"), AIMessage(content="done")])
    bus_sink = MemorySink()
    bus = EventBus("run-custom", [bus_sink])
    translator = Translator(bus)
    graph = build_agent(
        model=model,
        tools=build_default_tools(str(workspace)),
        checkpointer=MemorySaver(),
        logger=NullLogger(),
    )

    state = initial_state(workspace=str(workspace), max_steps=5, task="写个文件")
    async for mode, payload in graph.astream(
        state, config={"configurable": {"thread_id": "run-custom"}},
        stream_mode=["messages", "updates", "custom"],
    ):
        translator.feed(mode, payload)

    updates = bus_sink.of_type("budget.updated")
    assert len(updates) == 2, "两次模型调用各发一条进度事件"
    assert [item.data["step"] for item in updates] == [1, 2]
    assert all(item.data["max_steps"] == 5 for item in updates)
    # 事件还是走同一条总线，seq 连续
    assert [e.seq for e in bus_sink.events] == list(range(1, len(bus_sink.events) + 1))


# --------------------------------------------------------------------------- #
# 历史列表
# --------------------------------------------------------------------------- #
async def _finish_run(db: Path, workspace: Path, run_id: str, model) -> None:
    async with open_checkpointer(db) as saver:
        graph = build_agent(
            model=model,
            tools=build_default_tools(str(workspace)),
            checkpointer=saver,
            logger=NullLogger(),
        )
        state = initial_state(workspace=str(workspace), max_steps=5, task="写个文件")
        await graph.ainvoke(state, config=thread_config(run_id))


async def test_history_lists_snapshots_oldest_first(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = tmp_path / "agent.db"

    await _finish_run(db, workspace, "run-h", ScriptedModel([_write_call("a.txt", "hi"), AIMessage("done")]))

    async with open_checkpointer(db) as saver:
        items = await list_history(saver, "run-h")

    assert len(items) >= 4
    assert [item["index"] for item in items] == list(range(len(items)))
    # 消息数随时间推进只增不减，说明顺序是「旧 → 新」
    assert [item["messages"] for item in items] == sorted(item["messages"] for item in items)
    assert items[0]["source"] == "input"
    assert all(item["checkpoint_id"] for item in items)


# --------------------------------------------------------------------------- #
# 时间旅行：回到第 N 步重跑
# --------------------------------------------------------------------------- #
async def test_replay_reruns_from_an_earlier_step(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)  # data/logs 落在临时目录
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = tmp_path / "agent.db"
    run_id = "run-timetravel"

    # 第一遍：写 a.txt，然后收尾
    await _finish_run(db, workspace, run_id, ScriptedModel([
        _write_call("a.txt", "v1"),
        AIMessage(content="第一遍完成"),
    ]))
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "v1"

    async with open_checkpointer(db) as saver:
        before = await list_history(saver, run_id)

    # 找「工具已执行、下一步该调模型」的那个快照（messages=3：人 + AI + 工具结果）
    target = next(item for item in before if item["messages"] == 3)

    # 回到那一步，换一个模型：这次写 b.txt
    result = await _replay(
        run_id,
        target["index"],
        ScriptedModel([_write_call("b.txt", "v2", "c2"), AIMessage(content="回放完成")]),
        stream=False,
        db_path=db,
    )

    assert result["final"] == "回放完成"
    assert (workspace / "b.txt").read_text(encoding="utf-8") == "v2"
    assert (workspace / "a.txt").exists(), "回放是在旧分支上开新枝，不该抹掉原来的结果"

    async with open_checkpointer(db) as saver:
        after = await list_history(saver, run_id)
    assert len(after) > len(before), "重跑应该留下新快照"

    rows = [
        json.loads(line)
        for line in (Path("data/logs") / f"{run_id}.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    types = [row["type"] for row in rows]
    assert "run.replayed" in types
    replayed = next(row for row in rows if row["type"] == "run.replayed")
    assert replayed["data"]["step"] == target["index"]
    assert replayed["data"]["checkpoint_id"] == target["checkpoint_id"]


async def test_replay_rejects_out_of_range_step(tmp_path: Path, monkeypatch) -> None:
    import typer

    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = tmp_path / "agent.db"
    await _finish_run(db, workspace, "run-oob", ScriptedModel([AIMessage(content="done")]))

    try:
        await _replay("run-oob", 999, ScriptedModel([AIMessage("x")]), stream=False, db_path=db)
    except typer.Exit as exc:
        assert exc.exit_code == 2
    else:  # pragma: no cover
        raise AssertionError("越界的 --step 应该以退出码 2 结束")


async def test_resume_still_works_without_checkpoint_id(tmp_path: Path, monkeypatch) -> None:
    """M1 的普通 resume 不能被 M5 的改动弄坏。"""
    monkeypatch.chdir(tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = tmp_path / "agent.db"
    await _finish_run(db, workspace, "run-plain", ScriptedModel([AIMessage(content="done")]))

    result = await _resume(
        "run-plain", model=ScriptedModel([AIMessage("x")]), stream=False, db_path=db
    )
    assert result["resumed"] is False, "已经跑完的 run 不该被当成可恢复"
