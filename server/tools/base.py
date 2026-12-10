"""工具层公共设施：路径沙箱、输出裁剪、结构化返回。

所有工具都必须经过 ``resolve_inside``，这是 M0 唯一的安全边界：
agent 只能碰 workspace 里面的东西。

**工具返回 ``(content, artifact)``**（LangChain 的 ``content_and_artifact``）：
- ``content`` 是给模型看的字符串，保持人类可读、出错也返回字符串；
- ``artifact`` 是给 UI 看的结构化数据（``ok`` / ``duration_ms`` / ``diff`` / ``path``），
  翻译层会把它变成 ``tool.result`` 与 ``artifact.created`` 事件。

这样模型不必为了「让界面能渲染」而读到一堆 JSON。
"""

from __future__ import annotations

import difflib
import time
from pathlib import Path
from typing import Any

DEFAULT_MAX_CHARS = 20_000

#: artifact 里 diff 的上限，避免一次大文件改动把事件流撑爆
DIFF_LIMIT = 6_000


class WorkspaceError(ValueError):
    """路径越界。工具会把它转成字符串回给模型，而不是抛异常。"""


def resolve_inside(workspace: str | Path, path: str) -> Path:
    """把相对路径解析到 workspace 内，并确认没有越界。

    - 相对路径以 workspace 为根
    - 绝对路径也允许，但必须落在 workspace 里面
    - 先 resolve() 再比较，``..`` 和符号链接都会现形
    """
    root = Path(workspace).resolve()
    candidate = Path(path)
    target = (candidate if candidate.is_absolute() else root / candidate).resolve()
    if target != root and root not in target.parents:
        raise WorkspaceError(f"路径越界：{path}（只允许访问 {root} 内部）")
    return target


def rel(workspace: str | Path, target: Path) -> str:
    """给模型看的路径：相对 workspace，统一用 /。"""
    try:
        return target.resolve().relative_to(Path(workspace).resolve()).as_posix() or "."
    except ValueError:
        return str(target)


def truncate(text: str, limit: int = DEFAULT_MAX_CHARS) -> str:
    """截断并明确告知，避免模型以为看到了全部内容。"""
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"{text[:limit]}\n\n...[已截断 {omitted} 个字符]"


# --------------------------------------------------------------------------- #
# 结构化返回
# --------------------------------------------------------------------------- #
def elapsed_ms(start: float) -> float:
    """从 ``time.perf_counter()`` 起算的毫秒数。"""
    return round((time.perf_counter() - start) * 1000, 1)


def ok(content: str, start: float, **fields: Any) -> tuple[str, dict[str, Any]]:
    """成功返回：给模型看的文本 + 给 UI 看的结构化产物。"""
    return content, {"ok": True, "duration_ms": elapsed_ms(start), **fields}


def fail(content: str, start: float, **fields: Any) -> tuple[str, dict[str, Any]]:
    """失败返回。``content`` 仍以 ``ERROR:`` 开头，模型靠这个判断要不要修。"""
    return content, {"ok": False, "duration_ms": elapsed_ms(start), **fields}


def unified_diff(path: str, before: str, after: str, *, limit: int = DIFF_LIMIT) -> str:
    """生成 unified diff 文本，供 UI 的 DiffView 直接渲染。"""
    lines = difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{path}",
        tofile=f"b/{path}",
        n=3,
    )
    text = "".join(lines)
    if len(text) > limit:
        text = text[:limit] + "\n...[diff 已截断]"
    return text
