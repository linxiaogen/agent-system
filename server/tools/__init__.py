"""工具注册：M0 是文件 + shell 两族，M2 加了反问。"""

from __future__ import annotations

from langchain_core.tools import BaseTool

from server.tools.ask import build_ask_tools
from server.tools.fs import build_fs_tools
from server.tools.history import recall_tool_result
from server.tools.shell import build_shell_tools

__all__ = ["build_default_tools", "build_fs_tools", "build_shell_tools", "build_ask_tools"]


def build_default_tools(workspace: str, shell_timeout: int = 120) -> list[BaseTool]:
    """一个 run 能用的全部工具。"""
    return [
        *build_fs_tools(workspace),
        *build_shell_tools(workspace, default_timeout=shell_timeout),
        *build_ask_tools(),
        recall_tool_result,
    ]
