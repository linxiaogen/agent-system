"""密钥脱敏：agent 可能读到 .env，而 llm.request 会记录完整 prompt。

脱敏放在 EventBus.emit 里，所有 sink（JSONL / 终端 / Web）一起受益。
"""

from __future__ import annotations

import json
from pathlib import Path

from server.events import EventBus, JsonlEventSink, MemorySink, redact, redact_text

FAKE_KEY = "user_abc123def456ghi789jkl012mno345"


def test_exact_key_value_is_redacted(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
    assert redact_text(f"LLM_API_KEY={FAKE_KEY}") == "LLM_API_KEY=***"
    assert FAKE_KEY not in redact_text(f"前面 {FAKE_KEY} 后面")


def test_common_key_shapes_are_redacted(monkeypatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert redact_text("token: sk-abcdefghijklmnop1234") == "token: ***"
    assert redact_text("token: user_abcdefghijklmnopqrstuvwx") == "token: ***"


def test_normal_text_is_untouched(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
    sample = "def add(a, b):\n    return a + b\n"  # 全是普通代码
    assert redact_text(sample) == sample
    assert redact_text("path: server/graph/build.py") == "path: server/graph/build.py"


def test_nested_structures_are_redacted(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
    payload = {
        "messages": [
            {"content": f"读到 .env: LLM_API_KEY={FAKE_KEY}"},
            {"content": ["sk-abcdefghijklmnop1234", 42]},
        ],
        "count": 2,
    }
    cleaned = redact(payload)
    dumped = json.dumps(cleaned, ensure_ascii=False)
    assert FAKE_KEY not in dumped
    assert "sk-abcdefghijklmnop1234" not in dumped
    assert cleaned["count"] == 2, "非字符串字段不能被改坏"


def test_event_bus_redacts_before_sinks(monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
    sink = MemorySink()
    bus = EventBus("run-redact", [sink])

    bus.emit("llm.request", step=1, messages=[{"content": f"key={FAKE_KEY}"}])

    assert sink.events[0].data["messages"][0]["content"] == "key=***"
    assert sink.events[0].data["step"] == 1


def test_jsonl_sink_never_writes_the_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", FAKE_KEY)
    path = tmp_path / "logs" / "run.jsonl"
    sink = JsonlEventSink(path)
    bus = EventBus("run-jsonl", [sink])

    bus.emit("llm.request", messages=[{"content": f"key={FAKE_KEY}"}])
    sink.close()

    text = path.read_text(encoding="utf-8")
    assert FAKE_KEY not in text
    assert "***" in text
