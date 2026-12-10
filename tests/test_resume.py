"""M1：checkpointer 持久化与恢复。

验收标准就是 DESIGN.md §11 那句「杀进程重启，run 继续」。这里用两次独立的
SQLite 连接模拟两个进程：第一个跑到一半就停（等价于被 kill），第二个只拿到
``thread_id`` 就把剩下的步骤跑完。
"""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from cli.main import _resume
from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import NullLogger
from server.store.checkpoints import open_checkpointer, read_state, thread_config
from server.tools import build_default_tools
from tests.test_graph import ScriptedModel

RUN_ID = "20261210-000000-crash1"
TOOL_CALL = AIMessage(
    content="",
    tool_calls=[{
        "name": "write_file",
        "args": {"path": "hello.txt", "content": "hi from agent"},
        "id": "c1",
    }],
)


async def _phase_a(db: Path, workspace: Path) -> None:
    """进程 A：跑完 agent 节点就「被杀」，工具还没执行。"""
    async with open_checkpointer(db) as saver:
        graph = build_agent(
            model=ScriptedModel([TOOL_CALL]),
            tools=build_default_tools(str(workspace)),
            checkpointer=saver,
            logger=NullLogger(),
            interrupt_after=["agent"],
        )
        state = initial_state(workspace=str(workspace), max_steps=5, task="建个文件")
        async for _ in graph.astream(
            state, config=thread_config(RUN_ID), stream_mode="updates"
        ):
            pass


async def test_run_survives_process_restart(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = tmp_path / "agent.db"

    await _phase_a(db, workspace)
    # 进程 A 死了：工具没跑，文件不存在
    assert not (workspace / "hello.txt").exists()

    # 进程 B：全新的连接、全新的图、全新的模型，只知道 thread_id
    async with open_checkpointer(db) as saver:
        assert (await read_state(saver, RUN_ID))["workspace"] == str(workspace)
        graph = build_agent(
            model=ScriptedModel([AIMessage(content="搞定了")]),
            tools=build_default_tools(str(workspace)),
            checkpointer=saver,
            logger=NullLogger(),
        )
        before = await graph.aget_state(thread_config(RUN_ID))
        assert before.next == ("tools",), "进程 A 必须停在工具执行之前"

        # input 传 None = 从 checkpoint 接着跑，而不是从头来
        result = await graph.ainvoke(None, config=thread_config(RUN_ID))

    assert (workspace / "hello.txt").read_text(encoding="utf-8") == "hi from agent"
    assert result["messages"][-1].content == "搞定了"

    async with open_checkpointer(db) as saver:
        # 预算跨重启累计：进程 A 用了 1 步，进程 B 接着数到 2，没有被重置
        assert (await read_state(saver, RUN_ID))["budget"]["steps_used"] == 2


async def test_read_state_unknown_thread_returns_none(tmp_path: Path) -> None:
    async with open_checkpointer(tmp_path / "agent.db") as saver:
        assert await read_state(saver, "nope") is None


async def test_resume_via_cli_continues_and_keeps_seq(tmp_path: Path, monkeypatch) -> None:
    """CLI 的 ``agent resume``：接着跑完，并且事件 ``seq`` 从旧日志续上。"""
    monkeypatch.chdir(tmp_path)  # data/ 落在临时目录
    workspace = tmp_path / "ws"
    workspace.mkdir()
    db = tmp_path / "agent.db"

    await _phase_a(db, workspace)
    assert not (workspace / "hello.txt").exists()

    # 假装上一台进程留下了 2 条事件
    log = Path("data/logs") / f"{RUN_ID}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        json.dumps({"run_id": RUN_ID, "seq": 1, "type": "run.started", "data": {}}) + "\n"
        + json.dumps({"run_id": RUN_ID, "seq": 2, "type": "msg.completed", "data": {}}) + "\n",
        encoding="utf-8",
    )

    result = await _resume(
        RUN_ID,
        model=ScriptedModel([AIMessage(content="搞定了")]),
        stream=False,
        db_path=db,
    )

    assert result["resumed"] is True
    assert result["final"] == "搞定了"
    assert (workspace / "hello.txt").read_text(encoding="utf-8") == "hi from agent"

    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    fresh = rows[2:]
    assert fresh[0]["type"] == "run.resumed"
    assert [r["seq"] for r in fresh] == list(range(3, 3 + len(fresh)))
    assert fresh[-1]["type"] == "run.finished"

    # 再恢复一次：已经跑完，不该重跑
    again = await _resume(
        RUN_ID,
        model=ScriptedModel([AIMessage(content="不该出现")]),
        stream=False,
        db_path=db,
    )
    assert again["resumed"] is False


async def test_resume_unknown_run_exits(tmp_path: Path, monkeypatch) -> None:
    import typer

    monkeypatch.chdir(tmp_path)
    try:
        await _resume("does-not-exist", model=ScriptedModel([AIMessage(content="x")]), db_path=tmp_path / "agent.db")
    except typer.Exit as exc:
        assert exc.exit_code == 2
    else:  # pragma: no cover - 必须退出
        raise AssertionError("不存在的 run_id 应该以退出码 2 结束")
