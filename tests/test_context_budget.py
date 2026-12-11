"""上下文预算与折叠。

这里锁三件事：
1. 水位以下不动手（动了就打掉前缀缓存，更费钱）
2. 超过水位必须真的降下来——包括"每条都是最新读取"那种压不动的情况
3. 压不下来时要**失败**，不能往对话里塞一句话把会话弄死
"""

from __future__ import annotations

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver

from server.graph.build import build_agent
from server.graph.context import estimate, select_context
from server.graph.nodes import ContextOverflow
from server.obs import NullLogger

BIG = "def f():\n    return 1\n" * 700  # 约 14k 字符


def _reads(count: int, *, same_path: bool = False) -> list:
    """造 count 次"读文件"，默认每次读**不同**文件（最常见的压不动情形）。"""
    messages = [SystemMessage(content="你是工程 agent"), HumanMessage(content="把项目读一遍")]
    for index in range(count):
        call_id = f"c{index}"
        path = "src/one.py" if same_path else f"src/f{index}.py"
        messages.append(AIMessage(content="", tool_calls=[{"name": "read_file", "args": {"path": path}, "id": call_id}]))
        messages.append(ToolMessage(content=BIG, tool_call_id=call_id, name="read_file"))
    messages.append(AIMessage(content="读完了，开始改"))
    return messages


# --------------------------------------------------------------------------- #
# 水位
# --------------------------------------------------------------------------- #
def test_below_watermark_does_nothing() -> None:
    messages = _reads(3)
    before = sum(estimate(m.content) for m in messages)
    selected, report = select_context(messages, 0, before * 4)

    assert report["compact"] is False
    assert report["changes"] == [] and report["folded"] == 0
    assert selected == messages


def test_above_watermark_compacts_to_target() -> None:
    messages = _reads(60)
    _, report = select_context(messages, 0, 258048, target=103219)

    assert report["compact"] is True
    assert report["estimate_before"] > report["limit"] * 0.95
    assert report["estimate_after"] <= 103219
    assert report["fits"] is True


def test_all_latest_reads_can_still_be_compacted() -> None:
    """60 个不同文件 = 60 条"最新读取"，旧逻辑在这里一条都压不掉。"""
    messages = _reads(60)
    selected, report = select_context(messages, 0, 258048, target=103219)

    assert report["changes"], "受保护消息占满时，仍然必须能压下来"
    assert report["fits"] is True


# --------------------------------------------------------------------------- #
# 摘记
# --------------------------------------------------------------------------- #
def test_fold_records_facts_in_digest() -> None:
    messages = _reads(40)
    # 在很靠前的位置放一次编辑：折叠是从最旧的轮次开始的
    messages.insert(2, AIMessage(content="", tool_calls=[
        {"name": "edit_file", "args": {"path": "src/core.py"}, "id": "edit"}]))
    messages.insert(3, ToolMessage(content="已修改 src/core.py", tool_call_id="edit", name="edit_file"))

    # 目标压到很小，逼它从"压内容"走到"整轮折叠"
    selected, report = select_context(messages, 0, 30000, target=600)
    digest = report["digest"]

    assert report["folded"] > 0
    assert digest["goal"] == "把项目读一遍"
    assert "src/core.py" in digest["edited"]
    assert any(m.name == "context_digest" for m in selected), "折叠后要留下摘记"


def test_digest_is_reused_across_turns() -> None:
    """上一轮折掉的事实，下一次压缩不能丢。"""
    first = _reads(40)
    _, report = select_context(first, 0, 30000, target=600)
    digest = report["digest"]
    assert digest["files"] and digest["goal"]

    second = _reads(3)  # 新一轮里只剩很少的消息
    _, again = select_context(second, 0, 30000, target=600, digest=digest)

    assert again["digest"]["goal"] == digest["goal"]
    assert set(digest["files"]) & set(again["digest"]["files"])


def test_recent_turns_are_given_up_when_they_alone_do_not_fit() -> None:
    """最近几轮本身就超预算时，宁可少留几轮也要让它能继续——硬预算优先。"""
    messages = [SystemMessage(content="sys"), HumanMessage(content="任务")]
    for index in range(6):
        call_id = f"c{index}"
        messages.append(AIMessage(content="", tool_calls=[
            {"name": "read_file", "args": {"path": f"f{index}.py"}, "id": call_id}]))
        messages.append(ToolMessage(content=BIG, tool_call_id=call_id, name="read_file"))

    # 每组约 4.7k token：保留 3 组就装不下，必须退到 2 组
    selected, report = select_context(messages, 0, 12000, target=4800)

    assert report["fits"] is True
    assert report["folded"] > 0
    kept = sum(1 for m in selected if m.type == "tool")
    assert kept < 3, f"应该让步保留更少的最近轮次，实际留下 {kept} 组"


def test_citation_receipts_are_never_folded() -> None:
    """规则检索的结果带着可引用的 query_id，折掉就引用不了了。"""
    receipt = ToolMessage("规则检索 query_id=abc123 修订=r1\n{...}", name="search_rules", tool_call_id="lookup")
    messages = [
        SystemMessage(content="sys"), HumanMessage(content="问题"),
        AIMessage(content="", tool_calls=[{"name": "search_rules", "args": {"question": "x"}, "id": "lookup"}]),
        receipt,
        AIMessage(content="柱状图"),
    ]

    selected, report = select_context(messages, 0, 50, target=10)

    assert any(getattr(m, "tool_call_id", None) == "lookup" for m in selected), "凭据被折掉了"
    assert "abc123" in next(m.content for m in selected if getattr(m, "tool_call_id", None) == "lookup")


# --------------------------------------------------------------------------- #
# 压不下来时必须失败，而不是把会话写死
# --------------------------------------------------------------------------- #
def test_single_huge_message_reports_not_fitting() -> None:
    messages = [SystemMessage(content="sys"), HumanMessage(content="x" * 200_000)]
    _, report = select_context(messages, 0, 20_000)

    assert report["fits"] is False


async def test_overflow_fails_run_without_polluting_history(monkeypatch, tmp_path) -> None:
    """超预算要抛出去让 run 失败；绝不能往 thread 里塞一句"超窗口"。"""
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "8000")
    model = __import__("tests.test_graph", fromlist=["ScriptedModel"]).ScriptedModel(
        [AIMessage(content="不该走到这里")]
    )
    graph = build_agent(model=model, tools=[], checkpointer=MemorySaver(), logger=NullLogger())
    state = {
        "messages": [HumanMessage(content="x" * 100_000)],
        "workspace": str(tmp_path),
        "budget": {"max_steps": 5, "steps_used": 0, "max_tokens": 0, "tokens_used": 0},
        "approvals": [],
        "digest": {},
    }

    with pytest.raises(ContextOverflow):
        await graph.ainvoke(state, config={"configurable": {"thread_id": "overflow"}})

    snapshot = await graph.aget_state({"configurable": {"thread_id": "overflow"}})
    kept = snapshot.values.get("messages") or []
    assert len(kept) == 1, f"历史被写脏了：{len(kept)} 条"
    assert model.calls == 0
