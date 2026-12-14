"""上下文水位统计：一个 run 一行，用来回看预算调了之后省没省。"""

from __future__ import annotations

import json
from pathlib import Path

from evals.context_stats import backfill, load, main, measure, record, summarise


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


async def test_chat_counts_both_turns_once_in_live_and_backfilled_stats(tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage
    from cli import main as cli
    from tests.test_graph import ScriptedModel

    logs, stats = tmp_path / "logs", tmp_path / "stats.jsonl"
    monkeypatch.setattr(cli, "LOG_DIR", logs)
    monkeypatch.setenv("AGENT_CONTEXT_STATS", str(stats))
    model = ScriptedModel([AIMessage("好", usage_metadata={
        "input_tokens": n - 1, "output_tokens": 1, "total_tokens": n,
    }) for n in (11, 22)])
    options = dict(stream=False, db_path=tmp_path / "db")
    run = await cli._run("第一次提问", tmp_path, 8, model, **options)
    await cli._chat(run["run_id"], "继续", model, **options)
    [row] = load()
    assert (row["steps"], row["tokens"]) == (2, 33)
    assert backfill(logs) == 1 and load() == [row]


def test_usage_includes_pause_and_resume_without_counting_rejected_inputs():
    rows = [
        {"type": "context.selected", "data": {"estimate_after": 400, "fits": True}},
        {"type": "run.paused", "data": {"usage": {"total_tokens": 10}}},
        {"type": "run.resumed", "data": {}},
        {"type": "context.selected", "data": {"estimate_after": 500, "fits": True}},
        {"type": "run.finished", "data": {"usage": {"total_tokens": 12}}},
        {"type": "context.selected", "data": {"estimate_after": 8000, "fits": False}},
    ]
    row = measure(rows, "sample")
    assert (row["tokens"], row["steps"], row["peak_after"]) == (22, 2, 500)


def test_pre_model_pauses_cost_zero_but_missing_usage_stays_incomplete(tmp_path):
    log = tmp_path / "dispatch.jsonl"
    stats = tmp_path / "stats.jsonl"
    zero = {"type": "run.paused", "data": {"usage": {"total_tokens": 0}}}
    selected = {"type": "context.selected", "data": {"fits": True}}
    resume = {"type": "run.resumed", "data": {}}
    finish = {"type": "run.finished", "data": {"usage": {"total_tokens": 12441}}}

    def check(prefix, expected):
        rows = [*prefix, resume, selected, finish]
        log.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        row = record(log, "dispatch", output=stats)
        assert row["tokens"] == 12441
        assert row["usage_complete"] is expected
        assert measure(rows, "dispatch")["usage_complete"] is expected
        assert load(stats) == [row]

    check([zero, resume, zero], True)
    check([selected, zero], False)
    check([{"type": "llm.request"}, zero], False)
    check([{"type": "llm.response"}, zero], False)
    check([{"type": "run.paused", "data": {"usage_complete": False, "usage": {"total_tokens": 0}}}], False)
    for invalid in (None, -1, False):
        check([{"type": "run.paused", "data": {"usage": {"total_tokens": invalid}}}], False)
    assert measure([selected, {"type": "run.finished", "data": zero["data"]}], "empty")["usage_complete"] is False
    assert measure([selected, finish, selected], "unfinished")["usage_complete"] is False
    assert measure([selected, finish, zero], "paused")["usage_complete"] is True


def test_stats_cli_backfill_respects_output_path(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGENT_CONTEXT_STATS", raising=False)
    logs = tmp_path / "logs"
    logs.mkdir()
    _log(logs)
    stats = tmp_path / "stats.jsonl"
    assert main(["--log-dir", str(logs), "--stats", str(stats), "--backfill"]) == 0
    assert len(load(stats)) == 1
    assert "1234" in capsys.readouterr().out


def test_documented_window_matches_defaults(monkeypatch):
    from server.graph.model_input import input_limit

    for key in ("AGENT_CONTEXT_WINDOW", "AGENT_CONTEXT_BUDGET", "AGENT_OUTPUT_RESERVE"):
        monkeypatch.delenv(key, raising=False)
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    assert "AGENT_CONTEXT_BUDGET=524288" in (root / ".env.example").read_text(encoding="utf-8")
    assert "524,288" in readme and f"{input_limit():,}" in readme
