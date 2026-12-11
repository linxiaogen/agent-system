"""Private workspace library and direct-to-chat uploads."""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from server import chat_materials as materials
from server.studio import memory
from server.web import auth, runs
from server.web.workspace import scope
from server.obs import is_valid_run_id

router = APIRouter(prefix="/api/chat-materials", dependencies=[Depends(auth.require)])


def workspace_for(raw):
    try:
        return scope(raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/upload", status_code=201)
async def upload(request: Request, name: str = Query(max_length=180), workspace: str = "", library: bool = False):
    root = workspace_for(workspace)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > materials.MAX_BYTES:
            raise HTTPException(413, "每个附件最多 6 MiB")
        raw.extend(chunk)
    from starlette.concurrency import run_in_threadpool
    try:
        return await run_in_threadpool(materials.upload, runs.db_path(), root, name, bytes(raw), library)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def inventory(workspace: str = ""):
    root = workspace_for(workspace)
    return {"documents": materials.library_docs(runs.db_path(), root),
            "notes": memory.list_notes(runs.db_path(), materials.scope_key(root))}


@router.delete("/documents/{key}")
def remove(key: str, workspace: str = ""):
    if not materials.remove_document(runs.db_path(), workspace_for(workspace), key):
        raise HTTPException(404, "未找到这份工作区文档")
    return {"ok": True}


class Note(BaseModel):
    text: memory.NoteText
    source_run: str | None = None


@router.post("/notes", status_code=201)
def save_note(body: Note, workspace: str = ""):
    root = workspace_for(workspace)
    if body.source_run:
        if not is_valid_run_id(body.source_run):
            raise HTTPException(422, "来源会话无效")
        header = runs.first_event(runs.event_path(body.source_run)) or {}
        started = header.get("data", header)
        if not started.get("workspace") or workspace_for(started["workspace"]) != root:
            raise HTTPException(409, "来源会话不属于当前工作区")
    return {"id": memory.save(runs.db_path(), materials.scope_key(root), body.text, body.source_run)}


class NoteUpdate(BaseModel):
    revision: int = Field(ge=1)
    enabled: bool


@router.patch("/notes/{key}")
def update_note(key: str, body: NoteUpdate, workspace: str = ""):
    if not memory.change(runs.db_path(), materials.scope_key(workspace_for(workspace)), key, body.revision,
                         enabled=body.enabled):
        raise HTTPException(409, "记忆版本已变化，请刷新后重试")
    return {"ok": True}


@router.delete("/notes/{key}")
def delete_note(key: str, revision: int = Query(ge=1), workspace: str = ""):
    if not memory.change(runs.db_path(), materials.scope_key(workspace_for(workspace)), key, revision, delete=True):
        raise HTTPException(409, "记忆版本已变化，请刷新后重试")
    return {"ok": True}
