"""User-managed project conventions shared by fresh Studio sessions."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Annotated
from uuid import uuid4

from langchain_core.messages import HumanMessage
from pydantic import StringConstraints

DEFAULT_PROJECT = "打砖块"
ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40,
                                               pattern=r"^[\p{L}\p{N}_-]+$")]
NoteText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


@contextmanager
def connection(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS studio_memory (
            project TEXT NOT NULL, id TEXT PRIMARY KEY, text TEXT NOT NULL, source_run TEXT,
            enabled INTEGER NOT NULL DEFAULT 1, revision INTEGER NOT NULL DEFAULT 1,
            updated_at TEXT NOT NULL)""")
        yield db


def projects(path: Path) -> list[str]:
    with connection(path) as db:
        return [r[0] for r in db.execute(
            "SELECT DISTINCT project FROM studio_memory WHERE project NOT LIKE 'workbench:%' ORDER BY project")]


def list_notes(path: Path, project: str, *, active_only: bool = False) -> list[dict]:
    with connection(path) as db:
        rows = db.execute("""SELECT id, text, source_run, enabled, revision, updated_at
            FROM studio_memory WHERE project = ? AND (enabled = 1 OR ? = 0)
            ORDER BY updated_at, id""", (project, active_only))
        return [dict(dict(row), enabled=bool(row["enabled"])) for row in rows]


def save(path: Path, project: str, text: str, source_run: str | None) -> str:
    note_id = uuid4().hex
    with connection(path) as db:
        db.execute("""INSERT INTO studio_memory (id, project, text, source_run, updated_at)
            VALUES (?, ?, ?, ?, ?)""", (note_id, project, text, source_run, datetime.now(timezone.utc).isoformat()))
    return note_id


def change(path: Path, project: str, note_id: str, revision: int, *,
           text: str | None = None, enabled: bool | None = None, delete: bool = False) -> bool:
    with connection(path) as db:
        key = (project, note_id, revision)
        if delete:
            return db.execute("DELETE FROM studio_memory WHERE project=? AND id=? AND revision=?", key).rowcount == 1
        return db.execute("""UPDATE studio_memory SET text=coalesce(?,text), enabled=coalesce(?,enabled),
            revision=revision+1, updated_at=? WHERE project=? AND id=? AND revision=?""",
            (text, enabled, datetime.now(timezone.utc).isoformat(), *key)).rowcount == 1


def message(project: str, notes: list[dict]) -> HumanMessage:
    references = [{"约定": n["text"], "记忆条目编号": n["id"], "版本": n["revision"],
                   "记忆来源": ({"类型": "会话", "会话编号": n["source_run"]} if n["source_run"]
                                else {"类型": "项目设置"})} for n in notes]
    return HumanMessage(name="project_memory", content=f"项目「{project}」中由用户保存的项目记忆。"
                        "仅在与当前任务相关时采用，以当前用户要求为准。\n"
                        + json.dumps(references, ensure_ascii=False))
