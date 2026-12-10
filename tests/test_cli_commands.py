"""typer 层的测试：参数解析、校验、退出码。

为什么单独一组：``test_cli.py`` 直接调 ``_run()``，绕开了 typer。而「``-n 99`` 应该
被拒绝」「``--run-id`` 撞车要报错」这类问题只有经过参数解析才暴露得出来。

这里用 ``CliRunner`` 在进程内跑命令，并把 ``make_model`` 换成假模型，
所以**不需要 API key、不打网络**。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from typer.testing import CliRunner

from cli.main import app
from tests.test_graph import ScriptedModel

runner = CliRunner()

COMMANDS = ["run", "resume", "fanout", "team", "history", "replay", "web", "doctor"]


@pytest.fixture()
def workspace(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.chdir(tmp_path)  # data/ 与日志都落在临时目录
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


@pytest.fixture()
def fake_model(monkeypatch) -> None:
    """把构造模型的入口换成假模型：不需要 key，也不联网。"""
    monkeypatch.setattr(
        "cli.main.make_model",
        lambda override=None: ScriptedModel([AIMessage(content="好的")]),
    )
    monkeypatch.setenv("LLM_API_KEY", "test-key")


# --------------------------------------------------------------------------- #
# 命令面
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("command", COMMANDS)
def test_every_command_has_help(command: str) -> None:
    result = runner.invoke(app, [command, "--help"])
    assert result.exit_code == 0, result.output


# --------------------------------------------------------------------------- #
# 参数校验
# --------------------------------------------------------------------------- #
def test_fanout_rejects_out_of_range_workers(workspace: Path) -> None:
    for value in ("0", "9"):
        result = runner.invoke(app, ["fanout", "任务", "-w", str(workspace), "-n", value])
        assert result.exit_code == 2, result.output
        assert "--tasks" in result.output


def test_team_rejects_out_of_range_workers(workspace: Path) -> None:
    result = runner.invoke(app, ["team", "任务", "-w", str(workspace), "-n", "5"])
    assert result.exit_code == 2
    assert "--workers" in result.output


def test_run_rejects_missing_workspace(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["run", "任务", "-w", str(tmp_path / "nope")])
    assert result.exit_code == 2
    assert "不存在" in result.output


def test_run_rejects_duplicate_run_id(workspace: Path, fake_model: None) -> None:
    logs = Path("data/logs")
    logs.mkdir(parents=True, exist_ok=True)
    (logs / "taken.jsonl").write_text("{}\n", encoding="utf-8")

    result = runner.invoke(
        app, ["run", "任务", "-w", str(workspace), "--run-id", "taken"]
    )
    assert result.exit_code == 2
    assert "已经存在" in result.output


def test_replay_requires_step(workspace: Path) -> None:
    result = runner.invoke(app, ["replay", "whatever"])
    assert result.exit_code == 2
    assert "--step" in result.output


def test_resume_rejects_conflicting_decisions(workspace: Path, fake_model: None) -> None:
    result = runner.invoke(app, ["resume", "some-run", "--approve", "--deny"])
    assert result.exit_code == 2
    assert "只能给一个" in result.output


# --------------------------------------------------------------------------- #
# 正常路径 / 失败路径
# --------------------------------------------------------------------------- #
def test_run_through_typer_completes(workspace: Path, fake_model: None) -> None:
    """从 typer 一路走到图：这是 test_cli.py 覆盖不到的那一层。"""
    result = runner.invoke(
        app, ["run", "写个文件", "-w", str(workspace), "--run-id", "cli-e2e"]
    )
    assert result.exit_code == 0, result.output
    assert "结论" in result.output

    log = Path("data/logs/cli-e2e.jsonl")
    assert log.exists()
    rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["type"] == "run.started"
    assert rows[-1]["type"] == "run.finished"
    assert [row["seq"] for row in rows] == list(range(1, len(rows) + 1))


def test_history_rejects_unknown_run(workspace: Path) -> None:
    result = runner.invoke(app, ["history", "does-not-exist"])
    assert result.exit_code == 2
    assert "没有" in result.output


def test_resume_rejects_unknown_run(workspace: Path, fake_model: None) -> None:
    result = runner.invoke(app, ["resume", "does-not-exist"])
    assert result.exit_code == 2
    assert "找不到" in result.output


def test_doctor_without_key_exits_2(workspace: Path, monkeypatch) -> None:
    """没有 key 必须 exit 2；顺便把 load_dotenv 挡住，免得读回仓库里的 .env。"""
    monkeypatch.setattr("cli.main.load_dotenv", lambda *a, **kw: False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 2, result.output


def test_doctor_with_key_exits_0(workspace: Path, monkeypatch) -> None:
    monkeypatch.setattr("cli.main.load_dotenv", lambda *a, **kw: False)
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1/v1")
    monkeypatch.setenv("LLM_MODEL", "fake-model")

    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "已设置" in result.output
