"""M2：审批（gate + interrupt）与反问（ask_user）。

两件事都要证明：危险操作**真的停下来**了，以及**批准后真的执行 / 拒绝后真的不执行**。
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
import typer
from langchain_core.messages import AIMessage
from langgraph.types import Command

from cli.main import _resume
from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.policy import APPROVED_WORDS, approval_reason, decision_status
from server.graph.state import initial_state
from server.obs import NullLogger
from server.store.checkpoints import open_checkpointer, thread_config
from server.stream.translate import Translator
from server.tools import build_default_tools
from tests.test_graph import ScriptedModel

# 命中「删除文件」规则，但目标不存在：真的执行了也没有副作用。
# 特意不用 `git push` —— 测试的 workspace 在仓库内部，那会碰真实的 remote。
DANGEROUS_COMMAND = "rm -rf nothing-here.txt"


def _dangerous_call() -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{
            "name": "run_command",
            "args": {"command": DANGEROUS_COMMAND, "timeout": 10},
            "id": "c1",
        }],
    )


# --------------------------------------------------------------------------- #
# 策略单测
# --------------------------------------------------------------------------- #
def test_policy_flags_dangerous_commands() -> None:
    dangerous = [
        "pip install requests",
        "python -m pip install requests",
        "rm -rf src",
        "Remove-Item build -Recurse",
        "git push origin main",
        "curl https://example.com",
        "ssh host",
        # 真机踩过：rm 失败后模型改用 python -c 删同样的文件，绕过了审批
        'python -c "import os; os.remove(\'a.txt\')"',
        "python3 -c \"import shutil; shutil.rmtree('build')\"",
        "node -e \"require('fs').unlinkSync('a.txt')\"",
    ]
    for command in dangerous:
        assert approval_reason({"name": "run_command", "args": {"command": command}}), command

    safe = [
        "python -m pytest -q",
        "ls",
        "git status",
        "python calculator.py",
        # 只是读代码，没有执行删除：不能误拦
        "grep -r 'os.remove' server/",
        'python -c "print(1)"',
    ]
    for command in safe:
        assert approval_reason({"name": "run_command", "args": {"command": command}}) is None, command

    # 文件工具本来就被路径沙箱关住了，不需要审批
    assert approval_reason({"name": "write_file", "args": {"path": "a.txt"}}) is None


def test_unknown_decision_defaults_to_deny() -> None:
    for word in APPROVED_WORDS:
        assert decision_status({"type": word}) == "approved", word
    assert decision_status({"type": "deny"}) == "denied"
    assert decision_status({"type": "reject"}) == "denied"
    assert decision_status(None) == "denied"
    assert decision_status("随便说点什么") == "denied"


# --------------------------------------------------------------------------- #
# 图级：挂起 → 批准 / 拒绝
# --------------------------------------------------------------------------- #
@asynccontextmanager
async def _paused_graph(tmp_path: Path, replies: list[AIMessage], run_id: str = "run-gate"):
    """跑一张图直到它挂起，把图交出去继续用。"""
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    sink = MemorySink()
    bus = EventBus(run_id, [sink])
    translator = Translator(bus)

    async with open_checkpointer(tmp_path / "agent.db") as saver:
        graph = build_agent(
            model=ScriptedModel(replies),
            tools=build_default_tools(str(workspace)),
            checkpointer=saver,
            logger=bus,
        )
        state = initial_state(workspace=str(workspace), max_steps=5, task="跑一下")
        async for mode, payload in graph.astream(
            state, config=thread_config(run_id), stream_mode=["messages", "updates"]
        ):
            translator.feed(mode, payload)
        yield graph, sink


async def test_dangerous_call_pauses_and_runs_after_approval(tmp_path: Path) -> None:
    async with _paused_graph(tmp_path, [_dangerous_call(), AIMessage(content="跑完了")]) as (
        graph,
        sink,
    ):
        snapshot = await graph.aget_state(thread_config("run-gate"))
        assert snapshot.next == ("gate",), "危险调用必须先停在 gate，不能直接进 tools"
        assert snapshot.values["budget"]["steps_used"] == 1

        # 还没执行：消息里没有任何 ToolMessage
        assert not [m for m in snapshot.values["messages"] if m.type == "tool"]
        assert "approval.requested" in sink.types
        requested = sink.of_type("approval.requested")[0]
        assert requested.data["calls"][0]["name"] == "run_command"
        assert "删除文件" in requested.data["reason"]

        result = await graph.ainvoke(
            Command(resume={"type": "approve"}), config=thread_config("run-gate")
        )

    assert result["messages"][-1].content == "跑完了"
    tool_messages = [m for m in result["messages"] if m.type == "tool"]
    assert tool_messages, "批准之后工具必须真的执行"
    assert tool_messages[0].name == "run_command"
    # 我们的 shell 工具固定用这个格式回报，看到它就说明命令真的跑了
    assert str(tool_messages[0].content).startswith("exit_code:")

    assert result["approvals"][-1]["status"] == "approved"
    assert "approval.resolved" in sink.types


async def test_denied_call_never_runs_and_agent_replans(tmp_path: Path) -> None:
    async with _paused_graph(
        tmp_path, [_dangerous_call(), AIMessage(content="好，我改用只读命令")]
    ) as (graph, sink):
        result = await graph.ainvoke(
            Command(resume={"type": "deny"}), config=thread_config("run-gate")
        )

    assert result["messages"][-1].content == "好，我改用只读命令"
    tool_messages = [m for m in result["messages"] if m.type == "tool"]
    assert len(tool_messages) == 1, "拒绝时只该有一条「被拒」的回执"
    assert str(tool_messages[0].content).startswith("ERROR: 用户拒绝")
    assert result["approvals"][-1]["status"] == "denied"

    # 被拒的命令绝不能出现在 tool.result 里（它压根没执行）
    assert "tool.result" not in sink.types


# --------------------------------------------------------------------------- #
# 反问
# --------------------------------------------------------------------------- #
async def test_ask_user_pauses_and_answers(tmp_path: Path) -> None:
    ask = AIMessage(
        content="",
        tool_calls=[{
            "name": "ask_user",
            "args": {"question": "项目叫什么名字？"},
            "id": "c9",
        }],
    )
    async with _paused_graph(tmp_path, [ask, AIMessage(content="好的，用 demo")]) as (graph, sink):
        snapshot = await graph.aget_state(thread_config("run-gate"))
        assert snapshot.next == ("tools",), "反问是在工具里 interrupt 的"
        assert "ask.requested" in sink.types
        assert sink.of_type("ask.requested")[0].data["question"] == "项目叫什么名字？"

        result = await graph.ainvoke(Command(resume="demo"), config=thread_config("run-gate"))

    tool_messages = [m for m in result["messages"] if m.type == "tool"]
    assert tool_messages[0].content == "用户回答：demo"
    assert result["messages"][-1].content == "好的，用 demo"


# --------------------------------------------------------------------------- #
# CLI：审批从 resume 里给
# --------------------------------------------------------------------------- #
async def _paused_run(tmp_path: Path, run_id: str) -> Path:
    """模拟「进程 A 停在审批上」留下的 checkpoint。"""
    db = tmp_path / "agent.db"
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    async with open_checkpointer(db) as saver:
        graph = build_agent(
            model=ScriptedModel([_dangerous_call()]),
            tools=build_default_tools(str(workspace)),
            checkpointer=saver,
            logger=NullLogger(),
        )
        state = initial_state(workspace=str(workspace), max_steps=5, task="跑一下")
        async for _ in graph.astream(
            state, config=thread_config(run_id), stream_mode="updates"
        ):
            pass
    return db


async def test_cli_resume_approve_executes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    db = await _paused_run(tmp_path, "run-cli-approve")

    result = await _resume(
        "run-cli-approve",
        model=ScriptedModel([AIMessage(content="done")]),
        stream=False,
        db_path=db,
        decision={"type": "approve"},
    )

    assert result["final"] == "done"
    assert result["pending"] is None
    log = Path("data/logs") / "run-cli-approve.jsonl"
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    types = [row["type"] for row in rows]
    assert "approval.resolved" in types
    assert rows[-1]["type"] == "run.finished"
    assert [row["seq"] for row in rows] == list(range(1, len(rows) + 1))


async def test_cli_resume_without_decision_waits(tmp_path: Path, monkeypatch) -> None:
    """只查状态不给决定：报告还在等人，退出码 3，不推进状态。"""
    monkeypatch.chdir(tmp_path)
    db = await _paused_run(tmp_path, "run-cli-wait")

    with pytest.raises(typer.Exit) as excinfo:
        await _resume(
            "run-cli-wait",
            model=ScriptedModel([AIMessage(content="不该跑")]),
            stream=False,
            db_path=db,
        )
    assert excinfo.value.exit_code == 3

    # 状态没被推进：再查一次还是停在 gate
    async with open_checkpointer(db) as saver:
        graph = build_agent(
            model=ScriptedModel([AIMessage(content="不该跑")]),
            tools=build_default_tools(str(tmp_path / "ws")),
            checkpointer=saver,
            logger=NullLogger(),
        )
        snapshot = await graph.aget_state(thread_config("run-cli-wait"))
        assert snapshot.next == ("gate",)
