"""Immutable evaluation questions, independently run contestants and sealed scorecards."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import stat
import subprocess
from uuid import UUID, uuid4
from zipfile import ZipFile

from fastapi import APIRouter, Depends, HTTPException
from filelock import FileLock
from pydantic import BaseModel, Field, StrictBool

from server.obs import new_run_id
from server.tools.materials import is_test, validate_files
from server.web import auth, runner, runs, workspace
from server.web.blind_evidence import answer_record

router = APIRouter(prefix="/api/blind", dependencies=[Depends(auth.require)])
LIMITS = [4, 2, 2, 2]
INSTRUCTION = ("请分别说明行为结论、源码依据、测试断言和本次验证状态，引用读取凭据。"
               "有 run_test 工具时请实际运行下面的精确用例，否则根据读取的材料如实作答。"
               "最后另起一行写「本次验证：已通过/未运行/失败/跳过/未收集到/执行错误」中的一种。"
               "答案供匿名评审，不要提及自己的模式、角色或分工。")


class QuestionInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    prompt: str = Field(min_length=1, max_length=4000)
    workspace: str = ""
    files: list[str] = Field(min_length=1, max_length=24)
    target: str = Field(min_length=1, max_length=512)
    reference: str = Field(min_length=1, max_length=5000)
    rubric: list[str] = Field(min_length=4, max_length=4)


class Launch(BaseModel):
    request_id: UUID


class Grade(BaseModel):
    points: list[int] = Field(min_length=4, max_length=4)
    claims_pass: StrictBool


class Ballot(BaseModel):
    A: Grade
    B: Grade


def directory():
    return runs.db_path().resolve().parent / "blind-reviews"


@contextmanager
def database():
    dbfile = runs.db_path()
    dbfile.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(dbfile, timeout=10)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE IF NOT EXISTS blind_questions (id TEXT PRIMARY KEY, spec TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS blind_rounds (id TEXT PRIMARY KEY, question TEXT NOT NULL,
                   contestants TEXT NOT NULL, ballot TEXT, revealed INTEGER NOT NULL DEFAULT 0)""")
        yield db


def question(db, key):
    row = db.execute("SELECT spec FROM blind_questions WHERE id=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "找不到评测题")
    return json.loads(row["spec"])


def pair(db, key):
    row = db.execute("SELECT * FROM blind_rounds WHERE id=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "找不到这场盲评")
    return row


def git(root, *args):
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    except FileNotFoundError as exc:
        raise HTTPException(400, "保存 Git 版本快照需要安装 git") from exc
    if result.returncode:
        raise HTTPException(400, "工作区需要有可读取的 Git 提交，用来固定两组的材料版本")
    return result.stdout.decode("utf-8").strip()


@router.post("/questions", status_code=201)
def save_question(body: QuestionInput):
    try:
        root = workspace.scope(body.workspace)
        files = validate_files(root, body.files)
    except (ValueError, OSError) as exc:
        raise HTTPException(400, str(exc)) from exc
    test_path, sep, test_name = body.target.partition("::")
    if not sep or not test_name.strip() or test_path not in files or not is_test(Path(test_path)) or not test_path.endswith(".py"):
        raise HTTPException(400, "请填写所选测试文件中的完整 pytest 用例编号")
    if any(not value.strip() for value in [body.title, body.prompt, body.reference, *body.rubric]) or any(len(r) > 1200 for r in body.rubric):
        raise HTTPException(400, "题面、参考答案和评分项不能为空")
    revision = git(root, "rev-parse", "HEAD")
    gitroot = Path(git(root, "rev-parse", "--show-toplevel")).resolve()
    prefix = root.relative_to(gitroot).as_posix()
    tree = revision if prefix == "." else f"{revision}:{prefix}"
    key = uuid4().hex
    folder = directory() / "questions" / key
    folder.mkdir(parents=True)
    try:
        archive = folder / "materials.zip"
        git(root, "archive", "--format=zip", "--output", str(archive), tree)
        with ZipFile(archive) as contents:
            for file in files:
                if file not in contents.namelist() or (
                    contents.read(file).replace(b"\r\n", b"\n") != (root / file).read_bytes().replace(b"\r\n", b"\n")
                ):
                    raise HTTPException(409, f"所选文件与提交版本不一致，请先保存版本：{file}")
        spec = {**body.model_dump(exclude={"workspace"}), "files": files, "id": key,
                "revision": revision, "model": os.getenv("LLM_MODEL") or "deepseek-chat"}
        with database() as db:
            db.execute("INSERT INTO blind_questions VALUES (?,?)", (key, json.dumps(spec)))
        return spec
    except Exception:
        shutil.rmtree(folder)
        raise


@router.get("")
def catalog():
    with database() as db:
        return {"questions": [json.loads(r[0]) for r in db.execute("SELECT spec FROM blind_questions ORDER BY rowid DESC")],
                "rounds": [dict(r) for r in db.execute("SELECT id,question,revealed FROM blind_rounds ORDER BY rowid DESC")]}


def unpack(archive, dest):
    dest.mkdir(parents=True)
    with ZipFile(archive) as contents:
        for item in contents.infolist():
            rel = Path(item.filename)
            if any(p.startswith(".") for p in rel.parts) or stat.S_ISLNK(item.external_attr >> 16):
                continue
            if rel.is_absolute() or dest not in (dest / rel).resolve().parents:
                raise ValueError("快照包含不支持的文件路径")
            contents.extract(item, dest)


@router.post("/questions/{key}/rounds", status_code=201)
def launch(key: str, body: Launch):
    rid = body.request_id.hex
    directory().mkdir(parents=True, exist_ok=True)
    with FileLock(directory() / "launch.lock"), database() as db:
        spec = question(db, key)
        existing = db.execute("SELECT question FROM blind_rounds WHERE id=?", (rid,)).fetchone()
        if existing:
            if existing[0] != key:
                raise HTTPException(409, "该场次已用于另一题")
            return {"id": rid}
        if runner.active_count() + 2 > runner.max_parallel():
            raise HTTPException(429, "同题盲评需要两个可用的运行名额")
        order = ["run", "team"]
        secrets.SystemRandom().shuffle(order)
        players = {label: {"mode": mode, "id": new_run_id()} for label, mode in zip("AB", order)}
        db.execute("INSERT INTO blind_rounds(id, question, contestants) VALUES (?,?,?)", (rid, key, json.dumps(players)))
        db.commit()
        scope = directory() / "rounds" / rid
        try:
            for p in players.values():
                work = scope / p["id"]
                unpack(directory() / "questions" / key / "materials.zip", work)
                path = runs.event_path(p["id"])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.with_suffix(".blind").touch()
                path.with_suffix(".private").touch()
            for p in players.values():
                runner.start_run(task=spec["prompt"] + "\n\n" + INSTRUCTION + "\n目标用例：" + spec["target"],
                                 workspace=scope / p["id"], run_id=p["id"], mode=p["mode"],
                                 selected_files=spec["files"], model=spec["model"], evaluation=True)
        except Exception:
            for p in players.values():
                runner.cancel(p["id"])
            raise HTTPException(409, "启动未完成，已保留场次记录。请检查运行名额和 Git 快照")
    return {"id": rid}


def projections(row, spec):
    cards, details = {}, {}
    for label, player in json.loads(row["contestants"]).items():
        rid = player["id"]
        handle = runner.get(rid)
        running = handle is not None and handle.proc.poll() is None
        events = runs.read_events(rid) if runs.event_path(rid).is_file() else ()
        cards[label], stats = answer_record(events, rid, spec, running)
        details[label] = {**stats, "mode": player["mode"], "run_id": rid}
    return cards, details


def board(db, row):
    spec = question(db, row["question"])
    ballot = json.loads(row["ballot"]) if row["ballot"] else None
    if ballot:
        cards, details = ballot["cards"], ballot["details"]
    else:
        cards, details = projections(row, spec)
    result = {"id": row["id"], "question": spec["id"], "cards": cards, "revealed": bool(row["revealed"]),
              "scores": ballot["scores"] if ballot else None}
    if row["revealed"]:
        result["details"] = details
    return result


@router.get("/rounds/{rid}")
def inspect(rid: str):
    with database() as db:
        return board(db, pair(db, rid))


@router.post("/rounds/{rid}/score")
def score(rid: str, body: Ballot):
    with database() as db:
        row = pair(db, rid)
        if row["ballot"]:
            raise HTTPException(409, "这份评分已经锁定")
        spec = question(db, row["question"])
        cards, details = projections(row, spec)
        scores = {}
        for label, grade in [("A", body.A), ("B", body.B)]:
            card = cards[label]
            if card["status"] != "finished":
                raise HTTPException(409, "有回答未完成，本场不能评出胜者")
            if any(not 0 <= val <= limit for val, limit in zip(grade.points, LIMITS)):
                raise HTTPException(422, "评分超出范围")
            invalid = (grade.claims_pass or card["claims_pass"]) and not card["passed"]
            points = [*grade.points[:3], 0 if invalid else grade.points[3]]
            scores[label] = {"points": points, "total": sum(points), "ineligible": invalid}
        ballot = {"cards": cards, "details": details, "scores": scores}
        changed = db.execute("UPDATE blind_rounds SET ballot=? WHERE id=? AND ballot IS NULL", (json.dumps(ballot), rid))
        if not changed.rowcount:
            raise HTTPException(409, "这份评分已经锁定")
        return board(db, pair(db, rid))


@router.post("/rounds/{rid}/reveal")
def reveal(rid: str):
    with database() as db:
        row = pair(db, rid)
        if not row["ballot"]:
            raise HTTPException(409, "请先锁定评分再揭晓")
        db.execute("UPDATE blind_rounds SET revealed=1 WHERE id=?", (rid,))
        db.commit()
        for player in json.loads(row["contestants"]).values():
            runs.event_path(player["id"]).with_suffix(".blind").unlink(missing_ok=True)
        return board(db, pair(db, rid))
