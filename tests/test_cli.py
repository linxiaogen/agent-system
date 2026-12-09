"""CLI 层的集成测试：验证工具 → 图 → 日志 这条链路是通的。

直接调 ``_run``，绕开 typer 的参数解析；这样不需要真实模型也不需要网络。
"""

from __future__ import annotations

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from cli.main import _run
from tests.test_graph import ScriptedModel


async def test_cli_run_end_to_end(tmp_path: Path, monkeypatch) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    log_dir = tmp_path / "logs"
    monkeypatch.chdir(tmp_path)  # 让默认的 data/logs 落在临时目录

    model = ScriptedModel([
        AIMessage(
            content="",
            tool_calls=[{
                "name": "write_file",
                "args": {"path": "out.txt", "content": "made by agent"},
                "id": "c1",
            }],
        ),
        AIMessage(content="搞定了"),
    ])

    result = await _run("写一个文件", workspace, 10, model, stream=False)

    assert (workspace / "out.txt").read_text(encoding="utf-8") == "made by agent"
    assert result["final"] == "搞定了"

    log_path = Path(result["log"])
    assert log_path.exists(), "必须留下 JSONL 日志"

    records = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    events = [r["event"] for r in records]
    assert events[0] == "run.started"
    assert events[-1] == "run.finished"
    assert events.count("llm.request") == 2
    assert events.count("llm.response") == 2

    # 日志里必须能看到完整的工具调用参数，这是排查的命脉
    tool_payload = json.dumps(
        [r for r in records if r["event"] == "llm.response"], ensure_ascii=False
    )
    assert "write_file" in tool_payload
