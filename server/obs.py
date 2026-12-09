"""可观测：把每一次 LLM 往返、每一次工具调用落成 JSONL。

设计意图（M0）：不依赖任何框架的 trace 功能，日志是纯本地的。
理由有二：
1. 排查 LLM 程序最需要的就是**完整 prompt + 完整响应 + 完整异常**，JSONL 够用且能 grep。
2. 外部 trace 服务（LangSmith）是外挂，随时可开关；本地日志是底线。

文件：data/logs/<run_id>.jsonl，一行一个事件。
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def new_run_id() -> str:
    """短、可读、可排序的 run id。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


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


class RunLogger:
    """一个 run 一个 JSONL 文件。"""

    def __init__(self, run_id: str, log_dir: str | Path = "data/logs") -> None:
        self.run_id = run_id
        self.dir = Path(log_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{run_id}.jsonl"
        self._fh = open(self.path, "a", encoding="utf-8")

    def log(self, event: str, **data: Any) -> None:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "run_id": self.run_id,
            "event": event,
            **data,
        }
        self._fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:  # noqa: BLE001
            pass


class NullLogger:
    """测试与库使用者用的空实现。"""

    run_id = "-"
    path = Path(os.devnull)
    invoked = 0

    def log(self, event: str, **data: Any) -> None:
        self.invoked += 1

    def close(self) -> None:
        pass
