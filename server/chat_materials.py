"""Workspace-scoped documents, read receipts and uploads for ordinary conversations."""
import base64
from dataclasses import dataclass
from contextlib import closing, contextmanager
import hashlib
from io import BytesIO
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4
from zipfile import ZipFile, BadZipFile
from xml.etree import ElementTree

from langchain_core.messages import HumanMessage
from PIL import Image
from pypdf import PdfReader
from server.studio import memory
from server.tools.materials import selectable

MAX_BYTES = 6 * 1024 * 1024
MAX_TEXT = 300_000
MAX_FILES = 6
IMAGE_TYPES = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}


def scope_key(workspace: Path) -> str:
    return "workbench:" + os.path.normcase(str(workspace.resolve()))


@contextmanager
def database(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=8)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS chat_upload (
            id TEXT PRIMARY KEY, scope TEXT NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL,
            text TEXT, image BLOB, image_tokens INTEGER, library INTEGER NOT NULL, used INTEGER DEFAULT 0,
            created INTEGER DEFAULT (unixepoch()))""")
        db.execute("CREATE INDEX IF NOT EXISTS chat_upload_scope ON chat_upload(scope, library)")
        db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS chat_passage USING fts5(
            terms, upload UNINDEXED, line UNINDEXED, excerpt UNINDEXED)""")
        yield db


def extract_text(name, raw):
    ext = Path(name).suffix.lower()
    if ext == ".pdf":
        try:
            reader = PdfReader(BytesIO(raw))
            if reader.is_encrypted or len(reader.pages) > 150:
                raise ValueError()
            pages = []
            size = 0
            for page in reader.pages:
                part = page.extract_text() or ""
                size += len(part)
                if size > MAX_TEXT:
                    raise ValueError()
                pages.append(part)
            text = "\n".join(pages)
        except Exception as exc:
            raise ValueError("无法读取该 PDF，请上传未加密、150 页以内的文字版。") from exc
    elif ext == ".docx":
        try:
            with ZipFile(BytesIO(raw)) as doc:
                part = doc.getinfo("word/document.xml")
                if part.file_size > 8 * 1024 * 1024:
                    raise ValueError()
                root = ElementTree.fromstring(doc.read(part))
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            text = "\n".join("".join(t.text or "" for t in p.iter(ns + "t")) for p in root.iter(ns + "p"))
        except (BadZipFile, KeyError, ValueError, ElementTree.ParseError, RuntimeError, OSError) as exc:
            raise ValueError("无法读取 DOCX 正文。") from exc
    elif selectable(Path(name)) or ext in {".csv", ".tsv", ".log"}:
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError as exc:
            raise ValueError("文本附件需要使用 UTF-8 编码。") from exc
    else:
        raise ValueError("不支持该格式，可上传文本、代码、CSV、PDF、DOCX 或 PNG/JPEG/WebP 图片。")
    if not text.strip() or "\0" in text or len(text) > MAX_TEXT:
        raise ValueError("文件需包含可读取的正文，最多 30 万字符；扫描件可改传图片。")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def terms(text):
    result = []
    for word in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.casefold()):
        if word.isascii() or len(word) == 1:
            result.append(word)
        else:
            result.extend(word[i:i+2] for i in range(len(word)-1))
    return result


def passages(text):
    current = []
    size = 0
    for n, line in enumerate(text.splitlines(), 1):
        for offset in range(0, max(1, len(line)), 1000):
            part = line[offset:offset + 1000]
            if current and size + len(part) >= 1000:
                yield first, "\n".join(current)
                current, size = [], 0
            if not current:
                first = n
            current.append(part)
            size += len(part) + 1
    if current:
        yield first, "\n".join(current)


def upload(path, workspace, name, raw, library=False):
    if not name.strip() or len(name) > 180 or any(c in name for c in '/\\') or any(ord(c) < 32 for c in name):
        raise ValueError("文件名无效。")
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("每个附件需大于 0 字节且不超过 6 MiB。")
    image_format = IMAGE_TYPES.get(Path(name).suffix.lower())
    text, blob, pixels = None, None, 0
    if image_format:
        if library:
            raise ValueError("知识库接受有正文的文档，图片请作为对话附件发送。")
        try:
            with Image.open(BytesIO(raw), formats=[image_format]) as im:
                if im.width * im.height > 16_000_000:
                    raise ValueError("图片最多 1600 万像素。")
                pixels = 85 + 170 * math.ceil(im.width / 512) * math.ceil(im.height / 512)
                im.verify()
            mime, blob = Image.MIME[image_format], raw
        except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("图片损坏或扩展名与格式不符。") from exc
    else:
        text = extract_text(name, raw)
        mime = "text/plain"
    key = uuid4().hex
    with database(path) as db:
        db.execute("DELETE FROM chat_upload WHERE library=0 AND used=0 AND created<unixepoch()-86400")
        db.execute("""INSERT INTO chat_upload(id,scope,name,mime,text,image,image_tokens,library)
                      VALUES(?,?,?,?,?,?,?,?)""", (key, scope_key(workspace), name, mime, text, blob, pixels, library))
        if library:
            db.executemany("INSERT INTO chat_passage(terms,upload,line,excerpt) VALUES(?,?,?,?)",
                ((" ".join(terms(name+" "+part)), key, line, part) for line, part in passages(text)))
    return {"id": key, "name": name, "mime": mime}


def library_docs(path, workspace):
    with database(path) as db:
        return [dict(r) for r in db.execute(
            "SELECT id,name,mime FROM chat_upload WHERE scope=? AND library=1 ORDER BY created,name",
            (scope_key(workspace),))]


def remove_document(path, workspace, key):
    with database(path) as db:
        if db.execute("DELETE FROM chat_upload WHERE id=? AND scope=? AND library=1",
                      (key, scope_key(workspace))).rowcount:
            db.execute("DELETE FROM chat_passage WHERE upload=?", (key,))
            return True
    return False


def attachments(db, workspace, ids):
    if len(ids) > MAX_FILES or len(set(ids)) != len(ids):
        raise ValueError("每条消息最多 6 个不同附件。")
    rows = []
    for key in ids:
        row = db.execute("""SELECT id,name,mime,text,image_tokens FROM chat_upload
                            WHERE id=? AND scope=? AND library=0""", (key, scope_key(workspace))).fetchone()
        if row is None:
            raise ValueError("附件不属于该工作区或已过期，请重新上传。")
        rows.append(row)
    return rows


@dataclass
class RunUploads:
    path: Path
    workspace: Path
    files: list[dict]
    blocks: list[dict]

    @classmethod
    def load(cls, path, workspace, ids):
        files, blocks = [], []
        if ids:
            with database(path) as db:
                rows = attachments(db, workspace, ids)
                db.executemany("UPDATE chat_upload SET used=1 WHERE id=?", ((r["id"],) for r in rows))
            for r in rows:
                files.append({k: r[k] for k in ("id", "name", "mime")})
                if r["mime"].startswith("image/"):
                    blocks.append({"type": "text", "text": "图片附件：" + r["name"]})
                    blocks.append({"type": "image_url", "image_url": {"url": "attachment:" + r["id"]},
                                   "estimated_tokens": r["image_tokens"]})
                else:
                    blocks.append({"type": "text", "text": f"附件《{r['name']}》正文\n{r['text']}"})
        return cls(Path(path), workspace, files, blocks)

    def message(self, text):
        return HumanMessage(content=[{"type": "text", "text": text}, *self.blocks] if self.files else text)

    def load_images(self, messages):
        return image_input(messages, self.path, self.workspace)


def turn(path, workspace, question, ids):
    scope = scope_key(workspace)
    notes = memory.list_notes(Path(path), scope, active_only=True)
    query = list(dict.fromkeys(terms(question)))[:80]
    uploads = RunUploads.load(path, workspace, ids)
    with database(path) as db:
        hits = db.execute("""SELECT u.id,u.name,p.line,p.excerpt,p.rowid FROM chat_passage p
                 JOIN chat_upload u ON u.id=p.upload WHERE chat_passage MATCH ? AND u.scope=? AND u.library=1
                 ORDER BY rank,p.rowid LIMIT 4""", (" OR ".join('"'+w+'"' for w in query), scope)).fetchall() if query else []
    sources = []
    for h in hits:
        part = h["excerpt"]
        identity = hashlib.sha256(f"{h['id']}:{h['rowid']}".encode()).hexdigest()[:12]
        sources.append(dict(id=identity, kind="document", path=h["name"], start=h["line"],
                            end=h["line"]+part.count("\n"), excerpt=part, version=h["id"]))
    context = []
    if notes or sources:
        data = {"项目约定": [{"内容": n["text"], "来源": n["source_run"] or "工作区设置"} for n in notes],
                "检索资料": sources}
        context.append(HumanMessage(name="workspace_context", content=json.dumps(data, ensure_ascii=False)))
    info = {"files": uploads.files, "sources": sources,
            "notes": [{"text": n["text"], "source_run": n["source_run"]} for n in notes]}
    return context, uploads.message(question), info


def image_input(messages, path, workspace):
    """Expand checkpoint references only at the provider boundary."""
    result = []
    for msg in messages:
        if not isinstance(msg, HumanMessage) or not isinstance(msg.content, list):
            result.append(msg)
            continue
        blocks = []
        for b in msg.content:
            if not isinstance(b, dict) or b.get("type") != "image_url" or not b["image_url"]["url"].startswith("attachment:"):
                blocks.append(b)
                continue
            with database(path) as db:
                row = db.execute("SELECT mime,image FROM chat_upload WHERE id=? AND scope=?",
                    (b["image_url"]["url"].removeprefix("attachment:"), scope_key(workspace))).fetchone()
            if not row or not row["image"]:
                raise ValueError("会话引用的图片不可用，请检查附件数据库。")
            encoded = base64.b64encode(row["image"]).decode("ascii")
            blocks.append({"type":"image_url","image_url":{"url":f"data:{row['mime']};base64,{encoded}"}})
        result.append(msg.model_copy(update={"content": blocks}))
    return result
