"""工具注册：M0 就是文件 + shell 两族。后面加 http / 检索，只改这里。"""

from __future__ import annotations

from langchain_core.tools import BaseTool

from server.tools.fs import build_fs_tools
from server.tools.shell import build_shell_tools

__all__ = ["build_default_tools", "build_fs_tools", "build_shell_tools"]


def build_default_tools(workspace: str, shell_timeout: int = 120) -> list[BaseTool]:
    """一个 run 能用的全部工具。"""
    return [
        *build_fs_tools(workspace),
        *build_shell_tools(workspace, default_timeout=shell_timeout),
    ]
