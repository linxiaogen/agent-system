"""文件系统工具。

每个工具都是「工厂 + 闭包」：workspace 在构建时注入，模型看不到也改不了。
返回值一律是**给模型看的字符串**，出错也返回字符串（``ERROR: ...``），
让模型有机会自己纠正，而不是把异常抛进图里。
"""

from __future__ import annotations

import os
from pathlib import Path

from langchain_core.tools import BaseTool, tool

from server.tools.base import WorkspaceError, rel, resolve_inside, truncate

_IGNORED_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "node_modules",
    ".pytest_cache", ".mypy_cache", "dist", "build", ".idea", ".vscode",
}


def build_fs_tools(workspace: str) -> list[BaseTool]:
    """为一棵工作目录构建文件工具。"""
    root = Path(workspace).resolve()

    @tool
    def list_files(path: str = ".", recursive: bool = False) -> str:
        """列出目录内容。

        Args:
            path: 相对工作区的目录路径，默认当前目录。
            recursive: 是否递归列出（会自动跳过 .git / __pycache__ 等目录）。
        """
        try:
            target = resolve_inside(root, path)
        except WorkspaceError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: 路径不存在：{path}"
        if not target.is_dir():
            return f"ERROR: 不是目录：{path}"

        lines: list[str] = []
        if recursive:
            for dirpath, dirnames, filenames in os.walk(target):
                dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
                for name in sorted(filenames):
                    full = Path(dirpath) / name
                    lines.append(f"{rel(root, full)}\t{full.stat().st_size}B")
                if len(lines) > 400:
                    lines.append("...[超过 400 个文件，已截断]")
                    break
            if not lines:
                return f"{path} 下没有文件"
            return "\n".join(lines)

        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name))
        for entry in entries:
            if entry.name in _IGNORED_DIRS:
                continue
            suffix = "/" if entry.is_dir() else f"\t{entry.stat().st_size}B"
            lines.append(f"{entry.name}{suffix}")
        return "\n".join(lines) if lines else f"{path} 是空目录"

    @tool
    def read_file(path: str) -> str:
        """读取一个文本文件。内容过长会截断，需要更多内容就分段读。

        Args:
            path: 相对工作区的文件路径。
        """
        try:
            target = resolve_inside(root, path)
        except WorkspaceError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: 文件不存在：{path}"
        if not target.is_file():
            return f"ERROR: 不是文件：{path}"
        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"ERROR: 读取失败：{exc}"
        return truncate(text)

    @tool
    def write_file(path: str, content: str) -> str:
        """写入（覆盖）一个文件。父目录会自动创建。新建文件优先用它。

        Args:
            path: 相对工作区的文件路径。
            content: 完整文件内容。
        """
        try:
            target = resolve_inside(root, path)
        except WorkspaceError as exc:
            return f"ERROR: {exc}"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            return f"ERROR: 写入失败：{exc}"
        return f"已写入 {rel(root, target)}（{len(content)} 字符）"

    @tool
    def edit_file(path: str, old_string: str, new_string: str) -> str:
        """对已有文件做精确替换。old_string 必须在文件中**唯一**出现。

        比 write_file 安全：只改一处，其余内容原样保留。

        Args:
            path: 相对工作区的文件路径。
            old_string: 要被替换掉的原文（含足够的上下文以保证唯一）。
            new_string: 替换后的内容。
        """
        try:
            target = resolve_inside(root, path)
        except WorkspaceError as exc:
            return f"ERROR: {exc}"
        if not target.exists():
            return f"ERROR: 文件不存在：{path}"
        try:
            text = target.read_text(encoding="utf-8")
        except OSError as exc:
            return f"ERROR: 读取失败：{exc}"

        hits = text.count(old_string)
        if hits == 0:
            return f"ERROR: 在 {path} 中找不到 old_string。请先 read_file 确认原文。"
        if hits > 1:
            return (
                f"ERROR: old_string 在 {path} 中出现 {hits} 次，不唯一。"
                "请带上更多上下文重新指定。"
            )
        updated = text.replace(old_string, new_string, 1)
        try:
            target.write_text(updated, encoding="utf-8")
        except OSError as exc:
            return f"ERROR: 写入失败：{exc}"
        return f"已修改 {rel(root, target)}"

    return [list_files, read_file, write_file, edit_file]
