from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from server.obs import is_valid_run_id
from server.studio import case, regressions
from server.studio.recording import project
from server.web import auth, runs

router = APIRouter(prefix="/api/studio/runs/{run_id}/regressions", dependencies=[Depends(auth.require)])
Sequence = Annotated[str, StringConstraints(pattern=r"^[AB]{1,16}$")]


class SaveCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sequence: Sequence
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sequence: Sequence | None = None
    case_id: str | None = None
    versions: list[Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]] = Field(min_length=1, max_length=2)


def recording(run_id):
    if not is_valid_run_id(run_id) or not case.workspace_for(run_id).is_dir():
        raise HTTPException(404, "找不到打砖块副本")
    packet = project(runs.event_path(run_id))
    name = packet.get("project_memory", {}).get("project")
    if not name:
        raise HTTPException(409, "项目快照尚未就绪")
    return packet, name


@router.get("")
def library(run_id: str):
    _, name = recording(run_id)
    return regressions.list_cases(runs.db_path(), name)


@router.post("")
def save(run_id: str, body: SaveCase):
    _, name = recording(run_id)
    return regressions.save(runs.db_path(), name, body.sequence, body.name)


@router.post("/trial")
def trial(run_id: str, body: Trial):
    packet, name = recording(run_id)
    if (body.case_id is None) == (body.sequence is None):
        raise HTTPException(422, "请选择一道已保存的用例或一组碰撞")
    if body.case_id is not None:
        spec = regressions.saved(runs.db_path(), name, body.case_id)
        if not spec:
            raise HTTPException(404, "当前项目没有这条用例")
    else:
        spec = regressions.problem(runs.db_path(), name, body.sequence)
    results = []
    for version in dict.fromkeys(body.versions):
        source = packet["versions"].get(version)
        if source is None:
            raise HTTPException(404, "当前副本没有这个代码版本")
        checks = case.verify(source, spec)
        results.append({"version": version, "checks": [c for c in checks if c["id"].startswith("collision-")]})
    return {"problem": spec, "runs": results}
