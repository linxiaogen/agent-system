import shutil

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import cli.main as cli
from evals.checkers import audit
from server.studio import case, regressions
from server.studio.recording import project
from server.web.app import app
from tests.test_graph import ScriptedModel


@pytest.mark.skipif(not shutil.which("node"), reason="需要 Node.js 执行冻结版本")
@pytest.mark.parametrize("decision", ["repair", "deny", "claim"])
async def test_saved_case_across_versions_and_runs(tmp_path, monkeypatch, decision):
    run_id = "collision-challenge"
    database = tmp_path / "test.db"
    monkeypatch.setattr(cli, "LOG_DIR", tmp_path)
    for key, value in {"AGENT_WORKSPACE_ROOT": tmp_path, "AGENT_LOG_DIR": tmp_path, "AGENT_DB_PATH": database,
                       "AGENT_WEB_PASSWORD": "breakout-test"}.items():
        monkeypatch.setenv(key, str(value))
    source = case.prepare(run_id, challenge=True)
    original = (source / "game.js").read_bytes()
    model = ScriptedModel([
        AIMessage("", tool_calls=[{"id":"fix", "name":"edit_file", "args":{
            "path":"game.js", "old_string":"state.broken.at(-1) === brick", "new_string":"state.broken.includes(brick)"}}]),
        AIMessage("修复了跨砖重复计分。"),
    ] if decision == "repair" else [AIMessage("已经修好。")])
    async def start(run, folder, project_name="打砖块"):
        return await cli._run("打砖块挑战", folder, 7, model, run_id=run, db_path=database,
                              dispatch=True, challenge=True, project=project_name)
    async def resume(value):
        return await cli._resume(run_id, model=model, db_path=database, decision=value)
    await start(run_id, source)
    log = tmp_path / (run_id + ".jsonl")
    initial = project(log)
    version = next(iter(initial["versions"]))
    checks = next(s["checks"] for s in initial["steps"] if "checks" in s)
    assert len(checks) == 4 and all(c["ok"] for c in checks)
    assert audit(log).ok and model.calls == 0
    api = f"/api/studio/runs/{run_id}/regressions"
    with TestClient(app) as client:
        assert client.post(api, json={"sequence":"ABA"}).status_code == 401
        client.post("/api/auth/login", json={"password":"breakout-test"})
        assert client.post(api, json={"sequence":"ABA","expected":[10,20,30]}).status_code == 422
        assert client.post(api, json={"sequence":"AX"}).status_code == 422
        saved = client.post(api, json={"sequence":"ABA"}).json()
        assert saved["id"] and saved["expected"] == [10,20,20]
        assert client.post(api, json={"sequence":"ABA"}).json() == saved
        def trial(versions, endpoint=api):
            response = client.post(endpoint+"/trial", json={"case_id":saved["id"], "versions":versions})
            assert response.status_code == 200, response.text
            packet = response.json()
            assert packet["problem"] == saved
            return [[(c["actual"], c["ok"]) for c in r["checks"]] for r in packet["runs"]]
        red = [(10,True), (20,True), (30,False)]
        assert trial([version]) == trial([version]) == [red]
        await resume("ABA")
        assert project(log)["challenge"]["problem"] == saved
        assert "30" in project(log)["dispatch"]["task"]
        assert model.calls == 0
        await resume({"type":"deny" if decision == "deny" else "approve"})
        final = project(log)
        assert final["status"] == "finished" and audit(log).ok
        if decision == "repair":
            newest = list(final["versions"])[-1]
            assert newest != version
            assert trial([version, newest]) == [red, [(10,True), (20,True), (20,True)]]
            checks = [s["checks"] for s in final["steps"] if "checks" in s][-1]
            assert len(checks) == 7 and all(c["ok"] for c in checks)
        else:
            assert model.calls == (1 if decision == "claim" else 0)
            assert (source/"game.js").read_bytes() == original
            assert trial([version]) == [red]
        new_id = "second-challenge"
        await start(new_id, case.prepare(new_id, challenge=True))
        again = f"/api/studio/runs/{new_id}/regressions"
        assert client.get(again).json() == [saved] and trial([version], again) == [red]
        assert regressions.saved(database, "其他项目", saved["id"]) is None
