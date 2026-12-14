"""Retrieve a bounded excerpt of an original tool result from this thread."""
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from server.events import redact_text


@tool
def recall_tool_result(call_id: str, messages: Annotated[list, InjectedState("messages")],
                       offset: int = 0) -> str:
    """按调用 ID 回读本会话原始工具结果，从字符 offset 起最多返回 4000 个字符。"""
    if offset < 0:
        return "ERROR: offset 必须为非负整数"
    for message in reversed(messages):
        if isinstance(message, ToolMessage) and message.tool_call_id == call_id:
            content = redact_text(str(message.content))
            end = min(len(content), offset + 4000)
            return f"字符 {offset}..{end} / {len(content)}\n" + content[offset:end]
    return "ERROR: 当前会话没有这条工具结果"
