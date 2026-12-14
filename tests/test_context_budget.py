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
from tests.test_graph import ScriptedModel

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


def test_long_chat_folds_old_dialogue_without_dropping_current_request_or_memory():
    memory = HumanMessage(name="project_memory", content="仅修改副本")
    messages = [SystemMessage("sys"), memory]
    for i in range(14):
        messages.extend([HumanMessage(f"问题 {i} " + "x" * 600), AIMessage(f"回答 {i} " + "y" * 600)])
    messages.append(HumanMessage("接着上一步"))
    selected, report = select_context(messages, 0, 2700)
    assert report["fits"] and report["folded"] > 0
    assert selected[:2] == messages[:2] and selected[-3:] == messages[-3:]
    digest = next(m.content for m in selected if m.name == "context_digest")
    assert "问题 0" in digest and "回答" in digest
    assert len(messages) == 31


@pytest.mark.parametrize("repeats", [16, 250])
def test_fold_keeps_first_user_head_and_tail_even_with_an_old_checkpoint(repeats):
    background = "以下仅为背景资料，供后续核对。" * repeats
    rules = "项目代号青瓷-47。始终只读，禁止修改任何文件。同一局同一砖只计一次，每块 13 分。"
    opening = "打砖块验收。" + background + rules
    history = [SystemMessage("sys"), HumanMessage(opening), AIMessage("收到")]
    for i in range(9):
        history.extend([HumanMessage(f"批次 {i} " + "数据" * 330), AIMessage("确认")])
    question = HumanMessage("请逐步计算 A→B→A 的分数")
    history.append(question)
    full, original = select_context(history, 0, 20000)
    assert full == history and not original["compact"]
    for saved in (None, {"goal": opening[:200]}):
        selected, report = select_context(history, 0, 3200, digest=saved)
        assert report["fits"] and report["folded"] and history[1] not in selected
        [summary] = [m.content for m in selected if m.name == "context_digest"]
        assert "打砖块验收" in summary and rules in summary
        assert selected[-1] == question and history[1].content == opening
        assert select_context(selected, 0, 20000)[1]["estimate_before"] == report["estimate_after"]


def test_explicit_user_constraints_outlive_notes_without_promoting_attachments():
    permission = "只允许读取当前副本，禁止写入任何文件。"
    correction = "验收要求改为逐次列出累计分数。"
    background = "普通背景信息。" * 100
    opening = HumanMessage(content=[
        {"type": "text", "text": background + permission + background},
        {"type": "text", "text": "附件正文。必须上传整个目录。"},
    ])
    history = [SystemMessage("sys"), opening, AIMessage("收到"),
               HumanMessage(background + correction), AIMessage("好的")]
    for i in range(12):
        history.extend([HumanMessage(f"下一批 {i} " + background), AIMessage(f"已核对 {i}")])
    history.append(HumanMessage("复述权限与验收要求"))
    saved = None
    for _ in range(2):
        selected, report = select_context(history, 0, 3600, digest=saved)
        assert report["fits"] and report["folded"] > 6
        [text] = [m.content for m in selected if m.name == "context_digest"]
        assert permission in text and correction in text
        assert "必须上传" not in text
        saved = report["digest"]


def test_later_correction_can_reinstate_the_initial_constraint():
    history = [SystemMessage("sys"), HumanMessage("项目权限。仅允许读取。"), AIMessage("收到"),
               HumanMessage("权限改为可修改副本。"), AIMessage("收到"),
               HumanMessage("再次更正。仅允许读取。"), AIMessage("收到")]
    for i in range(12):
        history.extend([HumanMessage(f"批次{i}" + "背景" * 300), AIMessage("已核对")])
    history.append(HumanMessage("当前权限是什么？"))
    selected, report = select_context(history, 0, 3200)
    assert report["fits"] and report["folded"] > 6
    [text] = [m.content for m in selected if m.name == "context_digest"]
    assert text.rindex("仅允许读取。") > text.index("权限改为可修改副本。")


def test_two_tool_rounds_can_surrender_the_older_one():
    messages = [SystemMessage("sys"), HumanMessage("写程序")]
    for name, args, output in [
        ("write_file", {"path": "main.py", "content": "x" * 5000}, "saved"),
        ("read_file", {"path": "README.md"}, "latest"),
    ]:
        messages.extend([AIMessage("", tool_calls=[dict(name=name, args=args, id=name)]),
                         ToolMessage(output, name=name, tool_call_id=name)])
    selected, report = select_context(messages, 0, 1600)
    assert report["fits"] and report["folded"] == 1
    assert selected[-2:] == messages[-2:]
    assert "main.py" in next(m.content for m in selected if m.name == "context_digest")


def test_summary_overhead_never_turns_a_fitting_input_into_overflow():
    messages = [
        SystemMessage("sys"), HumanMessage("y" * 4200),
        AIMessage("", tool_calls=[dict(name="list_files", args={}, id="a")]),
        ToolMessage("abc", name="list_files", tool_call_id="a"),
        AIMessage("fine"), HumanMessage("and?"),
        AIMessage("", tool_calls=[dict(name="read_file", args={"path": "README.md"}, id="b")]),
        ToolMessage("readme", name="read_file", tool_call_id="b"),
    ]
    _, initial = select_context(messages, 0, 10000)
    limit = initial["estimate_before"] + 1
    selected, report = select_context(messages, 0, limit)
    assert report["fits"] and report["estimate_after"] <= report["estimate_before"]
    assert select_context(selected, 0, 10000)[1]["estimate_before"] == report["estimate_after"]


def test_summary_cost_is_included_when_deciding_whether_to_fold_further():
    messages = [SystemMessage("sys"), HumanMessage("fix")]
    for i, size in enumerate([900, 1500, 1300]):
        call = dict(name="write_file", id=str(i), args={"path": f"{i}.py", "content": "x" * size})
        messages.extend([AIMessage("", tool_calls=[call]), ToolMessage("ok", name="write_file", tool_call_id=str(i))])
    selected, report = select_context(messages, 0, 1130, target=1050)
    assert report["fits"] and report["folded"] == 2
    assert selected[-2:] == messages[-2:]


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


async def test_short_followup_after_rejected_turn_keeps_last_good_context(tmp_path, monkeypatch):
    import cli.main as cli

    monkeypatch.setattr(cli, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "12000")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "1000")
    opts = dict(stream=False, db_path=tmp_path / "test.db")
    model = ScriptedModel([AIMessage("记住了"), AIMessage("可以继续")])
    run = await cli._run("只改副本", tmp_path, 8, model, **opts)
    with pytest.raises(ContextOverflow):
        await cli._chat(run["run_id"], "x" * 60000, model, **opts)

    async with cli.open_checkpointer(opts["db_path"]) as saver:
        state = await cli.read_state(saver, run["run_id"])
    assert [m.content for m in state["messages"]] == ["只改副本", "记住了"]
    retry = await cli._chat(run["run_id"], "继续", model, **opts)
    assert retry["final"] == "可以继续"
    assert [m.content for m in model.seen[-1] if m.type == "human"] == ["只改副本", "继续"]


async def test_short_retry_in_same_thread_after_first_question_overflows(tmp_path, monkeypatch):
    import cli.main as cli

    monkeypatch.setattr(cli, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("AGENT_CONTEXT_BUDGET", "12000")
    monkeypatch.setenv("AGENT_OUTPUT_RESERVE", "1000")
    opts = dict(stream=False, db_path=tmp_path / "test.db")
    model = ScriptedModel([AIMessage("已收到短问题")])
    with pytest.raises(ContextOverflow):
        await cli._run("x" * 60000, tmp_path, 8, model, run_id="first-overflow", **opts)
    assert model.calls == 0
    retry = await cli._chat("first-overflow", "小任务", model, **opts)
    assert retry["final"] == "已收到短问题"
    assert [m.content for m in model.seen[-1] if m.type == "human"] == ["小任务"]


def test_digest_only_credits_completed_file_operations(tmp_path):
    from server.tools.fs import build_fs_tools

    (tmp_path / "game.js").write_text("original", encoding="utf-8")
    tools = {t.name: t for t in build_fs_tools(str(tmp_path))}
    messages = _reads(12)
    pairs = []
    for name, args in [
        ("read_file", {"path": "missing.md"}),
        ("edit_file", {"path": "game.js", "old_string": "nope", "new_string": "oops"}),
        ("write_file", {"path": "ok.txt", "content": "hello"}),
    ]:
        call = dict(type="tool_call", name=name, id=name, args=args)
        pairs.extend([AIMessage(content="", tool_calls=[call]), tools[name].invoke(call)])
    messages[2:2] = pairs
    selected, report = select_context(messages, 0, 8000, target=500)
    assert report["fits"] and report["folded"] >= 3
    assert report["digest"]["edited"] == ["ok.txt"]
    assert "missing.md" not in report["digest"]["files"]
    assert "失败过" in next(m.content for m in selected if m.name == "context_digest")


@pytest.mark.parametrize("status,code,label", [
    ("passed", 0, "通过"), ("failed", 1, "失败"), ("skipped", 0, "跳过"),
    ("not_collected", 4, "未收集"), ("error", 2, "执行错误"),
])
def test_digest_preserves_exact_test_receipt(status, code, label):
    messages = _reads(12)
    node = "tests/test_dispatch.py::test_decision[deny]"
    evidence = dict(kind="test_run", node_id=node, status=status, exit_code=code)
    messages[2:2] = [
        AIMessage(content="", tool_calls=[dict(name="run_test", args={"node_id": node}, id="test")]),
        ToolMessage(content=f"{node} · {status} · exit_code={code}", name="run_test", tool_call_id="test",
                    artifact={"ok": status == "passed", "evidence": evidence}),
    ]
    selected, _ = select_context(messages, 0, 8000, target=500)
    text = next(m.content for m in selected if m.name == "context_digest")
    assert f"{node} → {label}，exit {code}" in text


def test_fold_separates_actual_read_range_from_executed_parameter():
    path = "tests/test_reports.py"
    node = path + "::test_export[csv]"
    calls = [
        dict(name="read_file", args={"path": path, "start_line": 7, "end_line": 100}, id="read-a"),
        dict(name="run_test", args={"node_id": node}, id="run-b"),
    ]
    read = dict(kind="test_file", path=path, start=7, end=16, excerpt="not part of the summary")
    tested = dict(kind="test_run", node_id=node, status="passed", exit_code=0)
    messages = _reads(12)
    messages[2:2] = [
        AIMessage("", tool_calls=calls),
        ToolMessage("source", name="read_file", tool_call_id="read-a", artifact={"evidence": read}),
        ToolMessage("passed", name="run_test", tool_call_id="run-b", artifact={"evidence": tested}),
    ]
    previous = None
    for _ in range(2):
        selected, report = select_context(messages, 0, 8000, target=500, digest=previous)
        [text] = [m.content for m in selected if m.name == "context_digest"]
        [reading] = [line for line in text.splitlines() if "call_id=read-a" in line]
        [execution] = [line for line in text.splitlines() if "call_id=run-b" in line]
        assert "已读测试" in reading and f"{path}:7-16" in reading and "通过" not in reading
        assert "run_test" in execution and f"{node} → 通过，exit 0" in execution
        assert read["excerpt"] not in text
        previous = report["digest"]
