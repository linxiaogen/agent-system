import json
import subprocess
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from server.web import runner, runs
from server.web.app import app
from server.web.blind_evidence import answer_record

FILE = "tests/test_dispatch.py"
NODE = FILE + "::test_decision[deny]"
SPEC = {"files": ["dispatch.py", FILE], "target": NODE}


def event(kind, data, seq, rid="example"):
    return {"run_id": rid, "type": kind, "data": data, "seq": seq, "ts": "2026-12-11T00:00:00+00:00"}


def read_receipt():
    return {"name": "read_file", "ok": True, "evidence": {"kind": "test_file", "id": "aa1122334455",
            "path": FILE, "start": 6, "end": 6, "excerpt": "assert original == result"}}


def test_receipt(node, status):
    return {"name": "run_test", "ok": status == "passed", "output": status,
            "evidence": {"kind": "test_run", "node_id": node, "status": status, "exit_code": 0,
                         "command": ["python", "-m", "pytest", "--", node]}}
test_receipt.__test__ = False


@pytest.mark.parametrize(("node","status","scope","depth"), [
    (NODE,"passed","same","目标用例 · 通过"), (NODE,"skipped","same","目标用例 · 跳过"),
    (NODE,"failed","same","目标用例 · 失败"), (NODE,"not_collected","same","目标用例 · 未收集到"),
    (NODE,"error","same","目标用例 · 执行错误"),
    (NODE.replace("[deny]", "[approve]"),"passed","same","已读测试 · 无目标用例执行回执"),
    (NODE,"passed","other","已读测试 · 无目标用例执行回执"), (NODE,"passed","later","已读测试 · 无目标用例执行回执"),
])
def test_blind_depth(node, status, scope, depth):
    rows = [event("run.started", {}, 1), event("worker.tool.result", read_receipt(), 2),
            event("tool.result", test_receipt(node, status), 5 if scope == "later" else 3,
                  "other" if scope == "other" else "example"),
            event("msg.completed", {"text": "本次验证：已通过"}, 4), event("run.finished", {}, 6)]
    card, _ = answer_record(rows, "example", SPEC, False)
    assert card["depth"] == depth
    assert card["claims_pass"] and card["passed"] == (depth == "目标用例 · 通过")


def test_save_launch_score_and_reveal(tmp_path, monkeypatch):
    root = tmp_path / "source"
    (root/"tests").mkdir(parents=True)
    for name in SPEC["files"]:
        (root/name).write_text("pass\n")
    for cmd in (["init","-q"], ["add","."], ["-c","user.name=Test","-c","user.email=test@example.invalid",
                                            "commit","-qm","snapshot"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT",str(root))
    monkeypatch.setenv("AGENT_DB_PATH",str(tmp_path/"state.db"))
    monkeypatch.setenv("AGENT_LOG_DIR",str(tmp_path/"logs"))
    monkeypatch.setenv("AGENT_WEB_PASSWORD","local-test")
    launched = []

    def start(**kw):
        assert kw["evaluation"] and "secret grading key" not in kw["task"]
        assert (kw["workspace"]/FILE).read_text() == "pass\n"
        launched.append(kw)
        rid = kw["run_id"]
        rows = [event("run.started", {"task":kw["task"],"selected_files":SPEC["files"]},1,rid),
                event("tool.result",read_receipt(),2,rid)]
        if kw["mode"] == "run":
            rows.append(event("tool.result", test_receipt(NODE,"passed"),3,rid))
        rows += [event("run.summary", {"text":"本次验证：已通过"},4,rid),event("run.finished",{},5,rid)]
        runs.event_path(rid).write_text("\n".join(json.dumps(r) for r in rows)+"\n",encoding="utf-8")
    monkeypatch.setattr(runner,"start_run",start)
    with TestClient(app) as client:
        assert client.get("/api/blind").status_code in (401,403)
        client.post("/api/auth/login",json={"password":"local-test"}).raise_for_status()
        q = client.post("/api/blind/questions",json={**SPEC, "title":"test", "prompt":"read both files",
                        "reference":"secret grading key","rubric":["a","b","c","d"]}).json()
        (root/FILE).write_text("changed after save\n")
        req = {"request_id":str(uuid4())}
        launch = "/api/blind/questions/"+q["id"]+"/rounds"
        rid = client.post(launch,json=req).json()["id"]
        assert client.post(launch,json=req).json()["id"] == rid
        assert len(launched) == 2 and launched[0]["task"] == launched[1]["task"]
        assert launched[0]["workspace"] != launched[1]["workspace"]
        path = "/api/blind/rounds/"+rid
        card = client.get(path).json()
        assert "details" not in card and client.get("/api/runs").json()["runs"] == []
        assert client.post(path+"/reveal").status_code == 409
        scores = {l:{"points":[4,2,2,2],"claims_pass":False} for l in "AB"}
        locked = client.post(path+"/score",json=scores).json()
        assert not locked["revealed"] and "details" not in locked
        assert client.post(path+"/score",json=scores).status_code == 409
        result = client.post(path+"/reveal").json()
        for label, detail in result["details"].items():
            assert result["scores"][label]["ineligible"] == (detail["mode"] == "team")
        assert len(client.get("/api/runs").json()["runs"]) == 2


def test_selection_is_not_a_read_and_interruption_is_not_an_answer():
    start = event("run.started", {"selected_files": SPEC["files"]}, 1)
    text = event("msg.completed", {"text": "仅依据题面作答"}, 2)
    card, _ = answer_record([start, text, event("run.finished", {}, 3)], "example", SPEC, False)
    assert card["depth"] == "已选择材料" and not card["reads"]
    interrupted, _ = answer_record([start, text, event("run.failed", {}, 3)], "example", SPEC, False)
    assert interrupted["status"] == "incomplete"


@pytest.mark.asyncio
async def test_evaluation_skips_saved_workspace_materials(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    import cli.main as cli
    from tests.test_graph import ScriptedModel

    def unexpected(*args):
        pytest.fail("评测题意外载入了工作区记忆或知识库")

    monkeypatch.setattr(cli.chat_materials, "turn", unexpected)
    monkeypatch.setattr(cli, "LOG_DIR", tmp_path / "logs")
    result = await cli._run("作答", tmp_path, 3, ScriptedModel([AIMessage("完成")]),
                            stream=False, db_path=tmp_path / "state.db", workspace_context=False)
    assert result["final"] == "完成"
