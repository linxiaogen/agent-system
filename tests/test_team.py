"""M4：supervisor + 子图 worker + reflection 回环。

两个要害：
1. worker 必须**真的跑子图**（能看到 tool 调用），否则 M4 就退化成 M3 了；
2. 评审说「不够」时要能**再派一轮**，而且轮数到顶必须收尾，不能自我反省到天亮。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver

from server.events import EventBus, MemorySink
from server.graph.team import (
    build_team_agent,
    extract_json,
    normalise_assignments,
)

ACCEPT = {"verdict": "accept", "summary": "项目是一个 LangGraph 练手 agent，模块划分清晰。"}


class TeamModel:
    """按 system prompt 分角色；worker 会先调 read_file，拿到结果后才作答。"""

    def __init__(self, reviews: list[dict] | None = None, assignments: list[dict] | None = None):
        self.reviews = list(reviews or [])
        self.assignments = assignments or [
            {"role": "文档", "brief": "读 README，总结项目定位"},
            {"role": "结构", "brief": "列目录，说明模块划分"},
        ]
        self.roles: list[str] = []

    def bind_tools(self, tools, **kwargs):  # noqa: ANN001, ARG002
        return self

    async def ainvoke(self, messages, **kwargs):  # noqa: ANN001, ARG002
        system = str(messages[0].content)

        if "调研 worker" in system:
            self.roles.append("worker")
            done = any(getattr(m, "type", "") == "tool" for m in messages)
            if not done:
                return AIMessage(content="", tool_calls=[{
                    "name": "read_file",
                    "args": {"path": "README.md"},
                    "id": f"c{len(self.roles)}",
                }])
            outputs = [str(m.content) for m in messages if getattr(m, "type", "") == "tool"]
            return AIMessage(content=f"依据文件：{outputs[-1][:30]}")

        if "把任务拆成" in system:
            self.roles.append("plan")
            return AIMessage(content=json.dumps({"assignments": self.assignments}, ensure_ascii=False))

        self.roles.append("review")
        verdict = self.reviews.pop(0) if self.reviews else ACCEPT
        return AIMessage(content=json.dumps(verdict, ensure_ascii=False))


def _state(task: str = "评审这个项目") -> dict:
    return {
        "task": task,
        "workspace": ".",
        "assignments": [],
        "results": [],
        "review": "",
        "summary": "",
        "round": 1,
    }


async def _run(tmp_path: Path, model: TeamModel, *, selected_files: tuple[str, ...] = ()):
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    (workspace / "README.md").write_text("# demo\n\n这是一个演示项目。\n", encoding="utf-8")

    sink = MemorySink()
    bus = EventBus("team-1", [sink])
    graph = build_team_agent(
        model=model,
        workspace=str(workspace),
        logger=bus,
        n=2,
        max_rounds=2,
        selected_files=selected_files,
        checkpointer=MemorySaver(),
    )
    result = await graph.ainvoke(
        _state(), config={"configurable": {"thread_id": "team-1"}, "recursion_limit": 30}
    )
    return result, sink


async def test_supervisor_dispatches_two_workers_subgraphs(tmp_path: Path) -> None:
    model = TeamModel()
    result, sink = await _run(tmp_path, model)

    assert len(result["assignments"]) == 2
    assert len(result["results"]) == 2, "两个 worker 各交回一份调研"

    # 关键：worker 是子图，必须真的执行过工具，而不是一次干巴巴的模型调用
    for item in result["results"]:
        assert item["tools"] >= 1, f"{item['role']} 没有读过文件，子图没跑起来"
        assert item["steps"] >= 2
        assert item["text"].startswith("依据文件：")

    assert result["summary"] == ACCEPT["summary"]
    assert sink.types.count("team.planned") == 1
    assert sink.types.count("team.worker") == 2
    assert sink.types.count("team.accepted") == 1
    assert "team.revise" not in sink.types

    # worker 的内部工具调用要能被看到（以前用 ainvoke，子图的事件全丢了，
    # 界面上只有一个 tools=N 计数，看不出它读过哪些文件）
    calls = [event for event in sink.events if event.type == "worker.tool.call"]
    results = [event for event in sink.events if event.type == "worker.tool.result"]
    assert calls, "worker 的工具调用应该发 worker.tool.call"
    assert results, "worker 的工具结果应该发 worker.tool.result"
    assert {event.data["worker"] for event in calls} == {0, 1}
    assert {event.data["name"] for event in calls} == {"read_file"}
    assert all("evidence" not in event.data for event in results)
    # 子图的过程不能污染主图：不能有 worker 发出来的 msg.delta / tool.call
    assert "tool.call" not in sink.types
    assert "msg.delta" not in sink.types


async def test_review_can_send_workers_back(tmp_path: Path) -> None:
    """reflection 回环：第一次评审不通过 → 再派一份补充调研 → 第二次通过。"""
    model = TeamModel(reviews=[
        {
            "verdict": "revise",
            "feedback": "缺部署与安全边界",
            "assignments": [{"role": "部署", "brief": "读 DESIGN 的部署章节"}],
        },
        ACCEPT,
    ])
    result, sink = await _run(tmp_path, model, selected_files=("README.md",))

    assert sink.types.count("team.revise") == 1
    assert sink.types.count("team.planned") == 1, "返工不重新走计划，直接按 feedback 派活"
    # 第一轮 2 份 + 第二轮 1 份
    assert len(result["results"]) == 3
    assert result["results"][-1]["round"] == 2
    assert result["results"][-1]["role"] == "部署"
    assert result["summary"] == ACCEPT["summary"]
    assert sink.types.count("team.accepted") == 1

    for kind in ("worker.tool.call", "worker.tool.result"):
        assert sorted((e.data["round"], e.data["worker"]) for e in sink.of_type(kind)) == [
            (1, 0), (1, 1), (2, 0)
        ]
    for event in sink.of_type("worker.tool.result"):
        proof = event.data["evidence"]
        assert event.data["ok"] and event.data["path"] == proof["path"] == "README.md"
        assert (proof["start"], proof["end"], proof["excerpt"]) == (1, 3, "# demo\n\n这是一个演示项目。")
    first_requests = [
        e for e in sink.of_type("llm.request") if e.data["step"] in ("supervisor-plan", 1)
    ]
    assert len(first_requests) == 4
    for request in first_requests:
        human = next(m["content"] for m in request.data["messages"] if m["type"] == "human")
        assert '用户选择的材料（相对工作区的路径）：["README.md"]' in human
        if request.data["step"] == 1:
            assert "【读取:凭据ID:起始行-结束行】" in human
    worker_requests = [e.data for e in sink.of_type("llm.request") if isinstance(e.data["step"], int)]
    assert sorted((r["round"], r["worker"], r["step"]) for r in worker_requests) == [
        (1, 0, 1), (1, 0, 2), (1, 1, 1), (1, 1, 2), (2, 0, 1), (2, 0, 2)
    ]
    reviews = [e for e in sink.of_type("llm.request") if e.data["step"] == "supervisor-review"]
    assert len(reviews) == 2
    assert all("保留 worker 给出的【读取:" in e.data["messages"][0]["content"] for e in reviews)


@pytest.mark.parametrize(("missing", "expected"), [
    (None, (69, 27, 96)),
    ("worker", (61, 23, 84)),
    ("plan", (59, 24, 83)),
])
async def test_team_terminal_usage_counts_actual_calls(tmp_path, monkeypatch, missing, expected):
    """Two parallel workers plus a revised assignment. The receipt counts tool decisions and findings."""
    from cli import main as cli
    from evals.context_stats import load

    monkeypatch.setenv("AGENT_CONTEXT_STATS", str(tmp_path / "stats.jsonl"))

    class MeteredModel(TeamModel):
        async def ainvoke(self, messages, **kwargs):
            reply = await super().ainvoke(messages, **kwargs)
            role = self.roles[-1]
            if role == "worker":
                if missing == "worker" and not reply.tool_calls and messages[1].content == "复核":
                    return reply
                inp, out = (5, 2) if reply.tool_calls else (8, 4)
            else:
                if missing == role:
                    return reply
                inp, out = 10, 3
            return reply.model_copy(update={"usage_metadata": {
                "input_tokens": inp, "output_tokens": out, "total_tokens": inp + out,
            }})

    workspace = tmp_path / "work"
    workspace.mkdir()
    (workspace / "README.md").write_text("demo", encoding="utf-8")
    monkeypatch.setattr(cli, "LOG_DIR", tmp_path / "logs")
    model = MeteredModel(reviews=[{
        "verdict": "revise", "assignments": [{"role": "复核", "brief": "复核"}],
    }, ACCEPT])
    report = await cli._team("审查", workspace, 2, model, run_id="team-usage", db_path=tmp_path / "db")
    assert model.roles.count("worker") == 6
    assert model.roles.count("plan") == 1
    assert model.roles.count("review") == 2
    terminal = json.loads(Path(report["log"]).read_text(encoding="utf-8").splitlines()[-1])
    totals = dict(zip(("input_tokens", "output_tokens", "total_tokens"), expected))
    assert terminal["type"] == "run.finished"
    assert terminal["data"]["usage"] == report["usage"] == totals
    assert terminal["data"]["usage_complete"] is report["usage_complete"] is (missing is None)
    [row] = load()
    assert (row["mode"], row["steps"], row["tokens"]) == ("team", 9, expected[2])
    assert row["usage_complete"] is (missing is None)


async def test_round_cap_forces_a_summary(tmp_path: Path) -> None:
    """评审一直不通过也必须收尾，并把现有结论兜住。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "README.md").write_text("# demo\n", encoding="utf-8")

    model = TeamModel(reviews=[
        {"verdict": "revise", "feedback": "还不行", "assignments": [{"role": "再查", "brief": "再查一遍"}]},
        {"verdict": "revise", "feedback": "还是不行", "assignments": [{"role": "再再查", "brief": "再再查一遍"}]},
    ])
    graph = build_team_agent(
        model=model, workspace=str(workspace), n=2, max_rounds=1,
        checkpointer=MemorySaver(),
    )
    result = await graph.ainvoke(
        _state(), config={"configurable": {"thread_id": "team-cap"}, "recursion_limit": 30}
    )

    assert result["summary"], "轮数到顶也必须给出结论"
    assert "上限" in result["summary"]
    assert len(result["results"]) == 2, "cap=1 时不该再派第二轮"


async def test_stopped_worker_is_flagged_not_passed_off_as_answer(tmp_path: Path) -> None:
    """worker 撞预算时不能把「已达到步数上限」当成结论交给 supervisor。"""

    class GreedyModel(TeamModel):
        async def ainvoke(self, messages, **kwargs):  # noqa: ANN001, ANN202
            system = str(messages[0].content)
            if "调研 worker" in system:
                # 永远在读同一个文件，从不给结论
                return AIMessage(content="", tool_calls=[{
                    "name": "read_file", "args": {"path": "README.md"}, "id": "loop",
                }])
            return await super().ainvoke(messages, **kwargs)

    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "README.md").write_text("# demo\n", encoding="utf-8")

    graph = build_team_agent(
        model=GreedyModel(),
        workspace=str(workspace),
        n=1,
        max_rounds=1,
        max_worker_steps=2,
        checkpointer=MemorySaver(),
    )
    result = await graph.ainvoke(
        _state(), config={"configurable": {"thread_id": "team-stopped"}, "recursion_limit": 30}
    )

    (finding,) = result["results"]
    assert finding["stopped"] is True
    assert "未完成" in finding["text"]
    assert "已达到步数上限" not in finding["text"]


def test_extract_json_is_lenient() -> None:
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('好的：\n```json\n{"verdict": "accept"}\n```') == {"verdict": "accept"}
    assert extract_json("没有 JSON") is None
    assert extract_json("") is None
    assert extract_json('{"broken": ') is None


def test_normalise_assignments_falls_back() -> None:
    fallback = normalise_assignments(None, task="评审项目", limit=2)
    assert fallback == [{"role": "调研", "brief": "调研并回答：评审项目"}]

    # 字符串数组也能吃
    assert normalise_assignments({"assignments": ["看看 README"]}, task="t", limit=2) == [
        {"role": "worker-1", "brief": "看看 README"}
    ]
    # 超过上限就截断
    many = {"assignments": [{"role": f"r{i}", "brief": f"b{i}"} for i in range(5)]}
    assert len(normalise_assignments(many, task="t", limit=2)) == 2


def test_worker_only_gets_readonly_tools(tmp_path: Path, monkeypatch) -> None:
    """worker 是调研员：只读，不给 write_file / edit_file。

    这条边界必须落在**代码**上，不能只写在 prompt 里——子图没有审批闸门，
    模型只要决定写就直接写了。之前 build_fs_tools 返回四个工具全给了 worker，
    prompt 却写着"你不能写文件"，两边矛盾。
    """
    from server.tools.fs import build_fs_tools
    import server.graph.team as team_module

    seen: dict = {}
    real = team_module.build_fs_tools

    def spy(workspace, **kwargs):  # noqa: ANN001
        seen.update(kwargs)
        return real(workspace, **kwargs)

    monkeypatch.setattr(team_module, "build_fs_tools", spy)
    build_team_agent(model=TeamModel(), workspace=str(tmp_path))

    assert seen.get("readonly") is True, "worker 子图必须用只读工具"

    names = [tool.name for tool in build_fs_tools(str(tmp_path), readonly=True)]
    # 只读 = 不能写、不能执行；搜索是只读的，给 worker 反而更省上下文
    assert names == ["list_files", "read_file", "search_text"]
    assert not {"write_file", "edit_file", "run_command"} & set(names)
