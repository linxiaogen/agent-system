"""CLI 层的集成测试：验证工具 → 图 → 事件流 这条链路是通的。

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
    types = [r["type"] for r in records]

    assert types[0] == "run.started"
    assert types[-1] == "run.finished"
    assert types.count("llm.request") == 2
    assert types.count("llm.response") == 2

    # seq 必须单调递增：SSE 断线补发靠它，缺号就是数据丢了
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))
    assert all(r["run_id"] == result["run_id"] for r in records)

    # 工具调用与结果都要成事件，且结果带结构化字段
    call = next(r for r in records if r["type"] == "tool.call")
    assert call["data"]["name"] == "write_file"
    assert call["data"]["args"] == {"path": "out.txt", "content": "made by agent"}

    tool_result = next(r for r in records if r["type"] == "tool.result")
    assert tool_result["data"]["ok"] is True
    assert tool_result["data"]["duration_ms"] is not None

    # 写文件必须产出 artifact 事件，否则 UI 的 DiffView 没有数据源
    artifact = next(r for r in records if r["type"] == "artifact.created")
    assert artifact["data"]["path"] == "out.txt"
    assert "+made by agent" in artifact["data"]["diff"]

    # 日志里必须能看到完整的工具调用参数，这是排查的命脉
    tool_payload = json.dumps(
        [r for r in records if r["type"] == "llm.response"], ensure_ascii=False
    )
    assert "write_file" in tool_payload
