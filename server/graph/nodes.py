"""图的节点。

M0 只有两个节点：
- ``agent``：调模型，并记录预算与日志
- ``tools``：ToolNode，LangGraph 预置的批量工具执行器

刻意**不用** ``create_agent`` / ``create_react_agent``：那些是高层封装，
会把「循环长什么样」藏起来。手写一遍才知道 interrupt / checkpoint 发生在哪一层。
"""

# 这里刻意不用 ``from __future__ import annotations``：
# LangGraph 会用真实的注解对象去匹配 ``RunnableConfig``，
# 字符串化的注解会让它误报类型警告。
from typing import Any, Callable

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.messages.ai import add_usage
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.types import interrupt

from server.graph.policy import approval_reason, decision_status, pending_tool_calls
from server.graph.context import select_context
from server.graph.model_input import compact_target, input_limit, invoke_recorded
from server.graph.state import AgentState
from server.guard import strip_simulated_calls
from server.obs import dump_message
from server.tools.conversation import clean_history_refs

SYSTEM_PROMPT = """你是一个在本地工作区里干活的工程 agent。

工作区：__WORKSPACE__

工作方式：
1. 找东西先 search_text 定位，再 read_file 只读命中附近；不要一上来就整文件读。
2. 改动优先用 edit_file（精确替换），新建文件用 write_file。
3. 每次改动后必须用 run_command 验证（例如 `python -m pytest -q`）。
4. 测试通过就停下来，用一两句话总结改了什么、验证结果是什么。
5. 路径一律用相对工作区的路径。不要访问工作区外的任何东西。

失败是正常的：看 exit_code 和 stderr，修，再跑。不要假装成功。"""

_STOP_STEPS = "已达到步数上限，停止执行。以下是当前进度，未完成的请继续下一轮。"
_STOP_TOKENS = "已达到 token 预算上限，停止执行。以下是当前进度，未完成的请继续下一轮。"


class ContextOverflow(RuntimeError):
    """压缩之后仍然装不下预算。

    刻意抛出而不是往对话里塞一句提示：那句提示会被 checkpoint 收下，
    每失败一次历史就多两条消息，越过不去越死。
    """


def _stop_reason(budget: dict) -> str | None:
    """到预算了就返回停止语；否则 None。

    两类预算分开判：步数防死循环，token 防一次跑出天价账单（DESIGN.md §9）。
    """
    if budget["steps_used"] >= budget["max_steps"]:
        return _STOP_STEPS
    if budget["max_tokens"] and budget["tokens_used"] >= budget["max_tokens"]:
        return _STOP_TOKENS
    return None


def model_input(state: AgentState, system_prompt: str, schema_tokens: int):
    prompt = system_prompt.replace("__WORKSPACE__", state["workspace"])
    return select_context(
        [SystemMessage(content=prompt), *state["messages"]], schema_tokens, input_limit(),
        target=compact_target(), digest=state.get("digest") or {},
    )


def require_fit(context: dict) -> None:
    if not context["fits"]:
        raise ContextOverflow(
            f"必要上下文 {context['estimate_after']} tokens 超过预算 {context['limit']}，"
            "压缩后仍然装不下。请缩小任务范围，或调大 AGENT_CONTEXT_BUDGET。"
        )


def make_call_model(
    *,
    model: Any,
    answer_model: Any,
    logger: Any,
    system_prompt: str = SYSTEM_PROMPT,
    before_model: Callable | None = None,
    schema_tokens: int = 0,
    image_loader: Callable | None = None,
    select_model: Callable | None = None,
) -> Callable[..., Any]:
    """返回一个 LangGraph 节点函数（异步）。

    ``logger`` 只依赖 ``.log(event, **data)``，所以测试时可以传 NullLogger，
    生产时传 ``server.events.EventBus``。
    """

    async def invoke(active, messages, context, budget, config):
        budget["steps_used"] += 1
        selection = logger.log("context.selected", step=budget["steps_used"], **context)
        require_fit(context)

        # Link the private snapshot to this selection even when workers share a step.
        metadata = (config or {}).get("metadata", {})
        attribution = {k: metadata[k] for k in ("worker", "round") if type(metadata.get(k)) is int}
        reply = await invoke_recorded(active, logger, messages, image_loader=image_loader,
                                      context_seq=getattr(selection, "seq", None), step=budget["steps_used"],
                                      **attribution)
        usage = getattr(reply, "usage_metadata", None) or {}
        budget["tokens_used"] += int(usage.get("total_tokens", 0) or 0)
        # M5：进度事件走 LangGraph 原生的 custom 流，翻译层负责变成领域事件。
        # 没开 custom 流时 get_stream_writer() 是空写，不影响普通 ainvoke。
        get_stream_writer()(
            {
                "type": "budget.updated",
                "step": budget["steps_used"],
                "max_steps": budget["max_steps"],
                "tokens_used": budget["tokens_used"],
                "max_tokens": budget["max_tokens"],
                # 这一轮实际发出去多少、预算多少：让"离失控还有多远"看得见
                "context_tokens": context["estimate_after"],
                "context_limit": context["limit"],
            }
        )
        logger.log(
            "llm.response",
            step=budget["steps_used"],
            message=dump_message(reply),
            usage=dict(usage) if usage else None,
        )
        return reply

    async def call_model(state: AgentState, config: RunnableConfig | None = None) -> dict:
        if before_model is not None:
            await before_model(state)
        budget = dict(state["budget"])
        budget.setdefault("max_tokens", 0)
        budget.setdefault("tokens_used", 0)
        reason = _stop_reason(budget)
        if reason:
            get_stream_writer()({"type": "budget.exhausted", "reason": reason})
            return {"messages": [AIMessage(content=reason)], "budget": budget}

        active, prompt, schema = model, system_prompt, schema_tokens
        if select_model:
            active, prompt, schema = select_model(
                state["messages"], last_step=budget["steps_used"] + 1 == budget["max_steps"],
            )
        messages, context = model_input(state, prompt, schema)
        reply = await invoke(active, messages, context, budget, config)
        combined = reply.usage_metadata
        for attempt in range(2):
            if not isinstance(reply.content, str):
                break
            body, simulated = strip_simulated_calls(reply.content)
            body, invalid = clean_history_refs(body, messages, state["messages"])
            if not (invalid or simulated):
                break
            logger.log("answer.checked", step=budget["steps_used"], invalid_refs=invalid,
                       simulated_calls=simulated)
            if reply.tool_calls or body.strip():
                reply = reply.model_copy(update={"content": body})
                break
            # 回答只剩协议或假标记时，最多给一次不绑定工具的作答机会。原答只留在模型日志。
            if not attempt and not _stop_reason(budget):
                instruction = prompt + "\n请用自然语言直接回答，不要生成工具调用。只可复制本轮命中原文的 ref，没有依据就说明无法确认。"
                retry_messages, retry_context = model_input(state, instruction, 0)
                if retry_context["fits"]:
                    messages, context = retry_messages, retry_context
                    reply = await invoke(answer_model, messages, context, budget, config)
                    if reply.usage_metadata:
                        combined = add_usage(combined, reply.usage_metadata)
                    if not reply.tool_calls and reply.content:
                        continue
            reply = AIMessage("模型未返回有效回答，无法确认。")
            break
        if combined is not reply.usage_metadata:
            reply = reply.model_copy(update={"usage_metadata": combined})
        return {"messages": [reply], "budget": budget, "digest": context["digest"]}

    return call_model


_REJECT_TEMPLATE = (
    "ERROR: 用户拒绝了这次调用（{reason}）。不要重试同一条命令，"
    "换一种不涉及危险操作的做法，或者先用 ask_user 问清需求。"
)


def make_human_gate(*, logger: Any) -> Callable[..., Any]:
    """M2 的审批节点：``interrupt()`` 在这里把图挂起（DESIGN.md §5）。

    挂起后状态落 checkpoint，进程可以退出；用户 ``agent resume --approve`` 时
    LangGraph **重新执行这个节点**，``interrupt()`` 这次直接返回用户的决定。

    批准：什么都不写，让条件边放行到 ``tools``。
    拒绝：给每个调用补一条 ``ToolMessage``，让模型看到「被拒了」而不是在等结果。
    """

    async def human_gate(state: AgentState, config: RunnableConfig | None = None) -> dict:
        calls = pending_tool_calls(state)
        reasons = [reason for reason in (approval_reason(c) for c in calls) if reason]
        reason = reasons[0] if reasons else "需要人工确认"

        payload = {"kind": "approval", "reason": reason, "calls": calls}
        decision = interrupt(payload)

        status = decision_status(decision)
        record = {
            "kind": "approval",
            "status": status,
            "reason": reason,
            "call_ids": [call["call_id"] for call in calls],
        }
        logger.log("approval.resolved", decision=decision, **record)
        approvals = [*(state.get("approvals") or []), record]

        if status == "approved":
            return {"approvals": approvals}

        return {
            "approvals": approvals,
            "messages": [
                ToolMessage(
                    content=_REJECT_TEMPLATE.format(reason=reason),
                    tool_call_id=call["call_id"],
                    name=call["name"],
                )
                for call in calls
            ],
        }

    return human_gate
