"""Project-owned collision cases. The game and worker cannot set the oracle."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4


def valid_sequence(sequence) -> bool:
    return isinstance(sequence, str) and bool(re.fullmatch(r"[AB]{1,16}", sequence))


@contextmanager
def connection(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS breakout_regressions (
            id TEXT PRIMARY KEY, project TEXT NOT NULL, name TEXT NOT NULL,
            sequence TEXT NOT NULL, expected TEXT NOT NULL, UNIQUE(project, sequence))""")
        yield db


def unpack(row):
    return {**dict(row), "expected": json.loads(row["expected"])}


def list_cases(path, project):
    with connection(path) as db:
        return [unpack(r) for r in db.execute(
            "SELECT * FROM breakout_regressions WHERE project=? ORDER BY rowid", (project,))]


def problem(path, project, sequence):
    if not valid_sequence(sequence):
        raise ValueError("请选择 1 至 16 次砖 A 或砖 B 的碰撞")
    with connection(path) as db:
        row = db.execute("SELECT * FROM breakout_regressions WHERE project=? AND sequence=?",
                         (project, sequence)).fetchone()
    if row:
        return unpack(row)
    name = "同一局再次碰到 A 只计一次分" if sequence == "ABA" else " → ".join(sequence) + " 计分"
    return {"id": None, "project": project, "name": name, "sequence": sequence,
            "expected": [10 * len(set(sequence[:end])) for end in range(1, len(sequence) + 1)]}


def saved(path, project, case_id):
    with connection(path) as db:
        row = db.execute("SELECT * FROM breakout_regressions WHERE project=? AND id=?", (project, case_id)).fetchone()
    return unpack(row) if row else None


def save(path, project, sequence, name):
    spec = problem(path, project, sequence)
    with connection(path) as db:
        db.execute("""INSERT INTO breakout_regressions (id, project, name, sequence, expected)
            VALUES (?,?,?,?,?) ON CONFLICT(project,sequence) DO NOTHING""",
            (uuid4().hex, project, name or spec["name"], sequence, json.dumps(spec["expected"])))
        return unpack(db.execute("SELECT * FROM breakout_regressions WHERE project=? AND sequence=?",
                                 (project, sequence)).fetchone())
