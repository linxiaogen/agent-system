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

from server.obs import is_valid_run_id

#: 大文件只读尾部这么多字节来判断状态，避免为了列个表把几十 MB 的 prompt 全读进来
_TAIL_BYTES = 64 * 1024


def log_dir() -> Path:
    return Path(os.getenv("AGENT_LOG_DIR", "data/logs"))


def db_path() -> Path:
    return Path(os.getenv("AGENT_DB_PATH", "data/agent.db"))


def event_path(run_id: str) -> Path:
    # run_id 会拼进文件路径，先过白名单（详见 server.obs.is_valid_run_id）
    if not is_valid_run_id(run_id):
        raise ValueError(f"非法 run_id：{run_id!r}")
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


def _normalise(event: dict[str, Any], index: int) -> dict[str, Any]:
    """把老格式的日志行补成现在的事件结构。

    M0 早期的 JSONL 是扁平的 ``{"ts", "run_id", "event", "task", ...}``，
    没有 ``seq`` / ``type`` / ``data``。升级后这些历史 run 会退化成「0 事件、
    无任务描述」。这里按行号补一个 seq，让老日志也能正常回放。
    """
    if "type" in event:
        return event
    legacy_type = event.get("event")
    if not legacy_type:
        return event
    data = {
        key: value
        for key, value in event.items()
        if key not in {"ts", "run_id", "event", "seq"}
    }
    return {
        "run_id": event.get("run_id"),
        "seq": int(event.get("seq") or index + 1),
        "ts": event.get("ts"),
        "type": legacy_type,
        "data": data,
    }


def _count_lines(path: Path) -> int:
    """数行数（不解析 JSON）：只给没有 seq 的老日志兜底用。"""
    total = 0
    try:
        with path.open("rb") as handle:
            while True:
                block = handle.read(1 << 20)
                if not block:
                    break
                total += block.count(b"\n")
    except OSError:
        return 0
    return total


def summarise(path: Path) -> dict[str, Any]:
    """一个 run 的摘要：列表页需要的信息，一次 I/O 就够。"""
    first = first_event(path) or {}
    if "type" in first:  # 新格式
        started = first.get("data") or {}
    else:  # 老格式：run.started 的字段散在顶层
        started = {
            key: value
            for key, value in first.items()
            if key not in {"ts", "run_id", "event", "seq"}
        }

    tail = tail_events(path)
    last = tail[-1] if tail else None

    status = "unknown"
    if last:
        kind = str(last.get("type") or last.get("event"))
        status = _STATUS_BY_LAST.get(kind, "running")

    return {
        "run_id": path.stem,
        "mode": started.get("mode", "run"),
        "task": started.get("task"),
        "model": started.get("model"),
        **({"has_workspace_files": True} if started.get("selected_files") else {}),
        **({"studio_session": True} if Path(started.get("workspace") or ".").parent.name == ".studio-work" else {}),
        **({"has_workspace_files": True, "private_materials": True} if path.with_suffix(".private").is_file() else {}),
        "workspace": started.get("workspace"),
        # 新格式 seq 连续，最后一条就是总数；老格式没有 seq，数行数兜底
        "events": int(last.get("seq") or 0) if (last and last.get("seq")) else _count_lines(path),
        "status": status,
        "updated_at": (last or {}).get("ts"),
    }


def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    """最近的 run 排前面。"""
    paths = sorted(
        (p for p in log_dir().glob("*.jsonl") if not p.with_suffix(".blind").exists()),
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
    normalised = [
        _normalise(event, index)
        for index, event in enumerate(event for event in events if event is not None)
    ]
    return normalised, offset + len(chunk)


def read_events(run_id: str, after: int = 0) -> Iterator[dict[str, Any]]:
    """按 ``seq`` 顺序产出事件，跳过 ``seq <= after``（断线续传用）。"""
    events, _ = read_events_from(run_id, 0)
    for event in events:
        if int(event.get("seq") or 0) <= after:
            continue
        yield event
