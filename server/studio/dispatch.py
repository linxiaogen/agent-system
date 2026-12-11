"""一次审批只派出一个打砖块修复 worker。"""
from __future__ import annotations

from time import perf_counter

from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from server.graph.build import build_agent
from server.graph.policy import decision_status
from server.graph.state import AgentState
from server.graph.team import run_worker
from server.studio import case


class DispatchState(AgentState):
    breakout_dispatch: bool


ROLE = "打砖块修复 worker"
SCOPE = {"worker": ROLE, "task": case.TASK, "file": "game.js"}
CALL_ID = "breakout-repair"


def build_dispatch(model, workspace, saver, bus, capture):
    async def baseline(state):
        await capture(state)
        return {}

    def approve(state):
        reason = "允许修复 worker 修改本次副本中的 game.js"
        decision = interrupt({
            "kind": "approval", "reason": reason, "dispatch": SCOPE,
            "calls": [{"call_id": CALL_ID, "name": "dispatch_worker", "args": SCOPE}],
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
        bus.log("team.planned", round=1, assignments=[{"role": ROLE, "brief": case.TASK}])
        graph = build_agent(model=model, tools=case.case_tools(workspace, dispatch=True),
                            system_prompt=case.PROMPT + "\n你是本次获批的修复 worker，只能编辑 game.js。",
                            checkpointer=False, logger=bus, before_model=capture)
        result = await run_worker(graph, state, bus, 0)
        messages = result["messages"]
        final = messages[-1]
        bus.log("team.worker", index=0, role=ROLE, brief=case.TASK, text=final.content,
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
    builder.add_node("approve", approve)
    builder.add_node("worker", worker)
    builder.add_edge(START, "baseline")
    builder.add_edge("baseline", "approve")
    builder.add_edge("worker", END)
    return builder.compile(checkpointer=saver)
