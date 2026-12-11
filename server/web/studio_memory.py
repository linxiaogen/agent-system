from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from server.obs import is_valid_run_id
from server.studio import memory
from server.studio.recording import events
from server.web import auth, runs

router = APIRouter(prefix="/api/studio/projects/{project}/memory", dependencies=[Depends(auth.require)])


class CreateNote(BaseModel):
    text: memory.NoteText
    source_run: str | None = None


class EditNote(BaseModel):
    revision: int = Field(ge=1)
    text: memory.NoteText | None = None
    enabled: bool | None = None


@router.get("")
def notes(project: memory.ProjectName):
    return memory.list_notes(runs.db_path(), project)


@router.post("", status_code=201)
def add(project: memory.ProjectName, body: CreateNote):
    if body.source_run is not None:
        if not is_valid_run_id(body.source_run):
            raise HTTPException(422, "来源会话编号无效")
        record = next((e for e in events(runs.event_path(body.source_run)) if e["type"] == "memory.loaded"), None)
        if not record or record["data"]["project"] != project:
            raise HTTPException(409, "来源会话不属于这个项目")
    return {"id": memory.save(runs.db_path(), project, body.text, body.source_run)}


@router.patch("/{note_id}")
def edit(project: memory.ProjectName, note_id: str, body: EditNote):
    if body.text is None and body.enabled is None:
        raise HTTPException(422, "请提供修改内容")
    if not memory.change(runs.db_path(), project, note_id, body.revision, text=body.text, enabled=body.enabled):
        raise HTTPException(409, "约定已被修改或删除，请重新核对")
    return {"ok": True}


@router.delete("/{note_id}")
def remove(project: memory.ProjectName, note_id: str, revision: int = Query(ge=1)):
    if not memory.change(runs.db_path(), project, note_id, revision, delete=True):
        raise HTTPException(409, "约定已被修改或删除，请重新核对")
    return {"ok": True}
