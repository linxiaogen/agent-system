import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from cli import main as cli
from scripts.demo_studio_memory import record
from server.studio import case, memory
from server.studio.recording import project
from server.web.app import app
from tests.test_graph import ScriptedModel


@pytest.mark.parametrize(("origin", "expected"), [
    ("source-session", {"类型": "会话", "会话编号": "source-session"}),
    (None, {"类型": "项目设置"}),
])
def test_model_input_distinguishes_entry_id_from_source(origin, expected):
    note = {"id": "entry-id", "text": "测试约定", "revision": 1, "source_run": origin}
    msg = memory.message("打砖块", [note])
    entry, = json.loads(msg.content.split("\n", 1)[1])
    assert entry["记忆条目编号"] == note["id"]
    assert entry["记忆来源"] == expected


@pytest.mark.skipif(not shutil.which("node"), reason="Studio 验收器使用 Node.js")
async def test_offline_demo_matches_fresh_sessions(tmp_path):
    result = await record(tmp_path)
    assert result[0]["received"] == [{"text": "新玩法要支持触屏", "source_run": "memory-demo-1"}]
    assert result[1]["received"] == []
    demo = Path(__file__).resolve().parents[1] / "web/src/studio/memory-demo.json"
    assert result == json.loads(demo.read_text(encoding="utf-8"))


@pytest.mark.skipif(not shutil.which("node"), reason="Studio 验收器使用 Node.js")
async def test_memory_lifecycle_across_graph_and_web(tmp_path, monkeypatch):
    database = tmp_path / "state.db"
    monkeypatch.setenv("AGENT_DB_PATH", str(database))
    monkeypatch.setenv("AGENT_WEB_PASSWORD", "fixture-only")
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "LOG_DIR", tmp_path)
    url = "/api/studio/projects/breakout/memory"

    async def session(run_id, project_name="breakout"):
        model = ScriptedModel([AIMessage("收到")])
        await cli._run(case.TASK, case.prepare(run_id), 3, model, db_path=database,
                       run_id=run_id, project=project_name, stream=False)
        return [m.content for m in model.seen[0] if m.name == "project_memory"]

    with TestClient(app) as client:
        assert client.get(url).status_code == 401
        assert client.post(url, json={"text": "hidden"}).status_code == 401
        client.post("/api/auth/login", json={"password":"fixture-only"}).raise_for_status()
        assert await session("source") == []
        body = {"text": "新玩法要支持触屏", "source_run": "source"}
        assert client.post(url.replace("breakout","other"), json=body).status_code == 409
        assert client.post(url, json={"text":"   "}).status_code == 422
        assert client.post("/api/studio/runs?project=bad/project").status_code == 422
        note_id = client.post(url, json=body).json()["id"]
        item = url+"/"+note_id
        assert "新玩法要支持触屏" in (await session("reads-v1"))[0]
        assert await session("isolated","other") == []
        assert client.patch(item, json={"text":"同时支持键盘", "revision":1}).is_success
        assert client.patch(item, json={"enabled":False, "revision":1}).status_code == 409
        assert "同时支持键盘" in (await session("reads-v2"))[0]
        assert client.patch(item, json={"enabled":False,"revision":2}).is_success
        assert await session("disabled") == []
        assert client.patch(item, json={"enabled":True,"revision":3}).is_success
        assert client.delete(item.replace("breakout","other")+"?revision=4").status_code == 409
        assert client.delete(item+"?revision=4").is_success
        assert client.get(url).json() == []
        assert await session("after-delete") == []
        packet = project(tmp_path / "reads-v1.jsonl")
        selected = next(s for s in packet["steps"] if s["kind"] == "context.selected")
        assert selected["user_messages"] == 1
        assert any(s["name"] == "project_memory" for s in selected["sources"])
        old = packet["project_memory"]["notes"][0]
        assert old["text"] == body["text"] and old["source_run"] == "source" and old["revision"] == 1
        follow = ScriptedModel([AIMessage("继续")])
        await cli._chat("reads-v1", "继续原任务", model=follow, db_path=database)
        assert any(m.name == "project_memory" and body["text"] in m.content for m in follow.seen[0])
    with TestClient(app) as visitor:
        assert body["text"] not in visitor.get("/api/runs/reads-v1/events?debug=1").text
