"""文件系统工具。

每个工具都是「工厂 + 闭包」：workspace 在构建时注入，模型看不到也改不了。
返回值是 ``(content, artifact)``：

- ``content``：给模型看的字符串，出错也返回字符串（``ERROR: ...``），
  让模型有机会自己纠正，而不是把异常抛进图里；
- ``artifact``：给 UI 看的结构化数据，写/改文件时带 **unified diff**，
  这样 ``DiffView`` 有东西可渲染（见 DESIGN.md §8）。
"""

from __future__ import annotations

import os
import hashlib
import re
from uuid import uuid4
import time
from pathlib import Path

from langchain_core.tools import BaseTool, tool
from server.privacy import sensitive
from server.tools.materials import is_test

from server.tools.base import (
    WorkspaceError,
    DEFAULT_MAX_CHARS,
    fail,
    ok,
    rel,
    resolve_inside,
    truncate,
    unified_diff,
)

_IGNORED_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "node_modules",
    ".pytest_cache", ".mypy_cache", "dist", "build", ".idea", ".vscode",
    # 本项目的脚手架：临时区与运行产物。列目录时混进来会把「这个项目有多少文件」
    # 回答成 200+（真机踩过）。用 AGENT_IGNORE_DIRS=a,b 可以按项目追加。
    ".tmp", "data", ".studio-work",
}

#: 额外忽略的目录，逗号分隔。适合各项目自己补（比如 "cache,out"）
_EXTRA_IGNORED = {
    name.strip()
    for name in os.getenv("AGENT_IGNORE_DIRS", "").split(",")
    if name.strip()
}
_IGNORED_DIRS |= _EXTRA_IGNORED


def _walk_files(base: Path):
    """遍历目录下的文件，跳过忽略目录和符号链接，并设一个上界防止在巨树里跑飞。"""
    seen = 0
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS and not sensitive(Path(d))
                             and (Path(dirpath) / d).resolve() == Path(dirpath) / d)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.is_symlink() or sensitive(Path(name)):
                continue
            seen += 1
            if seen > 2000:
                return
            yield path


def _empty_dir_message(path: str) -> str:
    """空目录的措辞：单独一个 ``.`` 读起来像标点（"· 是空目录"），换成人话。"""
    if path.strip() in {"", ".", "./"}:
        return "工作区根目录是空的"
    return f"{path} 是空目录"


def _empty_tree_message(path: str) -> str:
    if path.strip() in {"", ".", "./"}:
        return "工作区根目录下没有文件"
    return f"{path} 下没有文件"


def build_fs_tools(workspace: str, *, readonly: bool = False, editable_file: str | None = None,
                   selected_files: tuple[str, ...] = ()) -> list[BaseTool]:
    """为一棵工作目录构建文件工具。

    ``readonly=True`` 时只返回列目录、读取和搜索工具：team 模式的 worker
    是**调研员**，只该看、不该改（子图里没有任何审批闸门，给了写能力就等于给了
    一张不受监督的写权限）。
    """
    root = Path(workspace).resolve()

    def file_path(path: str) -> Path:
        target = resolve_inside(root, path)
        if sensitive(target.relative_to(root)):
            raise WorkspaceError("敏感路径不可访问")
        return target

    @tool(response_format="content_and_artifact")
    def list_files(path: str = ".", recursive: bool = False):
        """列出目录内容。

        Args:
            path: 相对工作区的目录路径，默认当前目录。
            recursive: 是否递归列出（会自动跳过 .git / __pycache__ 等目录）。
        """
        start = time.perf_counter()
        try:
            target = file_path(path)
        except WorkspaceError as exc:
            return fail(f"ERROR: {exc}", start, path=path)
        if not target.exists():
            return fail(f"ERROR: 路径不存在：{path}", start, path=path)
        if not target.is_dir():
            return fail(f"ERROR: 不是目录：{path}", start, path=path)

        lines: list[str] = []
        if recursive:
            for full in _walk_files(target):
                if len(lines) >= 400:
                    lines.append("...[超过 400 个文件，已截断]")
                    break
                lines.append(f"{rel(root, full)}\t{full.stat().st_size}B")
            if not lines:
                return ok(_empty_tree_message(path), start, path=path, count=0)
            return ok("\n".join(lines), start, path=path, count=len(lines))

        entries = sorted(target.iterdir(), key=lambda p: (p.is_file(), p.name))
        for entry in entries:
            if entry.name in _IGNORED_DIRS or sensitive(Path(entry.name)) or entry.is_symlink():
                continue
            suffix = "/" if entry.is_dir() else f"\t{entry.stat().st_size}B"
            lines.append(f"{entry.name}{suffix}")
        if not lines:
            return ok(_empty_dir_message(path), start, path=path, count=0)
        return ok("\n".join(lines), start, path=path, count=len(lines))

    @tool(response_format="content_and_artifact")
    def read_file(path: str, start_line: int = 1, end_line: int | None = None):
        """读取一个文本文件。内容过长会截断，需要更多内容就分段读。

        Args:
            path: 相对工作区的文件路径。
            start_line: 起始行号，从 1 开始。
            end_line: 含末行的行号，省略时读到结尾。
        """
        start = time.perf_counter()
        try:
            target = file_path(path)
        except WorkspaceError as exc:
            return fail(f"ERROR: {exc}", start, path=path)
        if not target.exists():
            return fail(f"ERROR: 文件不存在：{path}", start, path=path)
        if not target.is_file():
            return fail(f"ERROR: 不是文件：{path}", start, path=path)
        name = rel(root, target)
        try:
            if name in selected_files:
                raw = target.read_bytes()
                text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
            else:
                text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return fail(f"ERROR: 读取失败：{exc}", start, path=path)
        if start_line < 1 or (end_line is not None and end_line < start_line):
            return fail("ERROR: 行号范围无效", start, path=path)
        selected = text if start_line == 1 and end_line is None else "".join(
            text.splitlines(keepends=True)[start_line - 1:end_line]
        )
        if name in selected_files and selected:
            excerpt = selected[:DEFAULT_MAX_CHARS]
            lines = excerpt.splitlines()
            read_id = uuid4().hex[:12]
            evidence = {
                "kind": "test_file" if is_test(Path(name)) else "source", "id": read_id,
                "path": name, "start": start_line, "end": start_line + len(lines) - 1,
                "version": hashlib.sha256(raw).hexdigest(), "excerpt": "\n".join(lines),
                "truncated": len(excerpt) < len(selected),
            }
            numbered = "\n".join(f"{n} | {line}" for n,line in enumerate(lines, start_line))
            clipped = "\n[已截断，请分段读取]" if len(excerpt) < len(selected) else ""
            return ok(f"读取凭据 {read_id} · {name}\n{numbered}{clipped}", start, path=name, evidence=evidence)
        return ok(
            truncate(selected),
            start,
            path=rel(root, target),
            bytes=len(text.encode("utf-8")),
            lines=text.count("\n") + (1 if text and not text.endswith("\n") else 0),
        )

    @tool(response_format="content_and_artifact")
    def write_file(path: str, content: str):
        """写入（覆盖）一个文件。父目录会自动创建。新建文件优先用它。

        Args:
            path: 相对工作区的文件路径。
            content: 完整文件内容。
        """
        start = time.perf_counter()
        try:
            target = file_path(path)
        except WorkspaceError as exc:
            return fail(f"ERROR: {exc}", start, path=path)

        existed = target.exists()
        before = ""
        if existed:
            try:
                before = target.read_text(encoding="utf-8", errors="replace")
            except OSError:
                before = ""
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            return fail(f"ERROR: 写入失败：{exc}", start, path=path)

        name = rel(root, target)
        return ok(
            f"已写入 {name}（{len(content)} 字符）",
            start,
            path=name,
            chars=len(content),
            created=not existed,
            kind="created" if not existed else "modified",
            diff=unified_diff(name, before, content),
        )

    @tool(response_format="content_and_artifact")
    def edit_file(path: str, old_string: str, new_string: str):
        """对已有文件做精确替换。old_string 必须在文件中**唯一**出现。

        比 write_file 安全：只改一处，其余内容原样保留。

        Args:
            path: 相对工作区的文件路径。
            old_string: 要被替换掉的原文（含足够的上下文以保证唯一）。
            new_string: 替换后的内容。
        """
        start = time.perf_counter()
        try:
            target = file_path(path)
        except WorkspaceError as exc:
            return fail(f"ERROR: {exc}", start, path=path)
        if not target.exists():
            return fail(f"ERROR: 文件不存在：{path}", start, path=path)
        try:
            if editable_file is not None and (
                path != editable_file or target != root / editable_file or target.stat().st_nlink != 1
            ):
                return fail(f"ERROR: 本次派单只允许修改副本中的 {editable_file}", start, path=path)
            text = target.read_text(encoding="utf-8")
        except OSError as exc:
            return fail(f"ERROR: 读取失败：{exc}", start, path=path)

        hits = text.count(old_string)
        if hits == 0:
            return fail(
                f"ERROR: 在 {path} 中找不到 old_string。请先 read_file 确认原文。",
                start,
                path=path,
            )
        if hits > 1:
            return fail(
                f"ERROR: old_string 在 {path} 中出现 {hits} 次，不唯一。"
                "请带上更多上下文重新指定。",
                start,
                path=path,
                matches=hits,
            )
        updated = text.replace(old_string, new_string, 1)
        try:
            target.write_text(updated, encoding="utf-8")
        except OSError as exc:
            return fail(f"ERROR: 写入失败：{exc}", start, path=path)

        name = rel(root, target)
        return ok(
            f"已修改 {name}",
            start,
            path=name,
            kind="modified",
            diff=unified_diff(name, text, updated),
        )

    @tool(response_format="content_and_artifact")
    def search_text(pattern: str, path: str = ".", max_results: int = 40):
        """在工作区的文本文件里搜索，返回「文件:行号: 内容」。

        定位代码用它，不要一上来就整文件 read_file：先搜到几处，再只读那几处，
        省下的上下文是数量级的。

        pattern 按正则匹配（普通文字也可以；正则写错会自动退回按字面量搜）。
        path 可以是目录，也可以是单个文件。

        Args:
            pattern: 要搜索的内容，正则或普通文本。
            path: 搜索起点，相对工作区；默认整个工作区。
            max_results: 最多返回多少条命中，默认 40。
        """
        start_time = time.perf_counter()
        try:
            base = file_path(path)
        except WorkspaceError as exc:
            return fail(f"ERROR: {exc}", start_time)
        if not base.exists():
            return fail(f"ERROR: 路径不存在：{path}", start_time)

        note = ""
        try:
            matcher = re.compile(pattern)
        except re.error as exc:
            if not pattern:
                return fail("ERROR: pattern 不能为空", start_time)
            matcher = re.compile(re.escape(pattern))
            note = f"（正则无效：{exc}，已按字面量搜索）"

        limit = max(1, min(int(max_results or 40), 200))
        files = [base] if base.is_file() else _walk_files(base)
        hits: list[str] = []
        scanned = 0
        for candidate in files:
            if len(hits) >= limit or time.perf_counter() - start_time > 8:
                break
            try:
                if candidate.stat().st_size > 2_000_000:  # 超大文件不扫，免得一次搜索把内存吃掉
                    continue
                raw = candidate.read_bytes()
            except OSError:
                continue
            if b"\0" in raw[:8192]:  # 二进制，跳过
                continue
            scanned += 1
            text = raw.decode("utf-8", errors="replace")
            name = rel(root, candidate)
            for number, line in enumerate(text.splitlines(), 1):
                if matcher.search(line):
                    hits.append(f"{name}:{number}: {line.strip()[:200]}")
                    if len(hits) >= limit:
                        break

        if not hits:
            return ok(f"没有匹配 {pattern!r}（扫了 {scanned} 个文件）{note}", start_time, count=0)

        head = f"{len(hits)} 处匹配（扫了 {scanned} 个文件）{note}"
        tail = "\n…（已到上限，用 path 或更精确的 pattern 缩小范围）" if len(hits) >= limit else ""
        return ok(f"{head}\n" + "\n".join(hits) + tail, start_time, count=len(hits))

    if readonly:
        return [list_files, read_file, search_text]
    if editable_file is not None:
        return [read_file, edit_file]

    return [list_files, read_file, write_file, edit_file, search_text]
