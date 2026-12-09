"""工具层公共设施：路径沙箱、输出裁剪。

所有工具都必须经过 ``resolve_inside``，这是 M0 唯一的安全边界：
agent 只能碰 workspace 里面的东西。
"""

from __future__ import annotations

from pathlib import Path

DEFAULT_MAX_CHARS = 20_000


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
