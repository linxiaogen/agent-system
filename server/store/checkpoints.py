"""M1：checkpointer 持久化（LangGraph 的状态真相）。

DESIGN.md §4 的两层持久化里，这一层是**图状态的真相**：每个 super-step 结束
LangGraph 都会把 State 快照写进 SQLite，按 ``thread_id`` 组织。所以：

- ``thread_id`` 就用 ``run_id``（§12 第 3 条坑：别再维护第二套 ID 映射）；
- 进程被杀掉，重启后只给 ``thread_id`` 就能接着跑（``astream(None, config)``）。

**恢复前必须先拿到 workspace**：工具是闭包，``root`` 在构建时就注入了，
而建图之前得知道把哪些工具绑进去。所以这里从 checkpoint 的
``channel_values`` 里把 ``workspace`` 读出来，再建图。
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

#: 默认库文件。两套数据（快照 + 事件日志）都放 ``data/``，见 DESIGN.md §10。
#: 容器里用 ``AGENT_DB_PATH`` 指到挂载卷上（Dockerfile 一直设着它，之前没人读）。
DEFAULT_DB = Path(os.getenv("AGENT_DB_PATH", "data/agent.db"))


@asynccontextmanager
async def open_checkpointer(
    path: str | Path = DEFAULT_DB,
) -> AsyncIterator[AsyncSqliteSaver]:
    """打开一个 SQLite checkpointer，退出时自动关连接。"""
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as saver:
        yield saver


def thread_config(run_id: str) -> dict[str, Any]:
    """``thread_id`` 就是 ``run_id``：一个 run 一条线，不做映射。"""
    return {"configurable": {"thread_id": run_id}}


async def read_state(
    saver: AsyncSqliteSaver,
    run_id: str,
    checkpoint_id: str | None = None,
) -> dict[str, Any] | None:
    """读某个 thread 快照的 channel 值。

    ``checkpoint_id`` 为空时读最新快照（恢复用）；给定时读指定快照（时间旅行用）。
    没有这个 thread 时返回 ``None``。进程在最开始就死掉的情况下，
    最新快照可能还是初始输入（只有 ``__start__``），此时 ``workspace`` 缺失，
    调用方应当把它当成「不可恢复」处理。
    """
    config = thread_config(run_id)
    if checkpoint_id:
        config["configurable"]["checkpoint_id"] = checkpoint_id
    tup = await saver.aget_tuple(config)
    if tup is None:
        return None
    return dict(tup.checkpoint.get("channel_values") or {})


async def list_history(saver: AsyncSqliteSaver, run_id: str) -> list[dict[str, Any]]:
    """列出该 thread 的所有快照，**旧 → 新**，``index`` 就是「第几步」。

    M5 的时间旅行靠它：先看历史，再挑一个 ``checkpoint_id`` 回去重跑。
    不需要建图，所以列历史不需要模型、也不需要 API key。
    """
    items: list[dict[str, Any]] = []
    async for tup in saver.alist(thread_config(run_id)):
        checkpoint = tup.checkpoint or {}
        metadata = tup.metadata or {}
        values = checkpoint.get("channel_values") or {}
        configurable = (tup.config or {}).get("configurable", {})
        items.append(
            {
                "checkpoint_id": configurable.get("checkpoint_id"),
                "step": metadata.get("step"),
                "source": metadata.get("source"),
                "ts": checkpoint.get("ts"),
                "messages": len(values.get("messages") or []),
                "results": len(values.get("findings") or values.get("results") or []),
            }
        )

    items.reverse()  # alist 是最新在前，这里翻成「按时间推进」
    for index, item in enumerate(items):
        item["index"] = index
    return items
