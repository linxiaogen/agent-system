import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.state import initial_state
from server.web import auth
from server.web.app import app
from server.web.context_inspection import project
from tests.test_graph import ScriptedModel


def event(seq, kind, **data):
    return {"run_id": "sample", "seq": seq, "type": kind, "data": data}


def selection(seq, count, changes):
    return event(seq, "context.selected", step=2, fits=True, messages=count,
                 changes=[{"call_id": key} for key in changes], estimate_before=900, estimate_after=300)


def tool_input(content):
    return {"type": "tool", "content": content, "name": "read_file", "tool_call_id": "shared"}


async def test_graph_records_the_selected_input_and_its_own_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CONTEXT_WINDOW", "3000")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "500")
    sink = MemorySink()
    model = ScriptedModel([AIMessage(content="done")])
    graph = build_agent(model=model, tools=[], logger=EventBus("sample", [sink]))
    state = initial_state(workspace=str(tmp_path), max_steps=2, task="检查文件")
    original = "工具输出\n" * 3000
    state["messages"].extend([
        AIMessage(content="", tool_calls=[{"name": "list_files", "id": "old", "args": {}}]),
        ToolMessage(content=original, name="list_files", tool_call_id="old"),
        AIMessage(content="继续"),
    ])
    result = await graph.ainvoke(state, config={"metadata": {"worker": 0, "round": 1}})
    request = sink.of_type("llm.request")[0]
    assert request.data["context_seq"] == sink.of_type("context.selected")[0].seq
    assert (request.data["worker"], request.data["round"]) == (0, 1)
    assert [m["content"] for m in request.data["messages"]] == [m.content for m in model.seen[0]]
    saved = project(e.to_record() for e in sink.events)["selected"]["messages"]
    tool = next(m for m in saved if m["role"] == "tool")
    assert tool["form"] == "compressed" and tool["content"] != original
    assert next(m for m in result["messages"] if m.type == "tool").content == original
    assert result["messages"][-1].content == "done"


def test_interleaved_team_workers_with_reused_tool_ids_and_steps():
    rows = [
        event(1, "run.started", mode="team", task="团队总任务"),
        event(2, "worker.tool.result", worker=1, round=1, call_id="shared", name="read_file", output="B原文"),
        event(3, "worker.tool.result", worker=0, round=1, call_id="shared", name="read_file", output="A原文"),
        event(4, "worker.tool.result", worker=0, round=2, call_id="shared", name="read_file", output="另一轮"),
        selection(5, 1, ["shared"]),
        selection(6, 1, []),
        event(7, "llm.request", step=2, worker=1, round=1, context_seq=6, messages=[tool_input("B原文")]),
        event(8, "llm.request", step=2, worker=0, round=1, context_seq=5, messages=[tool_input("A摘要")]),
        selection(9, 1, ["shared"]),
        event(10, "llm.request", step=2, messages=[tool_input("早期日志")]),
    ]
    a = project(rows, 8)["selected"]["messages"][0]
    b = project(rows, 7)["selected"]["messages"][0]
    old = project(rows, 10)
    assert (a["content"], a["original_output"], a["form"]) == ("A摘要", "A原文", "compressed")
    assert (b["content"], b["form"]) == ("B原文", "original")
    assert "original_output" not in b
    assert [c["seq"] for c in old["calls"]] == [7, 8, 10]
    assert [c["has_compressed"] for c in old["calls"]] == [False, True, False]
    assert old["calls"][-1]["worker"] is None
    assert old["selected"]["selection"] is None
    assert old["selected"]["messages"][0]["form"] == "unknown"


def test_roundless_dispatch_only_matches_a_unique_receipt_from_its_single_worker():
    def inspect(dispatch=True, worker=0, copies=1, **scope):
        rows = [event(1, "run.started", mode="team", breakout_dispatch=dispatch)]
        for i in range(copies):
            rows.append(event(2 + i, "worker.tool.result", worker=worker, call_id="shared",
                              name="read_file", output="碰撞明细", **scope))
        rows.extend([
            selection(4, 1, ["shared"]),
            event(5, "llm.request", step=2, worker=0, context_seq=4, messages=[tool_input("摘要")]),
        ])
        [message] = project(rows, 5)["selected"]["messages"]
        assert message["form"] == "compressed" and message["content"] == "摘要"
        return message.get("original_output")

    assert inspect() == "碰撞明细"
    assert inspect(dispatch=False) is None
    assert inspect(worker=1) is None
    assert inspect(copies=2) is None
    assert inspect(round=2) is None


def test_missing_ambiguous_and_unrelated_records_remain_unattributed():
    rows = [
        event(1, "run.started", mode="run"),
        event(2, "tool.result", call_id="shared", name="read_file", output="first"),
        event(3, "tool.result", call_id="shared", name="read_file", output="again"),
        selection(4, 1, ["shared"]),
        event(5, "llm.request", step=2, messages=[tool_input("summary")]),
        event(6, "llm.request", step=2, context_seq=99, messages=[tool_input("input")]),
        event(7, "llm.request", step="historical"),
        event(8, "budget.exhausted", reason="stop"),
    ]
    assert "original_output" not in project(rows, 5)["selected"]["messages"][0]
    assert project(rows, 6)["selected"]["selection"] is None
    assert project(rows)["selected"]["messages"] is None
    assert project([rows[0], rows[-1]])["calls"] == []


@pytest.mark.parametrize("mixed", [False, True])
def test_folded_history_is_visible_alongside_compressed_tool_receipts(mixed):
    messages = [{"type": "human", "name": "context_digest", "content": "历史摘记"}]
    changes = [{"tool": "context_digest", "folded": 4, "saved": 0}]
    if mixed:
        messages.append(tool_input("压缩后的结果"))
        changes.append({"tool": "read_file", "call_id": "shared", "saved": 10})
    result = project([
        event(1, "run.started", mode="run"),
        event(2, "tool.result", call_id="shared", name="read_file", output="原文"),
        event(3, "context.selected", step=2, fits=True, messages=len(messages), changes=changes),
        event(4, "llm.request", step=2, context_seq=3, messages=messages),
    ])
    assert result["calls"][0]["has_compressed"]
    rows = result["selected"]["messages"]
    assert rows[0]["form"] == "digest" and "original_output" not in rows[0]
    if mixed:
        assert rows[1]["form"] == "compressed" and rows[1]["original_output"] == "原文"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_WEB_PASSWORD", "test-password")
    legacy = {"run_id": "sample", "event": "run.started", "task": "第一轮", "selected_files": ["a.py", "b.py"]}
    rows = [
        legacy,
        event(2, "llm.request", step=1, messages=[{"role": "user", "content": "第一轮"}]),
        event(3, "run.continued", text="第二轮"),
        selection(4, 3, []),
        event(5, "llm.request", step=2, messages=[
            {"type": "human", "content": "第二轮"},
            {"type": "ai", "content": "", "tool_calls": [
                {"id": "shared", "name": "read_file", "args": {"path": "a.py"}}]},
            {**tool_input("private file contents"), "artifact": {"internal_only": "hidden"}},
        ]),
    ]
    (tmp_path / "sample.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
    )
    return TestClient(app)


def test_private_api_checks_auth_before_read_and_disables_caching(client, monkeypatch):
    url = "/api/runs/sample/context"
    for suffix in ("", "?seq=2", "?seq=5&debug=1"):
        response = client.get(url + suffix)
        assert response.status_code == 401 and "private file contents" not in response.text
    client.cookies.set(auth.COOKIE, auth.issue_token())
    response = client.get(url)
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert "hidden" not in response.text
    current = response.json()["selected"]
    assert current["selected_files"] == ["a.py", "b.py"]
    assert (current["messages"][2]["path"], current["messages"][2]["form"]) == ("a.py", "original")
    assert current["messages"][1]["tool_calls"][0]["args"] == {"path": "a.py"}
    assert [r["text"] for r in current["requests"]] == ["第一轮", "第二轮"]
    older = client.get(url + "?seq=2")
    assert "第二轮" not in older.text and "private file contents" not in older.text
    assert older.json()["selected"]["requests"] == [{"seq": 1, "text": "第一轮"}]
    assert client.get(url + "?seq=4").status_code == 404
    assert client.get("/api/runs/a..b/context").status_code == 404
    monkeypatch.delenv("AGENT_WEB_PASSWORD")
    assert client.get(url).status_code == 403
