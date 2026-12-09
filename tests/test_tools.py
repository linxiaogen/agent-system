"""工具层的单元测试：路径沙箱和输出裁剪是安全边界，必须单独验证。"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.tools import BaseTool

from server.tools import build_default_tools
from server.tools.base import WorkspaceError, resolve_inside, truncate


def _by_name(tools: list[BaseTool], name: str) -> BaseTool:
    for item in tools:
        if item.name == name:
            return item
    raise AssertionError(f"没有工具 {name}，实际有 {[t.name for t in tools]}")


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
    (ws / "sub").mkdir()
    return ws


def test_resolve_inside_rejects_escape(workspace: Path) -> None:
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, "../outside.txt")
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, str(workspace.parent / "x.txt"))


def test_resolve_inside_allows_nested(workspace: Path) -> None:
    target = resolve_inside(workspace, "sub/new.txt")
    assert target == (workspace / "sub" / "new.txt").resolve()


def test_read_file_escape_returns_error_not_exception(workspace: Path) -> None:
    read_file = _by_name(build_default_tools(str(workspace)), "read_file")
    out = read_file.invoke({"path": "../../secret.txt"})
    assert out.startswith("ERROR:")


def test_edit_file_requires_unique_match(workspace: Path) -> None:
    edit = _by_name(build_default_tools(str(workspace)), "edit_file")

    ok = edit.invoke({"path": "a.txt", "old_string": "world", "new_string": "there"})
    assert "已修改" in ok
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "hello\nthere\n"

    missing = edit.invoke({"path": "a.txt", "old_string": "nope", "new_string": "x"})
    assert missing.startswith("ERROR:")


def test_write_file_creates_parents(workspace: Path) -> None:
    write = _by_name(build_default_tools(str(workspace)), "write_file")
    write.invoke({"path": "deep/nested/x.txt", "content": "v"})
    assert (workspace / "deep" / "nested" / "x.txt").read_text(encoding="utf-8") == "v"


def test_truncate_announces_cut() -> None:
    out = truncate("x" * 100, limit=10)
    assert out.startswith("x" * 10)
    assert "已截断 90" in out
