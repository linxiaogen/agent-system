"""每次 run 结束后记一行上下文水位，用来看趋势。

为什么单独记：日志里有完整的 context.selected，但那是给排查用的、量很大。
这里只抽几个数（峰值、是否压缩、折叠了几轮），一个 run 一行，方便回看
"预算调了之后到底省没省"。

    python -m evals.context_stats              # 看最近 20 次
    python -m evals.context_stats --all --backfill   # 把已有日志补进来
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_STATS = Path("data/context-stats.jsonl")


def stats_path(log_path: Path | None = None) -> Path:
    override = os.getenv("AGENT_CONTEXT_STATS")
    if override:
        return Path(override)
    if log_path is not None:
        return log_path.parent.parent / "context-stats.jsonl"
    if os.getenv("AGENT_LOG_DIR"):
        return Path(os.environ["AGENT_LOG_DIR"]).parent / "context-stats.jsonl"
    return DEFAULT_STATS


def _usage(events: list[dict[str, Any]]) -> tuple[int, bool]:
    # 追问和恢复分别计费，只合计分段回执。选题、审批可以在第一次模型调用前暂停。
    tokens = 0
    complete = True
    model_activity = False
    for event in events:
        kind = event.get("type")
        data = event.get("data")
        if kind in {"llm.request", "llm.response"}:
            model_activity = True
        if kind == "context.selected" and isinstance(data, dict) and data.get("fits") is not False:
            model_activity = True
        if kind not in {"run.paused", "run.finished"}:
            continue
        data = data if isinstance(data, dict) else {}
        usage = data.get("usage")
        n = usage.get("total_tokens") if isinstance(usage, dict) else None
        if type(n) is int and n >= 0:
            tokens += n
            if n == 0 and (model_activity or kind != "run.paused"):
                complete = False
        else:
            complete = False
        if data.get("usage_complete") is False:
            complete = False
        model_activity = False
    return tokens, complete and not model_activity


def measure(events: list[dict[str, Any]], run_id: str) -> dict[str, Any] | None:
    """从事件里抽出一行统计。没有 context.selected 就返回 None（老日志）。"""
    selections = [e["data"] for e in events if e.get("type") == "context.selected"
                  and isinstance(e.get("data"), dict) and e["data"].get("fits") is not False]
    if not selections:
        return None
    started = next((e.get("data") or {} for e in events if e.get("type") == "run.started"), {})
    tokens, complete = _usage(events)
    # 用 run 自己的时间，而不是记录时间：补录历史日志时才不会全挤在同一秒
    stamps = [e.get("ts") for e in events if isinstance(e.get("ts"), str)]
    return {
        "run_id": run_id,
        "ts": stamps[-1] if stamps else datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "mode": started.get("mode") or "run",
        "model": started.get("model"),
        "steps": len(selections),
        "peak_before": max(int(s.get("estimate_before") or 0) for s in selections),
        "peak_after": max(int(s.get("estimate_after") or 0) for s in selections),
        "limit": int(selections[-1].get("limit") or 0),
        "compacted": sum(1 for s in selections if s.get("compact")),
        "folded": max(int(s.get("folded") or 0) for s in selections),
        "tokens": tokens,
        "usage_complete": complete,
    }


def record(log_path: Path, run_id: str, *, output: Path | None = None) -> dict[str, Any] | None:
    """给一个 run 追加一行统计。同 run 多次结束（接着聊）时，读的时候取最后一行。"""
    events = []
    try:
        with Path(log_path).open(encoding="utf-8", errors="replace") as log:
            for line in log:
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("type") in {"llm.request", "llm.response"}:
                    # 仅保留调用标记，避免累计整段请求和回复正文。
                    events.append({"type": event["type"], "ts": event.get("ts")})
                elif event.get("type") in {
                    "run.started", "context.selected", "run.paused", "run.finished",
                }:
                    events.append(event)
    except OSError:
        return None

    row = measure(events, run_id)
    if row is None:
        return None
    target = output or stats_path(Path(log_path))
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def load(path: Path | None = None) -> list[dict[str, Any]]:
    """读统计，每个 run 只保留最后一行。"""
    file = path or stats_path()
    if not file.exists():
        return []
    latest: dict[str, dict[str, Any]] = {}
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("run_id"):
            latest[row["run_id"]] = row
    return sorted(latest.values(), key=lambda row: row.get("ts") or "")


def summarise(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "还没有记录。跑一次任务，或 `--backfill` 把已有日志补进来。"

    lines = [f"{'时间':<17} {'模式':<8} {'步数':>4} {'峰值发出':>9} {'预算':>9} {'压缩':>5} {'折叠':>4} {'累计 token':>12}"]
    for row in rows:
        usage = str(row.get("tokens", 0)) + ("（不完整）" if row.get("usage_complete") is False else "")
        lines.append(
            f"{str(row.get('ts', ''))[:16]:<17} {str(row.get('mode', ''))[:8]:<8} "
            f"{row.get('steps', 0):>4} {row.get('peak_after', 0):>9} {row.get('limit', 0):>9} "
            f"{row.get('compacted', 0):>5} {row.get('folded', 0):>4} {usage:>12}"
        )
    peaks = [row["peak_after"] for row in rows if row.get("peak_after")]
    compacted = sum(1 for row in rows if row.get("compacted"))
    lines.append("")
    lines.append(
        f"共 {len(rows)} 次：中位峰值 {int(statistics.median(peaks)) if peaks else 0} token，"
        f"压缩过的 {compacted} 次（{compacted * 100 // max(1, len(rows))}%），"
        f"最高 {max(peaks) if peaks else 0}"
    )
    return "\n".join(lines)


def backfill(log_dir: Path, *, output: Path | None = None) -> int:
    """把目录里已有的日志都量一遍（幂等：读的时候按 run_id 取最后一行）。"""
    count = 0
    for path in sorted(log_dir.glob("*.jsonl")):
        if record(path, path.stem, output=output):
            count += 1
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="上下文水位趋势")
    parser.add_argument("--stats", default=None, help="统计文件（默认 data/context-stats.jsonl）")
    parser.add_argument("--log-dir", default=os.getenv("AGENT_LOG_DIR") or "data/logs", help="日志目录（backfill 用）")
    parser.add_argument("--backfill", action="store_true", help="把日志目录里已有的 run 都补进来")
    parser.add_argument("--all", action="store_true", help="显示全部，而不是最近 20 次")
    args = parser.parse_args(argv)

    path = Path(args.stats) if args.stats else stats_path(Path(args.log_dir) / "run.jsonl")
    if args.backfill:
        added = backfill(Path(args.log_dir), output=path)
        print(f"补录 {added} 次")
    rows = load(path)
    print(summarise(rows if args.all else rows[-20:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
