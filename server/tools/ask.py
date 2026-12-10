"""反问工具：让 agent 真的停下来等人回答（DESIGN.md §11 的 M2 产出）。

实现要点：``interrupt()`` 在**工具里**被调用也是合法的——ToolNode 是一个节点，
暂停后状态落 checkpoint；用户回答后，LangGraph 会**重新执行这个工具**，
``interrupt()`` 这次直接返回答案。所以工具里 ``interrupt()`` 之前不能有副作用，
这里的实现只有一次提问，重跑无代价。
"""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt


def build_ask_tools() -> list[BaseTool]:
    """构建反问工具。"""

    @tool
    def ask_user(question: str) -> str:
        """向用户提一个必须由人回答的问题，然后等回答。

        只在你**真的无法从代码或环境里推断**时用：需求含糊、要在两种方案里选、
        需要用户提供凭据或业务信息。能自己查证的事不要问。

        Args:
            question: 要问的问题，尽量具体，可以带上可选项。
        """
        answer = interrupt({"kind": "question", "question": question})
        if answer is None:
            return "用户没有回答（已跳过）。请自行做出合理假设并说明。"
        return f"用户回答：{answer}"

    return [ask_user]
