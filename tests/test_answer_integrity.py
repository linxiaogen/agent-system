"""普通对话的模型原答、工具和对外回答必须能分别验收。"""
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.state import initial_state
from server.tools.conversation import read_history, search_history
from tests.test_graph import ScriptedModel, _tool_call


@pytest.mark.parametrize("tools,body,bad", [
    ([search_history, read_history], "每块 13 分，同一局只记一次。", "【历史:首轮目标】"),
    ([], "只有拒绝分支跑过。", "【历史:run-deny】【历史:read-branches】"),
    ([], "没有可核对的引用。", "【历史:aaaaaaaaaaaa】"),
])
async def test_without_retrieval_no_spurious_history_link(tools, body, bad):
    sink = MemorySink()
    model = ScriptedModel([AIMessage(body + bad)])
    graph = build_agent(model=model, tools=tools, logger=EventBus("sample", [sink]), checkpointer=False)
    state = initial_state(workspace=".", task="根据摘要回答", max_steps=3)
    result = await graph.ainvoke(state)
    assert result["messages"][-1].content == body
    assert sink.of_type("llm.response")[0].data["message"]["content"] == body + bad
    assert sink.of_type("answer.checked")[0].data["invalid_refs"] == bad.count("【")
    assert model.calls == 1


async def test_only_exact_visible_hit_from_this_turn_survives():
    history = [HumanMessage("档案💡在东楼。"), AIMessage("知道了"), HumanMessage("档案在哪？")]
    call = _tool_call("search_history", {"query": "档案"}, "lookup")
    receipt = search_history.invoke({"type": "tool_call", "name": "search_history",
                                     "args": {"messages": history, "query": "档案"}, "id": "lookup"})
    data = json.loads(receipt.content)
    ref = data["hits"][0]["ref"]
    data["hits"][0]["excerpt"] = "在西楼。"
    forged = receipt.model_copy(update={"content": json.dumps(data)})
    other = ToolMessage(receipt.content, name="read_file", tool_call_id="lookup")
    for suffix, expected in [
        ([call, receipt], ref),
        ([call, forged], ""),
        ([call, other], ""),
        ([call, receipt, AIMessage("东楼" + ref), HumanMessage("再说一次")], ""),
    ]:
        state = initial_state(workspace=".", max_steps=3)
        state["messages"] = history + suffix
        model = ScriptedModel([AIMessage("东楼" + ref + "【历史:首轮】")])
        result = await build_agent(model=model, tools=[search_history], checkpointer=False).ainvoke(state)
        assert result["messages"][-1].content == "东楼" + expected


def test_shared_first_prompt_does_not_advertise_unavailable_protocols(monkeypatch):
    from evals.history_recovery.run import setup

    for name in ("AGENT_CONTEXT_BUDGET", "AGENT_OUTPUT_RESERVE", "AGENT_CONTEXT_TARGET"):
        monkeypatch.setenv(name, "")
    prompts = [setup(mode, [HumanMessage("有记录吗？")])[3][0].content for mode in "ABC"]
    assert len(set(prompts)) == 1
    for token in ("search_history", "read_history", "【历史:"):
        assert token not in prompts[0]


SIMULATED = """<｜DSML｜ calls>
<｜DSML｜ invoke name="search_history">
<｜DSML｜ parameter name="query" string="true">排行榜 保存 天</｜DSML｜ parameter>
</｜DSML｜ invoke>
</｜DSML｜ calls>"""


async def test_protocol_text_is_not_a_call_or_answer_and_repair_is_billed():
    sink = MemorySink()
    usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
    answer = "没有这项约定，无法确认。"
    model = ScriptedModel([AIMessage(SIMULATED, usage_metadata=usage), AIMessage(answer, usage_metadata=usage)])
    graph = build_agent(model=model, tools=[], logger=EventBus("sample", [sink]), checkpointer=False)
    state = initial_state(workspace=".", task="排行榜数据保留多久？", max_steps=3)
    result = await graph.ainvoke(state)
    assert [m.content for m in result["messages"]] == [state["messages"][0].content, answer]
    assert model.calls == result["budget"]["steps_used"] == 2
    assert result["budget"]["tokens_used"] == result["messages"][-1].usage_metadata["total_tokens"] == 24
    assert [e.data["message"]["content"] for e in sink.of_type("llm.response")] == [SIMULATED, answer]
    assert not sink.of_type("tool.call") and not sink.of_type("tool.result")
    assert "自然语言" in model.seen[1][0].content and SIMULATED not in str(model.seen[1])


@pytest.mark.parametrize("steps,tokens,expected", [(3, 0, 2), (1, 0, 1), (3, 11, 1)])
async def test_simulated_call_fallback_is_bounded(steps, tokens, expected):
    usage = {"input_tokens": 10, "output_tokens": 2, "total_tokens": 12}
    model = ScriptedModel([AIMessage(SIMULATED, usage_metadata=usage)])
    state = initial_state(workspace=".", task="找一下", max_steps=steps, max_tokens=tokens)
    result = await build_agent(model=model, tools=[search_history], checkpointer=False).ainvoke(state)
    assert model.calls == expected
    assert "未返回有效回答" in result["messages"][-1].content
    assert result["messages"][-1].usage_metadata["total_tokens"] == expected * 12
    assert not any(isinstance(m, ToolMessage) for m in result["messages"])


async def test_simulated_call_removed_but_explanatory_code_is_preserved():
    example = "示例\n```xml\n" + SIMULATED + "\n```"
    model = ScriptedModel([AIMessage(example + "\n" + SIMULATED)])
    result = await build_agent(model=model, tools=[], checkpointer=False).ainvoke(
        initial_state(workspace=".", task="举个协议示例", max_steps=3))
    assert result["messages"][-1].content == example and model.calls == 1


@pytest.mark.parametrize("chunks,final", [
    (["按记录", "【", "历史:首轮", "目标】。"], "按记录。"),
    (["<", "｜DSML｜ calls>", "</｜DSML｜ calls>", "没有依据"], "没有依据"),
    (["X < ", "2", " 时停止"], "X < 2 时停止"),
])
def test_stream_never_exposes_unchecked_protocol_or_ref(chunks, final):
    from langchain_core.messages import AIMessageChunk
    from server.stream.translate import Translator

    sink = MemorySink()
    tr = Translator(EventBus("sample", [sink]))
    for chunk in chunks:
        tr.feed("messages", (AIMessageChunk(chunk), {"langgraph_node": "agent"}))
    tr.feed("updates", {"agent": {"messages": [AIMessage(final)]}})
    assert "".join(e.data["text"] for e in sink.of_type("msg.delta")) == final
    assert tr.final_text == final


async def test_tool_free_repair_retains_a_shrunken_verified_hit(monkeypatch):
    from evals.history_recovery.run import PROMPT, SPEC, load, seed
    from server.graph.context import select_context
    from server.tools.history import recall_tool_result

    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "7296")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "4096")
    monkeypatch.setenv("AGENT_CONTEXT_TARGET", "0.4")
    spec = load(SPEC)
    question = spec["cases"][2]["question"]
    quote = spec["history"]["night"]
    messages = seed(3, spec["history"], []) + [HumanMessage(question)]
    for i, (tool, args) in enumerate([
        (search_history, {"query": "夜场"}),
        (search_history, {"query": "夜场模式", "role": "user"}),
        (read_history, {"message_id": "u1", "offset": 0, "limit": 800}),
        (read_history, {"message_id": "u1", "offset": 800, "limit": 800}),
    ]):
        call = _tool_call(tool.name, args, "receipt-" + str(i))
        result = tool.invoke({"type": "tool_call", "name": tool.name, "id": "receipt-" + str(i),
                              "args": {**args, "messages": messages}})
        if not i:
            hit = json.loads(result.content)["hits"][0]
        messages.extend([call, result])
    state = initial_state(workspace=".", max_steps=7)
    state["messages"] = messages
    model = ScriptedModel([AIMessage(SIMULATED), AIMessage(quote + hit["ref"])])
    sink = MemorySink()
    graph = build_agent(model=model, tools=[search_history, read_history, recall_tool_result],
                        system_prompt=PROMPT, logger=EventBus("sample", [sink]), checkpointer=False)
    result = await graph.ainvoke(state)
    assert len(model.seen) == 2
    assert any(quote in m.content and hit["ref"] in m.content for m in model.seen[-1])
    assert result["messages"][-1].content == quote + hit["ref"]
    cost = select_context(model.seen[-1], 0, 100_000)[1]["estimate_before"]
    assert sink.of_type("context.selected")[-1].data["estimate_after"] == cost <= 3200
