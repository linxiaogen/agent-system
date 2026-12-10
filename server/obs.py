"""序列化辅助：把 LangChain 对象转成能进日志/事件的普通结构。

事件流本身在 ``server/events.py``，这里只留「怎么安全地 dump 一条消息」。
抽出来是因为图和工具都会用到，而且日志绝不能因为序列化失败就炸掉整条流。
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

#: run_id 会直接变成文件名（data/logs/<run_id>.jsonl、data/weblogs/<run_id>.out），
#: 所以必须是白名单字符。允许 "." 是为了兼容历史 id，但显式禁掉 ".."。
_RUN_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def new_run_id() -> str:
    """短、可读、可排序的 run id。它同时用作 LangGraph 的 ``thread_id``。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def is_valid_run_id(run_id: str | None) -> bool:
    """run_id 是否安全可用作文件名。

    真机上出过事故：``POST /api/runs/{run_id}/resume`` 的 run_id 直接来自 URL，
    Windows 上 ``%5C``（反斜杠）能过路由匹配，于是
    ``data/weblogs/..\\..\\.tmp\\x.out`` 可以写到工作目录之外。这里做白名单校验。
    """
    if not run_id or ".." in run_id:
        return False
    return bool(_RUN_ID_RE.fullmatch(run_id))


def dump_message(message: Any) -> dict:
    """把 LangChain 消息转成可 JSON 化的 dict，失败时降级为字符串。"""
    try:
        data = message.model_dump(exclude_none=True)
    except Exception:  # noqa: BLE001 - 兜底，日志绝不能因为序列化炸掉
        return {"type": type(message).__name__, "repr": repr(message)}
    data.setdefault("_type", type(message).__name__)
    return data


def dump_messages(messages: list[Any]) -> list[dict]:
    return [dump_message(m) for m in messages]


class NullLogger:
    """测试与库使用者用的空实现：接口和 ``EventBus`` 一致（``.log``）。"""

    run_id = "-"
    path = Path(os.devnull)
    invoked = 0

    def log(self, event: str, **data: Any) -> None:
        self.invoked += 1

    def emit(self, event: str, **data: Any) -> None:
        self.invoked += 1

    def close(self) -> None:
        pass
