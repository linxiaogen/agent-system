import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from cli import main as cli
from evals.checkers import check_rule_citations, load
from scripts.evaluate_rules import QUESTIONS
from scripts.export_rule_examples import examples
from server.events import EventBus, JsonlEventSink
from server.graph.context import select_context
from server.studio import case
from server.studio.recording import project
from server.studio.rules import EXAMPLES, HANDBOOK, Handbook, grounded_answer
from server.tools.history import recall_tool_result
from server.web.app import app
from tests.test_graph import ScriptedModel


BOOK = Handbook(HANDBOOK.read_text(encoding="utf-8"))


@pytest.mark.parametrize("question,expected", QUESTIONS)
def test_rank_and_source(question, expected):
    hits = BOOK.search(question)["hits"]
    ids = [h["id"] for h in hits]
    assert len(hits) <= 3
    assert set(expected) <= set(ids)
    if len(expected) == 1:
        assert ids[0] == expected[0]
    if not expected:
        assert hits == []
    for hit in hits:
        assert hit["quote"] == "\n".join(BOOK.source.splitlines()[hit["start"]-1:hit["end"]])


def test_offline_examples_and_invalid_citations():
    path = Path(__file__).resolve().parents[1] / "web/src/studio/rule-examples.json"
    assert json.loads(path.read_text(encoding="utf-8")) == examples()
    search = BOOK.search("重开")
    assert not grounded_answer(search, {"citations":["1.2"]})["citations"]
    assert grounded_answer(search, {"citations":["3"], "complete":False})["partial"]


async def test_empty_search_and_final_answer_citations(tmp_path):
    sink = JsonlEventSink(tmp_path / "empty.jsonl")
    bus = EventBus("empty", [sink])
    tool = next(t for t in case.case_tools(tmp_path, BOOK, bus) if t.name == "search_rules")
    found = await tool.ainvoke({"question": "挡板怎么移动"})
    empty = await tool.ainvoke({"question": "道具 掉落物 拾取 增益 临时效果 计时"})
    header, payload = empty.split("\n", 1)
    miss = json.loads(payload)
    hit = json.loads(found.split("\n", 1)[1])
    valid = f"【规则:{hit['query_id']}:2】"
    invalid = f"【规则:{miss['query_id']}:无命中】"
    wrong_query = f"【规则:{miss['query_id']}:2】"
    bus.log("msg.completed", text=f"{valid}。未找到道具条款。", tool_calls=[])
    bus.log("msg.completed", text=f"{valid}{invalid}{wrong_query}", tool_calls=[])
    sink.close()
    issues = check_rule_citations(load(sink.path))
    assert [issue.detail.split("：")[-1] for issue in issues] == [invalid, wrong_query]
    assert miss["hits"] == []
    assert "未命中" in header and "§" not in header


def test_damaged_snapshot_keeps_location_and_withholds_citation(tmp_path):
    sink = JsonlEventSink(tmp_path / "damaged.jsonl")
    bus = EventBus("damaged", [sink])
    bus.log("rules.snapshot", revision=BOOK.revision, source=BOOK.source + "changed")
    bus.log("workspace.version", version="v0", source="before", diff="", parent=None)
    search = BOOK.search(EXAMPLES[0])
    bus.log("rules.retrieved", search=search)
    bus.log("msg.completed", text=f"见【规则:{search['query_id']}:1.1】", tool_calls=[])
    sink.close()
    projected = project(sink.path)
    assert not projected.get("rule_docs")
    hit = projected["steps"][-2]["search"]["hits"][0]
    assert hit["quote"] == "" and hit["start"] == 3
    assert projected["steps"][-1]["error"] and not projected["steps"][-1]["answer"]["citations"]


async def test_tool_compression_and_replay(tmp_path):
    sink = JsonlEventSink(tmp_path / "test.jsonl")
    bus = EventBus("test", [sink])
    bus.log("rules.snapshot", revision=BOOK.revision, source=BOOK.source)
    bus.log("workspace.version", version="v0", source="game", diff="", parent=None)
    search = next(t for t in case.case_tools(tmp_path, BOOK, bus) if t.name == "search_rules")
    output = await search.ainvoke({"question": EXAMPLES[0]})
    msg = ToolMessage(output, name="search_rules", tool_call_id="lookup")
    messages = [AIMessage(content="", tool_calls=[{"name":"search_rules", "args":{}, "id":"lookup"}]),
                msg, AIMessage(content="工具结果")]
    selected, report = select_context(messages, 0, 1)
    assert report["changes"] and BOOK.revision in selected[1].content
    search = json.loads(output.split("\n", 1)[1])
    assert search["query_id"] in selected[1].content
    assert search["hits"][0]["quote"].splitlines()[0] in recall_tool_result.invoke({"call_id":"lookup","messages":messages})
    bus.log("msg.completed", text=f"见【规则:{search['query_id']}:1.1】", tool_calls=[])
    bus.log("msg.completed", text=f"见【规则:{search['query_id']}:999】", tool_calls=[])
    sink.close()
    steps = project(sink.path)["steps"]
    assert [s["kind"] for s in steps] == ["workspace.version","rules.retrieved","rules.answered"]
    assert steps[-1]["answer"]["citations"] == ["1.1"]


def test_selected_version_questions_freeze_source_and_survive_reload(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setenv("AGENT_WEB_PASSWORD", "local-test-password")
    monkeypatch.setenv("LLM_API_KEY", "local-test-key")
    run_id = "qa-integration"
    case.prepare(run_id)
    log = tmp_path / (run_id + ".jsonl")
    sink = JsonlEventSink(log)
    bus = EventBus(run_id, [sink])
    frozen = Handbook(BOOK.source.replace("10 分", "11 分"))
    bus.log("rules.snapshot", revision=frozen.revision, source=frozen.source)
    base = bus.log("workspace.version", version="v0", source="before", diff="", parent=None)
    bus.log("verification.finished", version="v0", checks=[], suite="v1")
    bus.log("workspace.version", version="v1", source="after", diff="+", parent="v0")
    bus.log("run.finished")
    sink.close()
    model = ScriptedModel([AIMessage('{"citations":["1.1"],"complete":true}')])
    monkeypatch.setattr(cli, "make_model", lambda: model)
    endpoint = f"/api/studio/runs/{run_id}/questions"
    with TestClient(app) as client:
        body = {"question":EXAMPLES[0], "step":base.seq}
        assert client.post(endpoint, json=body).status_code == 401
        client.post("/api/auth/login", json={"password":"local-test-password"})
        assert client.post(endpoint, json={**body,"step":999}).status_code == 404
        first = client.post(endpoint, json=body).json()["query_id"]
        client.post(endpoint, json={**body,"question":EXAMPLES[2]}).raise_for_status()
        packet = client.get(f"/api/studio/runs/{run_id}").json()
        # The live question was asked about the selected old version, before its verification.
        steps = [s for s in packet["steps"] if s.get("query_id") == first]
        assert [s["kind"] for s in steps] == ["rules.retrieved","rules.answered"]
        assert all(s["version"] == "v0" and s["anchor_seq"] == base.seq for s in steps)
        assert steps[1]["answer"]["citations"] == ["1.1"]
        assert packet["rule_docs"] == {frozen.revision:frozen.source}
        assert "11 分" in steps[0]["search"]["hits"][0]["quote"]
        assert model.calls == 1 and "11 分" in model.seen[0][-1].content
        assert packet == project(log)
        assert client.get("/api/studio/rules/search", params={"q":"球拍怎么走"}).json()["search"]["hits"][0]["id"] == "2"
