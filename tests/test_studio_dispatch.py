import asyncio
import shutil

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import cli.main as cli
from evals.checkers import audit
from server.studio import case
from server.studio.recording import events, project
from server.web.app import app
from tests.test_graph import ScriptedModel


def edit(path, before, after, call_id):
    return AIMessage("", tool_calls=[{"id": call_id, "name": "edit_file", "args": {
        "path": path, "old_string": before, "new_string": after,
    }}])


@pytest.mark.skipif(not shutil.which("node"), reason="打砖块验收需要 Node.js")
@pytest.mark.parametrize("approve", [True, False], ids=["approve", "deny"])
async def test_dispatch_from_checkpoint(tmp_path, monkeypatch, approve):
    logs = tmp_path / "logs"
    monkeypatch.setattr(cli, "LOG_DIR", logs)
    monkeypatch.setenv("AGENT_LOG_DIR", str(logs))
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    run_id = "breakout-dispatch-test"
    database = tmp_path / "state.db"
    workspace = case.prepare(run_id)
    original = (case.ASSETS / "game.js").read_bytes()
    sibling = case.prepare("other-run") / "game.js"
    note = workspace / "notes.txt"
    note.write_bytes(b"keep")
    path = workspace / "game.js"
    log = logs / f"{run_id}.jsonl"
    before = "  state.score += 10;"
    first_edit = edit("notes.txt", "keep", "changed", "other-file")
    first_edit.usage_metadata = {"input_tokens": 5, "output_tokens": 1, "total_tokens": 6}
    model = ScriptedModel([
        first_edit,
        edit("../other-run/game.js", before, "", "other-copy"),
        edit("game.js", before, "  if (state.broken.includes(brick)) return;\n" + before, "fix"),
        edit("game.js", "// One brick", "// Each brick", "comment"),
        AIMessage("修复完成", usage_metadata={"input_tokens": 21, "output_tokens": 2, "total_tokens": 23}),
    ])
    await cli._run(case.TASK, workspace, 8, model, run_id=run_id, db_path=database, dispatch=True)
    packet = project(log)
    assert packet["status"] == "paused" and packet["dispatch"]["status"] == "pending"
    assert audit(log).ok
    assert packet["dispatch"]["file"] == "game.js"
    assert model.calls == 0 and path.read_bytes() == original
    assert {t.name for t in case.case_tools(workspace, dispatch=True)} == {"read_file", "edit_file", "verify_game"}

    # 使用落盘快照重建父图，模拟 CLI 初次派单进程已经退出。
    with pytest.raises(ValueError, match="批准或拒绝"):
        await cli._resume(run_id, model=model, db_path=database, decision="yes")
    outcome = await cli._resume(run_id, model=model, db_path=database, decision={"type": "approve" if approve else "deny"})
    packet = project(log)
    assert packet["status"] == "finished"
    assert audit(log).ok
    assert packet["dispatch"]["status"] == ("approved" if approve else "denied")
    rows = list(events(log))
    kinds = [r["type"] for r in rows]
    assert kinds.count("approval.requested") == kinds.count("approval.resolved") == 1
    assert kinds.count("team.worker") == int(approve)
    checks = [s["checks"] for s in packet["steps"] if "checks" in s]
    assert checks[0][0]["actual"] == 20
    if approve:
        assert packet["usage"] == {"input_tokens": 26, "output_tokens": 3}
        assert outcome["usage"]["total_tokens"] == 29
        assert model.calls == 5 and path.read_bytes() != original
        assert kinds.index("approval.resolved") < kinds.index("team.planned") < kinds.index("worker.tool.call")
        results = {r["data"]["call_id"]: r["data"]["ok"] for r in rows if r["type"] == "worker.tool.result"}
        assert results == {"other-file": False, "other-copy": False, "fix": True, "comment": True}
        assert all(c["ok"] for c in checks[-1])
        assert [c["actual"] for c in checks[-1]] == [10, 20, True, True]
    else:
        assert model.calls == 0 and path.read_bytes() == original
        assert len(packet["versions"]) == 1 and "team.planned" not in kinds and "worker.tool.call" not in kinds
    for kind in ("worker.tool.call", "worker.tool.result", "llm.request"):
        scopes = {(r["data"].get("worker"), r["data"].get("round")) for r in rows if r["type"] == kind}
        assert scopes == ({(0, 1)} if approve else set()), kind
    assert note.read_bytes() == b"keep" and sibling.read_bytes() == original
    assert (case.ASSETS / "game.js").read_bytes() == original
    snapshot = path.read_bytes()
    assert not (await cli._resume(run_id, model=model, db_path=database, decision={"type": "approve"}))["resumed"]
    with pytest.raises(ValueError, match="新建副本"):
        await cli._chat(run_id, "继续改", model, db_path=database)
    monkeypatch.setenv("AGENT_WEB_PASSWORD", "dispatch-test")
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"password": "dispatch-test"})
        assert client.get(f"/api/studio/runs/{run_id}").json() == packet
        assert client.post(f"/api/runs/{run_id}/resume", json={"approve": True}).status_code == 409
    assert path.read_bytes() == snapshot


@pytest.mark.skipif(not shutil.which("node"), reason="打砖块验收需要 Node.js")
async def test_simultaneous_decisions_start_one_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "LOG_DIR", tmp_path)
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    entered, release = asyncio.Event(), asyncio.Event()

    class WaitingWorker(ScriptedModel):
        async def ainvoke(self, messages, **kwargs):
            entered.set()
            await release.wait()
            return await super().ainvoke(messages, **kwargs)

    model = WaitingWorker([AIMessage("已检查")])
    run_id = "dispatch-concurrent"
    db = tmp_path / "state.db"
    await cli._run(case.TASK, case.prepare(run_id), 4, model, run_id=run_id, db_path=db, dispatch=True)
    first = asyncio.create_task(cli._resume(run_id, model=model, db_path=db, decision={"type": "approve"}))
    try:
        await asyncio.wait_for(entered.wait(), timeout=10)
        with pytest.raises(ValueError, match="正在处理"):
            await cli._resume(run_id, model=model, db_path=db, decision={"type": "deny"})
    finally:
        release.set()
        await first
    rows = list(events(tmp_path / f"{run_id}.jsonl"))
    assert [r["data"]["status"] for r in rows if r["type"] == "approval.resolved"] == ["approved"]
    assert sum(r["type"] == "team.worker" for r in rows) == 1
