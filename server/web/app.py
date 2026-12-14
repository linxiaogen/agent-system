"""Web 应用（FastAPI）：**默认只读，配了口令才可写**。

两种状态由 ``AGENT_WEB_PASSWORD`` 决定，代码里没有"半开"的中间态：

- **没配口令（默认）**：只有读接口——run 列表、事件回放（SSE）、快照历史。
  所有写接口一律 403，不是 405：路由是存在的，只是守卫拒绝。
- **配了口令**：可登录发起 run / fanout / team、审批挂起的调用、在同一 thread
  里接着聊、取消正在跑的子进程。

写接口的安全靠三条边界（DESIGN.md §9），缺一条都别想上公网：

1. ``auth.require``：单口令 → HMAC 签名 cookie，登录失败按 IP 限流；
2. ``runner.resolve_workspace``：workspace 必须落在 ``AGENT_WORKSPACE_ROOT`` 之下；
3. Web **不亲自跑图**：``POST /api/runs`` 只 spawn 一个 ``python -m cli.main``
   子进程，进程隔离、崩了不带走 Web，事件照旧写 JSONL、SSE 直接 tail。

即便如此它**仍不是公网就绪**：没有 TLS、没有按用户的权限、没有按 run 的容器隔离。
上线前要补的清单在 DESIGN.md §9/§10。

启动：``agent web``（默认只绑 127.0.0.1）
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from threading import Lock
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from server.events import redact
from server.obs import is_valid_run_id, new_run_id
from server.store.checkpoints import list_history, open_checkpointer
from server.web import auth, runner
from server.web import studio_memory, studio_regressions
from server.web import workspace as workspace_browser
from server.web import context_inspection
from server.web import blind_reviews, chat_library
from server import chat_materials
from server.tools.materials import validate_files
from server.studio.memory import DEFAULT_PROJECT, ProjectName
from server.web import runs as runstore

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="agent-system · 回放",
    description=(
        "默认只读：看 run 列表、事件时间线、快照历史。"
        "配置 AGENT_WEB_PASSWORD 并登录后才能发起 run / 审批。"
    ),
    version="0.2.0",
)


app.include_router(studio_memory.router)
app.include_router(studio_regressions.router)
app.include_router(workspace_browser.router)
app.include_router(context_inspection.router)
app.include_router(chat_library.router)
app.include_router(blind_reviews.router)


@app.exception_handler(runner.CapacityError)
def _capacity_error(_request: Request, exc: runner.CapacityError) -> JSONResponse:
    """并发到顶：所有 spawn 的地方（run / team / fanout / studio / resume / chat）
    都会抛这一个异常，在这里统一翻译成 429，不用每个接口各写一遍。"""
    return JSONResponse(status_code=429, content={"detail": str(exc)})


# --------------------------------------------------------------------------- #
# 读取接口
# --------------------------------------------------------------------------- #
def _checked(run_id: str) -> str:
    """run_id 直接来自 URL，会拼进文件路径——先过白名单。

    真机事故：Windows 上 ``%5C`` 能过路由匹配，``..\\..\\.tmp\\x`` 会被写到
    ``data/weblogs`` 之外。这里统一挡掉，顺便对外只说「没有这个 run」。
    """
    if not is_valid_run_id(run_id) or runstore.event_path(run_id).with_suffix(".blind").exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")
    return run_id


def _is_https(request: Request) -> bool:
    """这个请求是不是走的 HTTPS（直连或反代）。

    反代（Caddy）到应用这一段是明文，真实协议只在 X-Forwarded-Proto 里；
    而 uvicorn 的 ``--proxy-headers`` 只信任 127.0.0.1 来的转发，容器里反代的
    源地址是桥接网段，所以这里自己看头，不依赖那一层。
    """
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return forwarded == "https" or request.url.scheme == "https"


@app.get("/api/runs")
def api_runs(request: Request) -> dict[str, Any]:
    """最近的 run 列表（新的在前）。"""
    items = runstore.list_runs()
    if not auth.authenticated(request):
        for item in items:
            if item.get("private_materials"):
                item.update(task=None, workspace=None)
    return {"runs": items, "count": len(items)}


@app.get("/api/runs/{run_id}")
def api_run(run_id: str, request: Request) -> dict[str, Any]:
    _checked(run_id)
    path = runstore.event_path(run_id)
    if path.exists():
        item = runstore.summarise(path)
        if item.get("private_materials") and not auth.authenticated(request):
            item.update(task=None, workspace=None)
        return item
    # Web 刚起的 run 可能还没写出第一行日志；这时给个"运行中"的占位而不是 404，
    # 否则前端一发起就报错（真机踩过）。
    if runner.is_known(run_id):
        return {
            "run_id": run_id,
            "mode": "run",
            "task": None,
            "model": None,
            "workspace": None,
            "events": 0,
            "status": "running",
            "updated_at": None,
        }
    raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")


@app.get("/api/runs/{run_id}/history")
async def api_history(run_id: str, request: Request) -> dict[str, Any]:
    """快照列表：M5 的时间旅行数据源（第几步、消息数、checkpoint）。"""
    _checked(run_id)
    if not runstore.event_path(run_id).exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")

    db = runstore.db_path()
    if runstore.event_path(run_id).with_suffix(".private").exists():
        auth.require(request)
    if not db.exists():
        return {"run_id": run_id, "snapshots": []}

    async with open_checkpointer(db) as saver:
        snapshots = await list_history(saver, run_id)
    return {"run_id": run_id, "snapshots": snapshots}


def _sse(event: dict[str, Any]) -> str:
    """SSE 帧：``id`` 让浏览器断线重连时能带 Last-Event-ID 续传。"""
    return f"id: {event.get('seq')}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


#: 默认不推给浏览器的调试事件：llm.request/response 里是**完整 prompt 与响应**，
#: 可能包含 .env 里的密钥。要排查时用 ?debug=1 显式打开。
_DEBUG_ONLY = {"llm.request", "llm.response", "memory.loaded"}


async def _stream(run_id: str, after: int, follow: bool, debug: bool, private_memory: bool = False) -> AsyncIterator[str]:
    offset = 0
    idle = 0
    while True:
        events, offset = runstore.read_events_from(run_id, offset)
        if not private_memory and (runstore.event_path(run_id).with_suffix(".private").is_file() or any(
            e["type"] == "chat.materials" or e["type"] == "run.started" and e["data"].get("selected_files")
            for e in events)):
            return
        fresh = [event for event in events if int(event.get("seq") or 0) > after]
        for event in fresh:
            after = int(event.get("seq") or 0)
            if not debug and str(event.get("type")) in _DEBUG_ONLY:
                continue
            if not private_memory and (event["type"] == "memory.loaded" or (
                event["type"] == "llm.request" and any(m.get("name") == "project_memory"
                    for m in event["data"].get("messages", []) if isinstance(m, dict)))):
                continue
            yield _sse(redact(event))

        if not follow:
            return
        # follow：CLI 那边还在写，这里就继续等；长时间没新事件就收工，别留半开连接
        idle = 0 if fresh else idle + 1
        if idle > 120:
            return
        await asyncio.sleep(0.5)


@app.get("/api/runs/{run_id}/events")
async def api_events(
    run_id: str,
    request: Request,
    follow: bool = False,
    debug: bool = False,
    last_event_id: str | None = Header(default=None),
) -> StreamingResponse:
    """回放事件流。

    - 默认一次性回放全部历史，并**过滤掉带完整 prompt 的 llm.* 事件**
    - ``follow=1`` 时继续等待新事件（CLI 正在跑的时候用）
    - ``debug=1`` 时连 llm.* 一起推（排查用，注意里面有 prompt 原文）
    - 带 ``Last-Event-ID`` 头则从该事件之后续传
    """
    _checked(run_id)
    # 刚起的 run 日志可能还没落盘，这时也给它开绿灯（follow 会等它写出来）
    path = runstore.event_path(run_id)
    if not path.exists() and not runner.is_known(run_id):
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")
    authenticated = auth.authenticated(request)
    if debug:
        auth.require(request)
    if not authenticated and (path.with_suffix(".private").exists() or
            (runstore.first_event(path) or {}).get("data", {}).get("selected_files")):
        raise HTTPException(status_code=401, detail="登录后可查看含工作区文件的运行记录")

    try:
        after = int(last_event_id or request.headers.get("last-event-id") or 0)
    except ValueError:
        after = 0

    return StreamingResponse(
        _stream(run_id, after, follow, debug, private_memory=authenticated),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 反代别缓冲，否则 SSE 会攒一批才发
        },
    )


# --------------------------------------------------------------------------- #
# 登录与写接口（需要 AGENT_WEB_PASSWORD）
# --------------------------------------------------------------------------- #
class LoginBody(BaseModel):
    password: str = Field(default="")


class RunRequest(BaseModel):
    task: str = Field(min_length=1, max_length=4000)
    workspace: str | None = None
    mode: str = "run"
    n: int | None = None
    selected_files: list[str] = Field(default_factory=list, max_length=24)
    attachment_ids: list[str] = Field(default_factory=list, max_length=chat_materials.MAX_FILES)


class ResumeRequest(BaseModel):
    approve: bool = False
    deny: bool = False
    answer: str | None = None


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    attachment_ids: list[str] = Field(default_factory=list, max_length=chat_materials.MAX_FILES)


@app.get("/api/auth/session")
def api_session(request: Request) -> dict[str, Any]:
    return {
        "write_enabled": auth.write_enabled(),
        "authenticated": auth.authenticated(request),
    }


@app.post("/api/studio/runs", dependencies=[Depends(auth.require)])
def start_studio_run(project: ProjectName = DEFAULT_PROJECT, dispatch: bool = False, challenge: bool = False) -> dict:
    import os
    import shutil
    if (not challenge and not os.getenv("LLM_API_KEY")) or not shutil.which("node"):
        raise HTTPException(503, "实时修复需要配置模型并安装 Node.js。")
    run_id = new_run_id()
    runner.start_studio(run_id, project, dispatch=dispatch, challenge=challenge)
    return {"run_id": run_id}


@app.get("/api/studio/runs/{run_id}", dependencies=[Depends(auth.require)])
def studio_recording(run_id: str) -> dict:
    from server.studio.case import workspace_for
    from server.studio.recording import project
    _checked(run_id)
    handle = runner.get(run_id)
    if not workspace_for(run_id).is_dir() and (not handle or handle.kind != "studio"):
        raise HTTPException(404, "找不到案例运行记录")
    packet = project(runstore.event_path(run_id))
    if runner.is_running(run_id):
        packet["status"] = "running"
    elif packet["status"] == "running":
        packet["status"] = "failed"
    return packet


class RuleQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    step: int = Field(gt=0)


@app.get("/api/studio/projects", dependencies=[Depends(auth.require)])
def studio_projects() -> list[str]:
    from server.studio.memory import projects
    return projects(runstore.db_path())


@app.get("/api/studio/rules/search")
def search_studio_rules(q: str = Query(min_length=1, max_length=500)) -> dict:
    from server.studio.rules import HANDBOOK, Handbook
    if not q.strip():
        raise HTTPException(422, "请输入规则问题")
    book = Handbook(HANDBOOK.read_text(encoding="utf-8"))
    return {"search": book.search(q.strip()), "docs": {book.revision: book.source}}


@app.post("/api/studio/runs/{run_id}/questions", dependencies=[Depends(auth.require)])
async def ask_studio_rules(run_id: str, body: RuleQuestion) -> dict:
    import os
    from cli.main import make_model
    from server.studio.questions import ask
    if not body.question.strip():
        raise HTTPException(422, "请输入规则问题")
    packet = studio_recording(run_id)
    step = next((s for s in packet["steps"] if s["seq"] == body.step and "anchor_seq" not in s), None)
    if step is None:
        raise HTTPException(404, "找不到所选步骤")
    if not packet.get("rule_docs"):
        raise HTTPException(409, "本次运行没有可核对的规则快照")

    def configured_model():
        if not os.getenv("LLM_API_KEY"):
            raise RuntimeError("模型未配置")
        return make_model()

    query_id = await ask(runstore.event_path(run_id), packet, step, body.question.strip(), configured_model)
    return {"query_id": query_id}


@app.post("/api/auth/login")
def api_login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
    client = request.client.host if request.client else "-"
    token = auth.login(body.password, client)
    response.set_cookie(
        auth.COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=auth.TTL_SECONDS,
        # 走 HTTPS 时必须带 Secure，否则这张会话票据会跟着明文请求一起发出去。
        # 默认的本地 http 又不能加（加了浏览器就不回传了），所以按实际协议判断。
        secure=_is_https(request),
    )
    return {"ok": True}


@app.post("/api/runs", dependencies=[Depends(auth.require)])
def api_create_run(body: RunRequest) -> dict[str, Any]:
    """起一个 run。真正执行的是子进程里的 CLI，Web 只负责编排。

    ``mode`` 支持 run / fanout / team；fanout 的并发路数 1-8，team 是 1-4。
    """
    if body.mode not in runner.MODE_LIMITS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的 mode：{body.mode}（可选：{', '.join(runner.MODE_LIMITS)}）",
        )

    n = body.n
    limits = runner.MODE_LIMITS[body.mode]
    if limits is not None:
        n = n if n is not None else runner.MODE_DEFAULT_N.get(body.mode, 2)
        low, high = limits
        if not low <= n <= high:
            raise HTTPException(
                status_code=400, detail=f"{body.mode} 的并发路数只能是 {low}-{high}，你给了 {n}"
            )

    try:
        workspace = runner.resolve_workspace(body.workspace)
        if body.attachment_ids:
            with chat_materials.database(runstore.db_path()) as db:
                chat_materials.attachments(db, workspace, body.attachment_ids)
        selected_files = []
        if body.selected_files:
            if body.mode not in {"run", "team"}:
                raise ValueError("选文件调研请使用 run 或 team 模式")
            selected_files = validate_files(workspace_browser.scope(body.workspace), body.selected_files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    run_id = new_run_id()
    try:
        handle = runner.start_run(
            task=body.task, workspace=workspace, run_id=run_id, mode=body.mode, n=n,
            **({"selected_files":selected_files} if selected_files else {}),
            **({"attachment_ids":body.attachment_ids} if body.attachment_ids else {}),
        )
    except OSError as exc:  # noqa: BLE001 - 起不来要给出可读原因
        raise HTTPException(status_code=500, detail=f"启动失败：{exc}") from exc

    return {
        "run_id": run_id,
        "pid": handle.pid,
        "workspace": str(workspace),
        "mode": body.mode,
        "n": n,
    }


@app.post("/api/runs/{run_id}/message", dependencies=[Depends(auth.require)])
def api_chat(run_id: str, body: ChatRequest) -> dict[str, Any]:
    """在已有 run 的上下文里接着说一句（同一个 thread，日志追加）。

    只支持 ``mode=run``：fanout / team 的状态形状不同（一个是 subtasks，一个是
    assignments），拿主图的 agent 去接它们只会跑出莫名其妙的东西。
    """
    _checked(run_id)
    path = runstore.event_path(run_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")

    if runner.is_running(run_id):
        raise HTTPException(status_code=409, detail="这个 run 还在跑，等它停下再说")

    summary = runstore.summarise(path)
    if summary["mode"] != "run":
        raise HTTPException(
            status_code=400,
            detail=f"只有 run 模式能接着聊（这条是 {summary['mode']}）",
        )
    if summary["status"] == "waiting":
        raise HTTPException(status_code=409, detail="这个 run 停在审批/提问上，先处理它")

    try:
        if body.attachment_ids:
            from server.studio.case import workspace_for
            workspace = runner.resolve_workspace(summary["workspace"])
            if workspace == workspace_for(run_id):
                raise ValueError("附件仅适用于通用对话")
            with chat_materials.database(runstore.db_path()) as db:
                chat_materials.attachments(db, workspace, body.attachment_ids)
        handle = runner.start_chat(run_id, body.text, **({"attachment_ids":body.attachment_ids} if body.attachment_ids else {}))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"启动失败：{exc}") from exc
    return {"run_id": run_id, "pid": handle.pid}


_resume_lock = Lock()


@app.post("/api/runs/{run_id}/resume", dependencies=[Depends(auth.require)])
def api_resume_run(run_id: str, body: ResumeRequest) -> dict[str, Any]:
    _checked(run_id)
    # 不存在的 run_id 也拒绝：否则登录用户能无限起子进程（真机审计指出的）
    if not runstore.event_path(run_id).exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")
    if runner.is_running(run_id) and not runner.wait(run_id, timeout=3.0):
        raise HTTPException(status_code=409, detail="这个 run 还在跑，等它停下来")
    if sum([body.approve, body.deny, body.answer is not None]) != 1:
        raise HTTPException(status_code=400, detail="approve / deny / answer 必须且只能给一个")

    try:
        with _resume_lock:
            path = runstore.event_path(run_id)
            started = runstore.first_event(path) or {}
            if started.get("data", {}).get("breakout_dispatch"):
                if runner.is_running(run_id) or runstore.summarise(path)["status"] != "waiting":
                    raise HTTPException(409, "这次派单当前没有待处理的审批")
                choosing = started["data"].get("challenge_project") and studio_recording(run_id).get("question")
                if choosing:
                    from server.studio.regressions import valid_sequence
                    if not valid_sequence(body.answer):
                        raise HTTPException(400, "请先选择碰撞顺序")
                elif body.answer is not None:
                    raise HTTPException(400, "请选择批准或拒绝派单")
                elif body.approve and started["data"].get("challenge_project"):
                    import os
                    if not os.getenv("LLM_API_KEY"):
                        raise HTTPException(503, "请配置模型后再批准修复")
            handle = runner.resume_run(
                run_id, approve=body.approve, deny=body.deny, answer=body.answer
            )
    except OSError as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"启动失败：{exc}") from exc
    return {"run_id": run_id, "pid": handle.pid}


@app.post("/api/runs/{run_id}/cancel", dependencies=[Depends(auth.require)])
def api_cancel_run(run_id: str) -> dict[str, Any]:
    _checked(run_id)
    if not runner.cancel(run_id):
        raise HTTPException(status_code=409, detail="这个 run 不在运行中")
    return {"cancelled": True, "run_id": run_id}


# --------------------------------------------------------------------------- #
# 静态页面
# --------------------------------------------------------------------------- #
@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
