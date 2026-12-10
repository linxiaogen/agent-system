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

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

#: 默认库文件。两套数据（快照 + 将来的事件库）都放 ``data/``，见 DESIGN.md §10
DEFAULT_DB = Path("data/agent.db")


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


async def read_state(saver: AsyncSqliteSaver, run_id: str) -> dict[str, Any] | None:
    """读某个 thread 最新快照的 channel 值。

    没有这个 thread 时返回 ``None``。进程在最开始就死掉的情况下，
    最新快照可能还是初始输入（只有 ``__start__``），此时 ``workspace`` 缺失，
    调用方应当把它当成「不可恢复」处理。
    """
    tup = await saver.aget_tuple(thread_config(run_id))
    if tup is None:
        return None
    return dict(tup.checkpoint.get("channel_values") or {})
