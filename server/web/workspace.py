import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query

from server.events import redact_text
from server.tools.materials import material_path, selectable, validate_files, visible
from server.web import auth, runner

router = APIRouter(prefix="/api/workspace", dependencies=[Depends(auth.require)])


def scope(workspace):
    root = runner.resolve_workspace(workspace)
    if not visible(root.relative_to(runner.workspace_root())):
        raise ValueError("该目录不在可选范围内")
    return root


@router.get("/files")
def files(workspace: str = "", directory: str = "", q: str = Query("", max_length=200)):
    try:
        root = scope(workspace)
        folder = material_path(root, directory)
        if not folder.is_dir():
            raise ValueError("目录不存在")
        entries = []
        for base, dirs, names in os.walk(folder):
            parent = Path(base)

            def allowed(name):
                p = parent / name
                return (
                    visible(p.relative_to(root))
                    and not p.is_symlink()
                    and p.resolve() == p
                )

            dirs[:] = sorted(d for d in dirs if allowed(d))
            candidates = [(d, True) for d in dirs] if not q else []
            candidates += [
                (f, False)
                for f in sorted(names)
                if selectable(parent / f) and allowed(f)
            ]
            for name, is_dir in candidates:
                path = (parent / name).relative_to(root).as_posix()
                if q.casefold() in path.casefold():
                    entries.append({"path": path, "directory": is_dir})
                    if len(entries) > 200:
                        return {"entries": entries[:200], "limited": True}
            if not q:
                break
        return {"entries": entries, "limited": False}
    except (ValueError, OSError) as exc:
        raise HTTPException(400, "无法浏览此工作区或目录") from exc


@router.get("/preview")
def preview(path: str, workspace: str = ""):
    try:
        root = scope(workspace)
        [name] = validate_files(root, [path])
        with (root / name).open(encoding="utf-8") as f:
            text = f.read(16001)
        return {
            "path": name,
            "text": redact_text(text[:16000]),
            "truncated": len(text) > 16000,
        }
    except (ValueError, OSError) as exc:
        raise HTTPException(400, "无法预览此文本文件") from exc
