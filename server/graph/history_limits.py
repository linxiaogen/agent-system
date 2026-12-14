"""在同一用户回合内给历史查询分配预算，包括一次回复里的并行请求。"""
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from server.graph.nodes import model_input
from server.graph.state import AgentState
from server.tools.conversation import HISTORY_NAMES, current_turn, shorten

MAX_CALLS = 4
MAX_CHARS = 6000


def exhausted(messages, *, last_step: bool):
    prior = [m for m in messages[current_turn(messages):] if isinstance(m, ToolMessage)
             and m.name in HISTORY_NAMES]
    if last_step and prior:
        # 已查过历史时，把最后一次模型请求留给结论。
        return True
    return len(prior) >= MAX_CALLS or sum(len(m.content) for m in prior if m.status != "error") >= MAX_CHARS


def _error(call, text):
    return ToolMessage("ERROR: " + text, name=call["name"], tool_call_id=call["id"], status="error")


def limit_history(node, prompt, schema_tokens):
    async def invoke(state: AgentState, config: RunnableConfig):
        messages = state["messages"]
        last = messages[-1]
        if not any(c["name"] in HISTORY_NAMES for c in last.tool_calls):
            return await node.ainvoke(state, config)

        prior = messages[current_turn(messages):-1]
        seen = [(c["name"], c["args"]) for m in prior if isinstance(m, AIMessage)
                for c in m.tool_calls if c["name"] in HISTORY_NAMES]
        remaining = MAX_CHARS - sum(len(m.content) for m in prior if isinstance(m, ToolMessage)
                                    and m.name in HISTORY_NAMES and m.status != "error")
        allowed, denied = [], {}
        for index, call in enumerate(last.tool_calls):
            if call["name"] in HISTORY_NAMES:
                key = call["name"], call["args"]
                if len(seen) >= MAX_CALLS or remaining <= 0:
                    denied[index] = _error(call, "本轮历史恢复已达上限，请按现有证据回答")
                elif key in seen:
                    denied[index] = _error(call, "重复查询，请使用已有结果")
                seen.append(key)
            if index not in denied:
                allowed.append(call)

        # 仅向执行器传入获准的调用。保留原请求和每个 call_id 的对应回执。
        results = []
        if allowed:
            request = last.model_copy(update={"tool_calls": allowed})
            output = await node.ainvoke({**state, "messages": [*messages[:-1], request]}, config)
            results = output["messages"]
        it = iter(results)
        batch = [denied[i] if i in denied else next(it) for i in range(len(last.tool_calls))]
        pending = {}
        for i, m in enumerate(batch):
            if m.name in HISTORY_NAMES and m.status != "error":
                pending[i] = m
                batch[i] = _error(last.tool_calls[i], "剩余空间不足，请缩小范围或按现有证据回答")

        # 为同批的其他结果预留位置。只把下一次请求确实放得下的片段存进会话。
        for i, m in pending.items():
            fallback = batch[i]
            content = m.content
            while content:
                if len(content) <= remaining:
                    batch[i] = m.model_copy(update={"content": content})
                    _, report = model_input({**state, "messages": [*messages, *batch]}, prompt, schema_tokens)
                    if report["fits"]:
                        remaining -= len(content)
                        break
                    batch[i] = fallback
                content = shorten(content, m.name)
        return {"messages": batch}

    return invoke
