import hashlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import cli.main as cli
from server.tools.fs import build_fs_tools
from server.tools.test_run import build_test_tool
from server.web.app import app
from tests.test_graph import ScriptedModel


def invoke(tool, **args):
    return tool.invoke(
        {"type": "tool_call", "id": "receipt", "name": tool.name, "args": args}
    )


def test_picker_preview_selection_and_private_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_WEB_PASSWORD", "workbench-fixture")
    folder = tmp_path / "server"
    folder.mkdir()
    (folder / "dispatch.py").write_text("return_to_worker = False")
    (tmp_path / ".hidden.py").touch()
    client = TestClient(app)
    path = "server/dispatch.py"
    preview = "/api/workspace/preview"
    assert client.get(preview, params={"path": path}).status_code == 401
    assert client.post(
        "/api/auth/login", json={"password": "workbench-fixture"}
    ).is_success
    listed = client.get("/api/workspace/files").json()["entries"]
    assert listed == [{"path": "server", "directory": True}]
    assert client.get("/api/workspace/files", params={"q": "Dispatch"}).json()[
        "entries"
    ] == [{"path": path, "directory": False}]
    assert (
        client.get(preview, params={"path": path}).json()["text"]
        == "return_to_worker = False"
    )
    for invalid in ["../outside.py", ".hidden.py"]:
        assert client.get(preview, params={"path": invalid}).status_code == 400
        assert (
            client.post(
                "/api/runs", json={"task": "read", "selected_files": [invalid]}
            ).status_code
            == 400
        )
    assert list(tmp_path.glob("*.jsonl")) == []
    log = tmp_path / "material-run.jsonl"
    log.write_text(
        json.dumps(
            {
                "run_id": "material-run",
                "ts": "",
                "seq": 1,
                "type": "run.started",
                "data": {"selected_files": [path]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    events = "/api/runs/material-run/events"
    assert client.get(events).is_success
    assert (
        TestClient(app)
        .get(events + "?debug=1", headers={"Last-Event-ID": "1"})
        .status_code
        == 401
    )


def test_read_receipt_contains_only_returned_lines_and_survives_edits(tmp_path):
    src = tmp_path / "app.py"
    src.write_text("one\ntwo\nthree\n", encoding="utf-8")
    other = tmp_path / "other.py"
    other.write_text("other")
    read = next(
        t
        for t in build_fs_tools(str(tmp_path), selected_files=("app.py",))
        if t.name == "read_file"
    )
    record = invoke(read, path="app.py", start_line=2, end_line=2)
    proof = record.artifact["evidence"]
    assert proof["id"] in record.content and "2 | two" in record.content
    assert proof["kind"] == "source" and (proof["start"], proof["end"]) == (2, 2)
    assert proof["version"] == hashlib.sha256(src.read_bytes()).hexdigest()
    src.write_text("changed")
    assert proof["excerpt"] == "two"
    assert "evidence" not in invoke(read, path="app.py", start_line=8).artifact
    assert "evidence" not in invoke(read, path="other.py").artifact
    src.unlink()
    failed = invoke(read, path="app.py")
    assert not failed.artifact["ok"] and "evidence" not in failed.artifact


@pytest.mark.parametrize(
    ("selector", "status"),
    [
        ("test_result[approve]", "passed"),
        ("test_result[deny]", "failed"),
        ("test_skip", "skipped"),
        ("test_missing", "not_collected"),
        ("test_result", "not_collected"),
    ],
)
def test_only_exact_collected_case_can_verify_a_claim(tmp_path, selector, status):
    file = "test_checks.py"
    (tmp_path / file).write_text(
        "import pytest\nfrom pathlib import Path\n"
        '@pytest.mark.parametrize("decision", ["approve", "deny"])\n'
        "def test_result(decision):\n"
        '    Path(decision).touch()\n    print("1 passed")\n    assert decision == "approve"\n'
        '@pytest.mark.skip(reason="not applicable")\ndef test_skip(): pass\n'
    )
    target = f"{file}::{selector}"
    tool = build_test_tool(tmp_path, (file,))
    result = invoke(tool, node_id=target)
    proof = result.artifact["evidence"]
    assert proof["status"] == status, result.content
    assert proof["node_id"] == target and proof["command"][-1] == target
    assert result.artifact["ok"] == (status == "passed")
    for param in ["approve", "deny"]:
        assert (tmp_path / param).exists() == (selector == f"test_result[{param}]")
    assert "evidence" not in invoke(tool, node_id="unselected.py::test_skip").artifact


@pytest.mark.skipif(not shutil.which("node"), reason="打砖块验收需要 Node.js")
async def test_dispatch_evidence_survives_followup_from_checkpoint(
    tmp_path, monkeypatch
):
    root = Path(__file__).resolve().parents[1]
    source = "server/studio/dispatch.py"
    file = "tests/test_studio_dispatch.py"
    target = file + "::test_dispatch_from_checkpoint[deny]"
    logs = tmp_path / "logs"
    monkeypatch.setattr(cli, "LOG_DIR", logs)
    run_id = "dispatch-evidence"
    db = tmp_path / "state.db"

    def receipts():
        lines = (logs / f"{run_id}.jsonl").read_text(encoding="utf-8").splitlines()
        return [e["data"] for e in map(json.loads, lines) if e["type"] == "tool.result"]

    reads = [
        {"name": "read_file", "args": {"path": path}, "id": path}
        for path in (source, file)
    ]
    first = ScriptedModel(
        [AIMessage("", tool_calls=reads), AIMessage("已经阅读两个文件。")]
    )
    await cli._run(
        "先读源码和测试",
        root,
        6,
        first,
        run_id=run_id,
        db_path=db,
        selected_files=[source, file],
    )
    before = receipts()
    assert {r["evidence"]["kind"] for r in before} == {"source", "test_file"}
    assert len(before) == 2

    execute = {"name": "run_test", "args": {"node_id": target}, "id": "pytest-deny"}
    followup = ScriptedModel(
        [AIMessage("", tool_calls=[execute]), AIMessage("拒绝用例通过。")]
    )
    await cli._chat(run_id, "请实际运行 " + target, followup, db_path=db)
    results = receipts()
    assert results[:-1] == before
    result = results[-1]
    assert result["evidence"]["node_id"] == target
    assert result["evidence"]["status"] == "passed", result["output"]
    assert result["evidence"]["exit_code"] == 0 and "1 passed" in result["output"]
