"""上下文水位统计：一个 run 一行，用来回看预算调了之后省没省。"""

from __future__ import annotations

import json
from pathlib import Path

from evals.context_stats import backfill, load, measure, record, summarise


def _log(tmp_path: Path, *, compact: bool = False, peak: int = 3000) -> Path:
    def event(seq, type_, data):
        return {"run_id": "r1", "seq": seq, "ts": f"2026-01-01T00:00:0{seq}+00:00",
                "type": type_, "data": data}

    rows = [
        event(1, "run.started", {"mode": "run", "model": "m", "task": "t"}),
        event(2, "context.selected", {"step": 1, "estimate_before": peak, "estimate_after": peak,
                                      "limit": 520192, "compact": compact,
                                      "folded": 3 if compact else 0}),
        event(3, "context.selected", {"step": 2, "estimate_before": peak // 2,
                                      "estimate_after": peak // 2, "limit": 520192,
                                      "compact": False, "folded": 0}),
        event(4, "run.finished", {"usage": {"total_tokens": 1234}}),
    ]
    path = tmp_path / "r1.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def test_measure_picks_the_peak(tmp_path: Path) -> None:
    import json as _json

    log = _log(tmp_path, peak=9000)  # 写到 tmp_path，别落到仓库根
    rows = [_json.loads(line) for line in log.read_text().splitlines()]
    row = measure(rows, "r1")

    assert row is not None
    assert row["steps"] == 2
    assert row["peak_before"] == 9000
    assert row["peak_after"] == 9000
    assert row["tokens"] == 1234
    assert row["compacted"] == 0


def test_measure_without_selection_returns_none() -> None:
    rows = [{"run_id": "r1", "type": "run.started", "data": {}}]

    assert measure(rows, "r1") is None


def test_record_dedupes_to_latest_line(tmp_path: Path, monkeypatch) -> None:
    """接着聊会在同一个 run 里再结束一次，趋势里只该算最后那条。"""
    stats = tmp_path / "stats.jsonl"
    monkeypatch.setenv("AGENT_CONTEXT_STATS", str(stats))
    log = _log(tmp_path)

    record(log, "r1")
    record(log, "r1")

    assert len(load(stats)) == 1


def test_summarise_reports_median_and_rate(tmp_path: Path) -> None:
    stats = tmp_path / "stats.jsonl"
    monkeypatch_rows = [
        {"run_id": "a", "ts": "2026-01-01T00:00:01+00:00", "mode": "run", "steps": 2,
         "peak_after": 1000, "limit": 100000, "compacted": 0, "folded": 0},
        {"run_id": "b", "ts": "2026-01-01T00:00:02+00:00", "mode": "run", "steps": 3,
         "peak_after": 3000, "limit": 100000, "compacted": 1, "folded": 4},
    ]
    stats.write_text("\n".join(json.dumps(r) for r in monkeypatch_rows) + "\n", encoding="utf-8")

    text = summarise(load(stats))

    assert "中位峰值 2000" in text
    assert "压缩过的 1 次" in text


def test_backfill_walks_the_log_dir(tmp_path: Path, monkeypatch) -> None:
    stats = tmp_path / "stats.jsonl"
    monkeypatch.setenv("AGENT_CONTEXT_STATS", str(stats))
    _log(tmp_path, peak=5000, compact=True)

    assert backfill(tmp_path) == 1
    assert load(stats)[0]["peak_before"] == 5000
