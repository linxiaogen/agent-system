"""领域事件协议：UI（CLI，将来的 Web）与 agent 之间唯一的契约。

设计要点（见 DESIGN.md §4 / §6）：

1. **UI 不认框架类型**。CLI 和 Web 都只消费 ``Event``，LangGraph 的流形状只在
   ``server/stream/translate.py`` 里出现。
2. **``seq`` 在单个 run 内单调递增**：SSE 的 ``Last-Event-ID`` 断线补发、事件回放
   都靠它，光有时间戳不够（同毫秒内的顺序不确定）。
3. **一个 run 一条事件流**：JSONL 落盘是为了能 grep，内存 sink 是为了测试，
   两者实现同一个 ``EventSink`` 协议。
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from server.privacy import mask_config

#: 兜底用的密钥形态。第一道防线是「精确匹配 LLM_API_KEY 的值」，
#: 这条只是防别的 key 混进来（比如 agent 读到 .env 里其他服务的 token）。
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{16,}"),
    re.compile(r"user_[A-Za-z0-9]{20,}"),
)
_REDACTED = "***"


def redact_text(text: str) -> str:
    """把文本里的密钥换成 ``***``。宁可多抹，也不要让 key 落到日志里。"""
    secret = os.getenv("LLM_API_KEY")
    if secret and secret in text:
        text = text.replace(secret, _REDACTED)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(_REDACTED, text)
    return mask_config(text)


def redact(value: Any) -> Any:
    """递归脱敏：事件 data 里可能是任意嵌套的消息/工具入参。"""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {key: redact(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    return value


class Event(BaseModel):
    """一条领域事件。字段与 DESIGN.md §6 一致。"""

    run_id: str
    seq: int
    ts: datetime
    type: str
    data: dict[str, Any] = Field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        """转成可以直接 ``json.dumps`` 的普通 dict。"""
        return {
            "run_id": self.run_id,
            "seq": self.seq,
            "ts": self.ts.isoformat(timespec="milliseconds"),
            "type": self.type,
            "data": self.data,
        }


@runtime_checkable
class EventSink(Protocol):
    """事件的消费者。CLI 渲染器、JSONL 落盘、测试收集器都实现它。"""

    def emit(self, event: Event) -> None: ...


class JsonlEventSink:
    """一个 run 一个 JSONL 文件，一行一个事件。

    用 ``default=str`` 兜底：日志绝不能因为某个字段不可序列化就炸掉整条流。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")

    def emit(self, event: Event) -> None:
        line = json.dumps(event.to_record(), ensure_ascii=False, default=str)
        self._fh.write(line + "\n")
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:  # noqa: BLE001 - 关闭失败不该影响主流程
            pass


class MemorySink:
    """测试用：把事件攒在内存里。"""

    def __init__(self) -> None:
        self.events: list[Event] = []

    def emit(self, event: Event) -> None:
        self.events.append(event)

    @property
    def types(self) -> list[str]:
        return [event.type for event in self.events]

    def of_type(self, type_: str) -> list[Event]:
        return [event for event in self.events if event.type == type_]


class EventBus:
    """给一个 run 发事件：负责 ``seq`` 与时间戳，扇出到所有 sink。

    ``log()`` 是 ``emit()`` 的别名，保留旧名字是为了让节点代码读起来自然
    （``logger.log("llm.request", ...)``）。
    """

    def __init__(self, run_id: str, sinks: list[EventSink] | None = None, *, start_seq: int = 0) -> None:
        self.run_id = run_id
        self._sinks: list[EventSink] = list(sinks or [])
        self._seq = start_seq

    def add_sink(self, sink: EventSink) -> None:
        self._sinks.append(sink)

    def emit(self, type_: str, **data: Any) -> Event:
        self._seq += 1
        event = Event(
            run_id=self.run_id,
            seq=self._seq,
            ts=datetime.now(timezone.utc),
            type=type_,
            # 脱敏在这里做，所有 sink（JSONL / 终端 / Web）一起受益：
            # agent 可能读到 .env，而 llm.request 会记完整 prompt。
            data=redact(data),
        )
        for sink in self._sinks:
            sink.emit(event)
        return event

    def log(self, type_: str, **data: Any) -> Event:
        """``emit`` 的别名，供图节点使用。"""
        return self.emit(type_, **data)
