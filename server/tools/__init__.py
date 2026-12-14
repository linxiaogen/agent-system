"""工具注册：M0 是文件 + shell 两族，M2 加了反问。"""

from __future__ import annotations

from pathlib import Path

from langchain_core.tools import BaseTool

from server.tools.ask import build_ask_tools
from server.tools.conversation import read_history, search_history
from server.tools.fs import build_fs_tools
from server.tools.history import recall_tool_result
from server.tools.shell import build_shell_tools
from server.tools.test_run import build_test_tool

__all__ = ["build_default_tools", "build_fs_tools", "build_shell_tools", "build_ask_tools"]


def build_default_tools(workspace: str, shell_timeout: int = 120, *, selected_files: tuple[str, ...] = ()) -> list[BaseTool]:
    """一个 run 能用的全部工具。"""
    return [
        *build_fs_tools(workspace, selected_files=selected_files),
        *([build_test_tool(Path(workspace), selected_files)] if selected_files else []),
        *build_shell_tools(workspace, default_timeout=shell_timeout),
        *build_ask_tools(),
        recall_tool_result,
        search_history,
        read_history,
    ]
