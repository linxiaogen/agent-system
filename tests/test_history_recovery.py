import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from server.graph.build import build_agent
from server.graph.state import initial_state
from server.tools import build_default_tools
from tests.test_graph import ScriptedModel, _tool_call


def tools():
    return {t.name: t for t in build_default_tools(".")}


def invoke(name, history, **args):
    return tools()[name].invoke({"type": "tool_call", "name": name, "id": "req",
                                 "args": {**args, "messages": history}})


def test_find_and_read_user_text_only_in_prior_turns():
    first = "背景💡" * 150 + "夜场模式归林工。password=secret_value"
    history = [
        SystemMessage("夜场系统"), HumanMessage("夜场记忆", name="project_memory"),
        HumanMessage(content=[{"type": "text", "text": first}, {"type": "text", "text": "夜场附件"}]),
        AIMessage("夜场已知"), HumanMessage("夜场材料", name="workspace_context"),
        HumanMessage("夜场现在怎么做"), AIMessage("夜场当前回答"),
    ]
    for name in ("search_history", "read_history"):
        props = convert_to_openai_tool(tools()[name])["function"]["parameters"]["properties"]
        assert "messages" not in props and "run_id" not in props
    result = invoke("search_history", history, query="夜场", role="user")
    [hit] = json.loads(result.content)["hits"]
    assert hit["turn"] == 1 and hit["role"] == "user" and "林工" in hit["excerpt"]
    assert "secret_value" not in result.content and "附件" not in result.content
    assert hit["ref"] in result.content
    assert len(hit["excerpt"]) <= 200
    page = invoke("read_history", history, message_id=hit["message_id"], offset=450, limit=8)
    [part] = json.loads(page.content)["hits"]
    assert part["excerpt"] == "夜场模式归林工。" and part["has_more"]
    assert part["start"] == 450 and part["end"] == 458
    assert json.loads(invoke("search_history", history, query="夜场", turn=2).content)["hits"] == []
    [other] = json.loads(invoke("search_history", history, query="夜场", role="assistant").content)["hits"]
    assert other["excerpt"] == "夜场已知"
    assert invoke("read_history", history, message_id="u2").content.startswith("ERROR")
    assert invoke("read_history", [HumanMessage("新会话")], message_id=hit["message_id"]).content.startswith("ERROR")


async def test_parallel_history_limits_repeat_guard_and_reset(tmp_path):
    ask = lambda i: {"id": str(i), "name": "read_history", "args": {"message_id": "u1", "offset": i}}
    model = ScriptedModel([AIMessage("", tool_calls=[ask(i) for i in range(5)]), AIMessage("完成")])
    state = initial_state(task="记录" * 2200, workspace=str(tmp_path), max_steps=8)
    state["messages"] += [AIMessage("收到"), HumanMessage("找第一轮")]
    graph = build_agent(model=model, tools=list(tools().values()), checkpointer=False)
    result = await graph.ainvoke(state)
    parts = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert len(parts) == 5 and "上限" in parts[4].content
    assert sum(len(m.content) for m in parts if m.status != "error") <= 6000
    state = {**result, "messages": [*result["messages"], HumanMessage("再查")]}
    model = ScriptedModel([_tool_call("read_history", ask(0)["args"], "new"),
                           _tool_call("read_history", ask(0)["args"], "dup"), AIMessage("完成")])
    graph = build_agent(model=model, tools=list(tools().values()), checkpointer=False)
    more = await graph.ainvoke(state)
    assert more["messages"][-4].status == "success"
    assert "重复" in more["messages"][-2].content


async def test_history_read_fits_next_request_even_at_low_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "5800")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "4096")
    model = ScriptedModel([_tool_call("read_history", {"message_id": "u1"}), AIMessage("完成")])
    state = initial_state(task="首轮记录" * 1000, workspace=str(tmp_path), max_steps=6)
    state["messages"] += [AIMessage("收到"), HumanMessage("找首轮")]
    graph = build_agent(model=model, tools=[tools()["read_history"]], checkpointer=False)
    result = await graph.ainvoke(state)
    assert model.calls == 2
    assert len(result["messages"][-2].content) < 1704
    assert result["messages"][0].content == "首轮记录" * 1000


@pytest.mark.parametrize("searches,steps", [(4, 8), (1, 2)])
async def test_history_closes_at_quota_or_last_answer_step(tmp_path, searches, steps):
    class Recorder(ScriptedModel):
        def bind_tools(self, available, **kwargs):
            return Bound(self, [t.name for t in available])

    class Bound:
        def __init__(self, inner, names):
            self.inner, self.names = inner, names

        async def ainvoke(self, messages, **kwargs):
            bindings.append(self.names)
            return await self.inner.ainvoke(messages)

    bindings = []
    model = Recorder([_tool_call("search_history", {"query": str(i)}, str(i)) for i in range(searches)]
                     + [AIMessage("没有找到")])
    graph = build_agent(model=model, tools=list(tools().values()), checkpointer=False)
    result = await graph.ainvoke(initial_state(task="查历史", workspace=str(tmp_path), max_steps=steps))
    assert result["messages"][-1].content == "没有找到"
    assert model.calls == searches + 1
    assert "search_history" in bindings[0] and "search_history" not in bindings[-1]
    assert "read_file" in bindings[-1]
    assert "只在本轮查询" in model.seen[0][0].content
    assert "只在本轮查询" not in model.seen[-1][0].content
    assert "search_history" not in model.seen[-1][0].content
    assert "历史查询已结束" in model.seen[-1][0].content


async def test_ordinary_chat_recovers_folded_quote_after_reopening_checkpoint(tmp_path, monkeypatch):
    from cli import main as cli

    monkeypatch.setattr(cli, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "8900")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "4096")
    opts = dict(db_path=tmp_path / "state.db", stream=False)
    line = "夜场模式的内部测试编号是 QZ-7391，负责人是林工。"
    first = "设计材料。" * 200 + line + "其他材料。" * 200
    packet = await cli._run(first, tmp_path, 12, ScriptedModel([AIMessage("收到")]), **opts)
    rid = packet["run_id"]
    for i in range(5):
        await cli._chat(rid, f"色卡{i}" + "灰色" * 350, ScriptedModel([AIMessage("确认")]), **opts)
    model = ScriptedModel([_tool_call("search_history", {"query": "夜场"}), AIMessage("找到")])
    await cli._chat(rid, "之前夜场编号是什么？", model, **opts)
    assert len(model.seen) == 2
    assert not any("QZ-7391" in str(m.content) for m in model.seen[0])
    [hit] = json.loads(model.seen[1][-1].content)["hits"]
    assert line in hit["excerpt"] == first[hit["start"]:hit["end"]]
    async with cli.open_checkpointer(opts["db_path"]) as saver:
        original = await cli.read_state(saver, rid)
    assert original["messages"][0].content == first
    rows = [json.loads(s) for s in (tmp_path / "logs" / f"{rid}.jsonl").read_text("utf8").splitlines()]
    [receipt] = [e["data"] for e in rows if e["type"] == "tool.result"]
    assert receipt["ok"] and receipt["name"] == "search_history"
    assert json.loads(receipt["output"])["hits"] == [hit]


def test_search_prefers_recent_matches_and_caps_page_lengths():
    history = []
    for i in range(8):
        history.extend([HumanMessage(f"第{i}期" + "夜场" * 1300), AIMessage("收到")])
    history.append(HumanMessage("最新夜场？"))
    hits = json.loads(invoke("search_history", history, query="夜场", limit=60).content)["hits"]
    assert [hit["turn"] for hit in hits] == [8, 7, 6, 5, 4]
    assert all(len(hit["excerpt"]) <= 200 for hit in hits)
    [item] = json.loads(invoke("read_history", history, message_id="u3", limit=9900).content)["hits"]
    assert len(item["excerpt"]) == 2000 and item["has_more"]
    assert invoke("read_history", history, message_id="u1", offset=-1).content.startswith("ERROR")


async def test_visible_rule_is_direct_evidence_without_a_reread_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "7296")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "4096")
    rules = "每份报告保留七天，到期覆盖。"
    state = initial_state(task=rules + "背景。" * 1500, workspace=str(tmp_path), max_steps=5)
    state["messages"] += [AIMessage("收到"), HumanMessage("报告保留多久，到期怎么办？")]
    model = ScriptedModel([AIMessage("七天，到期覆盖。")])
    graph = build_agent(model=model, tools=[tools()["search_history"]], checkpointer=False)
    await graph.ainvoke(state)
    [request] = model.seen
    [digest] = [m.content for m in request if m.name == "context_digest"]
    assert rules in digest and "直接回答" in digest
    assert "用工具重新读取" not in digest


async def test_current_hit_survives_every_request_until_answer(monkeypatch):
    from evals.history_recovery.run import PROMPT, SPEC, load, seed
    from server.events import EventBus, MemorySink
    from server.graph.context import select_context
    from server.tools.conversation import read_history, search_history
    from server.tools.history import recall_tool_result

    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "7296")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "4096")
    monkeypatch.setenv("AGENT_CONTEXT_TARGET", "0.4")
    spec = load(SPEC)
    quote = spec["history"]["night"]
    history = seed(3, spec["history"], []) + [HumanMessage(spec["cases"][2]["question"])]
    def ask(name, n, **args):
        return dict(name=name, args=args, id=f"call_req_long_recovery_example_{n}")

    model = ScriptedModel([
        AIMessage("", tool_calls=[ask("search_history", 1, query="夜场", limit=5),
                                  ask("search_history", 2, query="夜场模式", role="user", limit=5)]),
        AIMessage("", tool_calls=[ask("read_history", 3, message_id="u1", offset=0, limit=800)]),
        AIMessage("", tool_calls=[ask("read_history", 4, message_id="u1", offset=800, limit=800)]),
        AIMessage("结束"),
    ])
    state = initial_state(workspace=".", max_steps=7)
    state["messages"] = history
    sink = MemorySink()
    graph = build_agent(model=model, tools=[search_history, read_history, recall_tool_result],
                        system_prompt=PROMPT, checkpointer=False, logger=EventBus("retain", [sink]))
    result = await graph.ainvoke(state)
    assert len(model.seen) == 4 and quote not in str(model.seen[0])
    first = next(m for m in model.seen[1] if isinstance(m, ToolMessage))
    [hit] = json.loads(first.content)["hits"]
    assert quote in hit["excerpt"]
    for request, event in zip(model.seen[1:], sink.of_type("context.selected")[1:], strict=True):
        assert any(isinstance(m, ToolMessage) and m.tool_call_id == first.tool_call_id
                   and m.content == first.content for m in request)
        meta = event.data
        actual = select_context(request, meta["schema_tokens"], 100000)[1]["estimate_before"]
        assert actual == meta["estimate_after"] <= meta["limit"]
        assert len({m.tool_call_id for m in request if isinstance(m, ToolMessage)}) == sum(
            len(m.tool_calls) for m in request if isinstance(m, AIMessage))
    assert result["messages"][0].content == history[0].content
    after = [*result["messages"], HumanMessage("下一题")]
    selected, report = select_context(after, 0, 2400)
    assert report["fits"] and not any(quote in str(m.content) for m in selected)


def test_history_search_finds_later_match_beyond_title_and_space_separated_terms():
    background = "其他说明。" * 150
    line = "初版每件物品奖励 17 分。"
    text = "初版设计记录。" + background + "\n" + line + "\n" + background
    history = [HumanMessage(text), AIMessage("知道了"), HumanMessage("初版每件奖励多少分？")]
    for query in ("初版", "每件物品 奖励 分"):
        raw = invoke("search_history", history, query=query, limit=1)
        [hit] = json.loads(raw.content)["hits"]
        assert line in hit["excerpt"] == text[hit["start"]:hit["end"]]
        assert hit["length"] == len(text) and len(hit["excerpt"]) <= 200
    missing = invoke("search_history", history, query="初版 不存在的词")
    assert json.loads(missing.content)["hits"] == []
