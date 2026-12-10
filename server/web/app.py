"""只读回放 Web 应用（FastAPI）。

**只读**是刻意的设计决定，不是还没做完：

``run_command`` 能跑任意命令，审批（M2）背后是``interrupt()`` + checkpoint，
要放到公网上得先有一层鉴权和容器隔离。在那些到位之前，Web 只做「看」：
列出 run、回放事件、看快照历史。**没有任何能发起 run 的接口**——写接口一个都没有，
``POST /api/runs`` 会直接 405。

启动：``agent web``（默认只绑 127.0.0.1）
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from server.store.checkpoints import list_history, open_checkpointer
from server.web import runs as runstore

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="agent-system · 回放",
    description="只读：看 run 列表、事件时间线、快照历史。要发起 run 请用 CLI。",
    version="0.1.0",
)


# --------------------------------------------------------------------------- #
# 读取接口
# --------------------------------------------------------------------------- #
@app.get("/api/runs")
def api_runs() -> dict[str, Any]:
    """最近的 run 列表（新的在前）。"""
    items = runstore.list_runs()
    return {"runs": items, "count": len(items)}


@app.get("/api/runs/{run_id}")
def api_run(run_id: str) -> dict[str, Any]:
    path = runstore.event_path(run_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")
    return runstore.summarise(path)


@app.get("/api/runs/{run_id}/history")
async def api_history(run_id: str) -> dict[str, Any]:
    """快照列表：M5 的时间旅行数据源（第几步、消息数、checkpoint）。"""
    if not runstore.event_path(run_id).exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")

    db = runstore.db_path()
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
_DEBUG_ONLY = {"llm.request", "llm.response"}


async def _stream(run_id: str, after: int, follow: bool, debug: bool) -> AsyncIterator[str]:
    offset = 0
    idle = 0
    while True:
        events, offset = runstore.read_events_from(run_id, offset)
        fresh = [event for event in events if int(event.get("seq") or 0) > after]
        for event in fresh:
            after = int(event.get("seq") or 0)
            if not debug and str(event.get("type")) in _DEBUG_ONLY:
                continue
            yield _sse(event)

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
    if not runstore.event_path(run_id).exists():
        raise HTTPException(status_code=404, detail=f"没有这个 run：{run_id}")

    try:
        after = int(last_event_id or request.headers.get("last-event-id") or 0)
    except ValueError:
        after = 0

    return StreamingResponse(
        _stream(run_id, after, follow, debug),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 反代别缓冲，否则 SSE 会攒一批才发
        },
    )


# --------------------------------------------------------------------------- #
# 静态页面
# --------------------------------------------------------------------------- #
@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
