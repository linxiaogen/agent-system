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

from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from server.graph.state import AgentState
from server.obs import dump_message, dump_messages

SYSTEM_PROMPT = """你是一个在本地工作区里干活的工程 agent。

工作区：__WORKSPACE__

工作方式：
1. 先 list_files / read_file 看清现状，不要假设文件内容。
2. 改动优先用 edit_file（精确替换），新建文件用 write_file。
3. 每次改动后必须用 run_command 验证（例如 `python -m pytest -q`）。
4. 测试通过就停下来，用一两句话总结改了什么、验证结果是什么。
5. 路径一律用相对工作区的路径。不要访问工作区外的任何东西。

失败是正常的：看 exit_code 和 stderr，修，再跑。不要假装成功。"""

_STOP_MESSAGE = "已达到步数上限，停止执行。以下是当前进度，未完成的请继续下一轮。"


def make_call_model(
    *,
    model: Any,
    logger: Any,
    system_prompt: str = SYSTEM_PROMPT,
) -> Callable[..., Any]:
    """返回一个 LangGraph 节点函数（异步）。

    ``logger`` 只依赖 ``.log(event, **data)``，所以测试时可以传 NullLogger。
    """

    async def call_model(state: AgentState, config: RunnableConfig | None = None) -> dict:
        budget = dict(state["budget"])  # 没有 reducer，必须整份返回
        if budget["steps_used"] >= budget["max_steps"]:
            return {"messages": [AIMessage(content=_STOP_MESSAGE)], "budget": budget}
        budget["steps_used"] += 1

        prompt = system_prompt.replace("__WORKSPACE__", state["workspace"])
        messages = [SystemMessage(content=prompt), *state["messages"]]

        logger.log(
            "llm.request",
            step=budget["steps_used"],
            messages=dump_messages(messages),
        )
        reply = await model.ainvoke(messages)
        logger.log(
            "llm.response",
            step=budget["steps_used"],
            message=dump_message(reply),
            usage=getattr(reply, "usage_metadata", None),
        )
        return {"messages": [reply], "budget": budget}

    return call_model
