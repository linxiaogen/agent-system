import hashlib
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

import cli.main as cli
from scripts.export_breakout_context import replay as context_replay
from server.graph.context import select_context
from server.studio import case
from server.studio.recording import events, last_capture, project
from server.tools.fs import build_fs_tools
from server.tools.history import recall_tool_result
from server.web.app import app
from tests.test_graph import ScriptedModel


def test_workbench_context_trials_match_archived_replays():
    root = Path(__file__).resolve().parents[1]
    experiment = root / "evals/breakout_context"
    packet = json.loads((root / "web/src/studio/context-trials.json").read_text(encoding="utf-8"))
    spec = json.loads((experiment / "case.json").read_text(encoding="utf-8"))
    assert (packet["initial"], packet["task"]) == (spec["initial"], spec["followup"])
    assert [r["label"] for r in packet["runs"]] == spec["order"]
    for run in packet["runs"]:
        saved = experiment / "replays" / (run["label"] + ".md")
        assert context_replay(run) == saved.read_text(encoding="utf-8")


def test_context_preserves_constraints_and_tool_protocol():
    original = "old log\n" + "old output " * 4000
    messages = [
        SystemMessage("Use tools"), HumanMessage("保留键盘操作"),
        AIMessage("", tool_calls=[{"id": "a", "name": "run_command", "args": {}}]),
        ToolMessage(original, tool_call_id="a", name="run_command"),
        AIMessage("", tool_calls=[{"id": "b", "name": "verify_game", "args": {}}]),
        ToolMessage("ERROR: expected 10", tool_call_id="b", name="verify_game"),
        HumanMessage("再加触屏"),
    ]
    selected, report = select_context(messages, 100, 600)
    assert report["fits"] and report["estimate_after"] <= 600 < report["estimate_before"]

    # 原始历史一个字节都没动
    assert messages[3].content == original

    # 用户约束、最后一条错误都原样保留（按内容找，不按索引——折叠会改变下标）
    assert any(m.type == "human" and m.content == "保留键盘操作" for m in selected)
    assert selected[-2] is messages[5] or selected[-2].content == messages[5].content

    # 工具协议不能被压缩破坏：每个 tool 结果都能找到发起的调用，反之亦然
    calls = {c["id"] for m in selected for c in getattr(m, "tool_calls", [])}
    results = {m.tool_call_id for m in selected if m.type == "tool"}
    assert results <= calls, "有工具结果找不到发起的调用"
    assert calls <= results, "有调用没有结果，provider 会直接 400"

    # 超预算时走折叠，并且留下确定性摘记
    assert report["estimate_after"] <= 600
    assert "messages" not in convert_to_openai_tool(recall_tool_result)["function"]["parameters"]["properties"]
    assert original[4000:8000] in recall_tool_result.invoke({"call_id": "a", "messages": messages, "offset": 4000})

    # 折到极限也装不下时，必须明确报 fits=False，而不是假装成功
    assert not select_context(messages, 100, 5)[1]["fits"]


def test_read_file_recovers_tail_by_range(tmp_path):
    (tmp_path / "long.txt").write_text(("abcdefgh\n" * 5000) + "last", encoding="utf-8")
    read = next(t for t in build_fs_tools(str(tmp_path)) if t.name == "read_file")
    assert "last" not in read.invoke({"path": "long.txt"})
    assert read.invoke({"path": "long.txt", "start_line": 5001, "end_line": 5001}) == "last"
    assert read.invoke({"path": "long.txt", "start_line": 3, "end_line": 1}).startswith("ERROR:")


@pytest.mark.skipif(not shutil.which("node"), reason="实时案例验收需要 Node.js")
async def test_live_case_records_replayable_versions_and_resumes_in_same_case(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    monkeypatch.setattr(cli, "LOG_DIR", logs)
    monkeypatch.setenv("AGENT_LOG_DIR", str(logs))
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    run_id = "studio-integration"
    directory = case.prepare(run_id)
    call = {"id": "fix", "name": "edit_file",
            "args": {"path": "game.js", "old_string": "  state.score += 10;",
                     "new_string": "  if (state.broken.includes(brick)) return;\n  state.score += 10;"}}
    model = ScriptedModel([AIMessage("", tool_calls=[call]), AIMessage("修复完成")])
    database = tmp_path / "state.db"
    await cli._run(case.TASK, directory, 7, model, db_path=database, run_id=run_id)
    log = logs / f"{run_id}.jsonl"
    result = project(log)
    assert result["status"] == "finished"
    assert all(hashlib.sha256(src.encode()).hexdigest() == key for key, src in result["versions"].items())
    reports = [s for s in result["steps"] if s["kind"] == "verification.finished"]
    assert reports[0]["checks"][0]["actual"] == 20
    assert all(c["ok"] for c in reports[1]["checks"])
    assert last_capture(log) == ((directory / "game.js").read_text(encoding="utf-8"), True)
    assert not any(s["kind"].startswith("llm.") for s in result["steps"])
    await cli._chat(run_id, "读回之前的修改结果", model=ScriptedModel([
        AIMessage("", tool_calls=[{"id": "recall", "name": "recall_tool_result", "args": {"call_id": "fix"}}]),
        AIMessage("已回读")]), db_path=database)
    outputs = [e["data"] for e in events(log) if e["type"] == "tool.result"]
    assert "已修改 game.js" in next(o["output"] for o in outputs if o["name"] == "recall_tool_result")
    assert len(project(log)["versions"]) == 2

    monkeypatch.setenv("AGENT_WEB_PASSWORD", "studio-test")
    with TestClient(app) as client:
        assert client.get(f"/api/studio/runs/{run_id}").status_code == 401
        assert client.post("/api/studio/runs").status_code == 401
        client.post("/api/auth/login", json={"password": "studio-test"})
        assert client.get(f"/api/studio/runs/{run_id}").json() == project(log)


def test_featured_record_is_self_contained():
    path = Path(__file__).resolve().parents[1] / "web/src/studio/featured.json"
    featured = json.loads(path.read_text(encoding="utf-8"))
    assert featured["usage"]["input_tokens"] > 0
    assert all(s["version"] in featured["versions"] for s in featured["steps"])
    assert featured["context_comparison"]["changes"]
    assert not any("workspace" in s or "prompt" in s for s in featured["steps"])
    answers = [s for s in featured["steps"] if s["kind"] == "rules.answered" and s["answer"]["citations"]]
    assert answers
    for answer in answers:
        search = next(s["search"] for s in featured["steps"][:featured["steps"].index(answer)]
                      if s.get("search", {}).get("query_id") == answer["query_id"])
        source = featured["rule_docs"][search["revision"]]
        assert hashlib.sha256(source.encode()).hexdigest() == search["revision"]
        for citation in answer["answer"]["citations"]:
            hit = next(h for h in search["hits"] if h["id"] == citation)
            assert "\n".join(source.splitlines()[hit["start"]-1:hit["end"]]) == hit["quote"]
