"""Workspace-relative text materials used by the file picker and evidence runs."""

from pathlib import Path

from server.privacy import sensitive
from server.tools.base import WorkspaceError, resolve_inside


EXCLUDED = {
    "node_modules",
    "venv",
    "__pycache__",
    "build",
    "dist",
    "data",
    "dist-pages",
}


def visible(path: Path) -> bool:
    return not sensitive(path) and not any(
        part.startswith(".") or part.lower() in EXCLUDED for part in path.parts
    )


def material_path(root: Path, raw: str) -> Path:
    relative = Path(raw)
    if relative.is_absolute() or not visible(relative):
        raise WorkspaceError("请选择工作区内的文件")
    target = resolve_inside(root, raw)
    if target != root.resolve() / relative or not visible(
        target.relative_to(root.resolve())
    ):
        raise WorkspaceError("路径不在可选范围内")
    return target


def selectable(path: Path) -> bool:
    return path.suffix.lower() in {
        ".py",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".vue",
        ".cjs",
        ".mjs",
        ".css",
        ".html",
        ".md",
        ".rst",
        ".txt",
        ".json",
        ".toml",
        ".yaml",
        ".yml",
        ".xml",
        ".ini",
        ".sh",
        ".ps1",
        ".sql",
        ".java",
        ".go",
        ".rs",
        ".c",
        ".cpp",
        ".h",
    } or path.name in {"Dockerfile", "Makefile"}


def validate_files(root: Path, names: list[str]) -> list[str]:
    if len(names) > 24:
        raise WorkspaceError("一次最多选择 24 个文件")
    files = []
    for name in names:
        path = material_path(root, name)
        if not selectable(path) or not path.is_file():
            raise WorkspaceError(f"文件不可选：{name}")
        files.append(path.relative_to(root.resolve()).as_posix())
    return list(dict.fromkeys(files))


def is_test(path: Path) -> bool:
    return (
        "tests" in path.parts
        or path.name.startswith("test_")
        or path.stem.endswith("_test")
        or ".test." in path.name
        or ".spec." in path.name
    )
