"""只读的 run 读取层：Web 用它，测试也用它。

刻意**不 import FastAPI**：这段逻辑（扫日志、读事件、算摘要）可以被直接单测，
不用起服务器。

数据来源只有一个：``data/logs/<run_id>.jsonl``。事件是 CLI 写出去的，这里只读，
不产生任何副作用——符合「Web 首版只读」的定位。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterator

#: 大文件只读尾部这么多字节来判断状态，避免为了列个表把几十 MB 的 prompt 全读进来
_TAIL_BYTES = 64 * 1024


def log_dir() -> Path:
    return Path(os.getenv("AGENT_LOG_DIR", "data/logs"))


def db_path() -> Path:
    return Path(os.getenv("AGENT_DB_PATH", "data/agent.db"))


def event_path(run_id: str) -> Path:
    return log_dir() / f"{run_id}.jsonl"


def _loads(line: str) -> dict[str, Any] | None:
    line = line.strip()
    if not line:
        return None
    try:
        data = json.loads(line)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def first_event(path: Path) -> dict[str, Any] | None:
    """只读第一行：``run.started`` 里有 mode / task / model。"""
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                event = _loads(line)
                if event is not None:
                    return event
    except OSError:
        return None
    return None


def tail_events(path: Path, max_bytes: int = _TAIL_BYTES) -> list[dict[str, Any]]:
    """读文件尾部的若干事件，用来判断「跑完没 / 在不在等人」。"""
    try:
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > max_bytes:
                handle.seek(size - max_bytes)
                handle.readline()  # 丢掉可能被截断的半行
            raw = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    events = [_loads(line) for line in raw.splitlines()]
    return [event for event in events if event is not None]


_STATUS_BY_LAST = {
    "run.finished": "finished",
    "run.failed": "failed",
    "run.paused": "waiting",
    "approval.requested": "waiting",
    "ask.requested": "waiting",
}


def summarise(path: Path) -> dict[str, Any]:
    """一个 run 的摘要：列表页需要的信息，一次 I/O 就够。"""
    started = (first_event(path) or {}).get("data") or {}
    tail = tail_events(path)
    last = tail[-1] if tail else None

    status = "unknown"
    if last:
        status = _STATUS_BY_LAST.get(str(last.get("type")), "running")

    return {
        "run_id": path.stem,
        "mode": started.get("mode", "run"),
        "task": started.get("task"),
        "model": started.get("model"),
        "workspace": started.get("workspace"),
        # seq 是连续的，所以最后一条的 seq 就等于事件总数
        "events": int(last.get("seq") or 0) if last else 0,
        "status": status,
        "updated_at": (last or {}).get("ts"),
    }


def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    """最近的 run 排前面。"""
    paths = sorted(
        log_dir().glob("*.jsonl"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return [summarise(path) for path in paths[:limit]]


def read_events_from(run_id: str, offset: int = 0) -> tuple[list[dict[str, Any]], int]:
    """从字节偏移读**新增**的完整事件，返回 ``(事件列表, 新偏移)``。

    SSE 增量推送靠它：每轮只读文件尾部新追加的字节，而不是每次重扫整个文件。
    只消费以换行结尾的完整行——正在写的那半行留到下一轮。
    """
    path = event_path(run_id)
    if not path.exists():
        return [], offset

    try:
        with path.open("rb") as handle:
            handle.seek(offset)
            raw = handle.read()
    except OSError:
        return [], offset

    cut = raw.rfind(b"\n")
    if cut == -1:
        return [], offset

    chunk = raw[: cut + 1]
    text = chunk.decode("utf-8", errors="replace")
    events = [_loads(line) for line in text.splitlines()]
    return [event for event in events if event is not None], offset + len(chunk)


def read_events(run_id: str, after: int = 0) -> Iterator[dict[str, Any]]:
    """按 ``seq`` 顺序产出事件，跳过 ``seq <= after``（断线续传用）。"""
    events, _ = read_events_from(run_id, 0)
    for event in events:
        if int(event.get("seq") or 0) <= after:
            continue
        yield event
