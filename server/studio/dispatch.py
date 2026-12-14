"""一次审批只派出一个打砖块修复 worker。"""
from __future__ import annotations

from time import perf_counter

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from server.graph.build import build_agent
from server.graph.policy import decision_status
from server.graph.state import AgentState
from server.graph.team import run_worker
from server.studio import case, regressions
from server.studio.rules import fingerprint


class DispatchState(AgentState):
    breakout_dispatch: bool
    challenge_project: str
    problem: dict
    brief: str


ROLE = "打砖块修复 worker"
SCOPE = {"worker": ROLE, "task": case.TASK, "file": "game.js"}
CALL_ID = "breakout-repair"


def build_dispatch(model, workspace, saver, bus, capture, *, database, model_factory):
    async def baseline(state):
        await capture(state)
        return {}

    def choose_problem(state):
        sequence = interrupt({"kind": "question", "question": "选择碰撞顺序后，把题目交给 Agent 修复。"})
        spec = regressions.problem(database, state["challenge_project"], sequence)
        source = capture.previous
        checks = case.verify(source, spec)
        scores = [c["actual"] for c in checks if c["id"].startswith("collision-")]
        brief = (f"同一局依次碰到 {' → '.join(sequence)}。逐步实测 {scores}，按规则预期 {spec['expected']}。"
                 "请解释计分差异并修复，保留挡板移动和重新开局行为。")
        bus.log("challenge.selected", problem=spec, task=brief)
        bus.log("verification.finished", version=fingerprint(source), suite="breakout-v1", checks=checks)
        return {"problem": spec, "brief": brief}

    def approve(state):
        reason = "允许修复 worker 修改本次副本中的 game.js"
        scope = {**SCOPE, "task": state.get("brief", case.TASK)}
        decision = interrupt({
            "kind": "approval", "reason": reason, "dispatch": scope,
            "calls": [{"call_id": CALL_ID, "name": "dispatch_worker", "args": scope}],
        })
        status = decision_status(decision)
        record = {"kind": "approval", "reason": reason, "call_ids": [CALL_ID], "status": status}
        bus.log("approval.resolved", decision=decision, **record)
        update = {"approvals": [record]}
        if status == "denied":
            update["messages"] = [AIMessage("已拒绝派单，修复 worker 未启动。")]
            return Command(update=update, goto=END)
        return Command(update=update, goto="worker")

    async def worker(state):
        start = perf_counter()
        brief = state.get("brief", case.TASK)
        bus.log("team.planned", round=1, assignments=[{"role": ROLE, "brief": brief}])
        problem = state.get("problem")

        async def observe(child_state):
            await capture({**child_state, "problem": problem})

        graph = build_agent(
            model=model or model_factory(), tools=case.case_tools(workspace, dispatch=True, problem=problem),
            system_prompt=case.PROMPT + "\n你是本次获批的修复 worker，只能编辑 game.js。",
            checkpointer=False, logger=bus, before_model=observe,
        )
        inputs = {**state}
        if problem:
            inputs["messages"] = [*state["messages"], HumanMessage(brief)]
        result = await run_worker(graph, inputs, bus, 0, round_no=1)
        messages = result["messages"]
        final = messages[-1]
        bus.log("team.worker", index=0, role=ROLE, brief=brief, text=final.content,
                steps=result["budget"]["steps_used"], round=1,
                tools=sum(m.type == "tool" for m in messages),
                duration_ms=round((perf_counter() - start) * 1000))
        # 父图只收到 worker 的最终消息，运行回执需要包含此前工具轮次的用量。
        usage = [m.usage_metadata for m in messages if isinstance(m, AIMessage) and m.usage_metadata]
        if usage:
            totals = {key: sum(u[key] for u in usage) for key in ("input_tokens", "output_tokens", "total_tokens")}
            final = final.model_copy(update={"usage_metadata": totals})
        return {"budget": result["budget"], "messages": [final]}

    builder = StateGraph(DispatchState)
    builder.add_node("baseline", baseline)
    builder.add_node("choose_problem", choose_problem)
    builder.add_node("approve", approve)
    builder.add_node("worker", worker)
    builder.add_edge(START, "baseline")
    builder.add_conditional_edges("baseline", lambda state: "choose_problem" if state.get("challenge_project") else "approve")
    builder.add_edge("choose_problem", "approve")
    builder.add_edge("worker", END)
    return builder.compile(checkpointer=saver)
