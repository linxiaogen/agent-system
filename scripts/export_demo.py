"""把几次真实 run 导出成静态演示数据（web/public/demo.json）。

GitHub Pages 上跑不了后端，所以前端在拿不到 ``/api`` 时会退回这份录像：
run 列表 + 每个 run 的事件流。界面因此能完整回放——只是不能发起新任务。

**导出前会脱敏**：
- 丢掉 ``llm.request`` / ``llm.response``（整段 prompt，最大也最不该公开）
- 把本机绝对路径换成 ``<workspace>``
- 顺手丢掉 ``data/weblogs`` 之类的实现细节

用法：``python -m scripts.export_demo``
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

LOG_DIR = Path("data/logs")
OUT = Path("web/public/demo.json")

#: 挑哪些 run 进演示。要能覆盖各种形态，其中「脚本统计文件数」那条最能体现
#: 它会自己发现环境限制（Windows 没有 find/wc）、换手段、最后清理临时文件。
WANTED = [
    ("20261210-142356-a9ab15", "脚本统计工作区文件数：换手段 + 清理临时文件"),
    ("20261210-142214-1e375c", "team：两个 worker 分区清点目录"),
    ("20261210-113543-108469", "写文件并给出 diff"),
    ("20261210-114026-ee6085", "team：派活 → worker 调研 → 评审"),
    ("20261210-122026-733b96", "fanout：拆成 2 路并发评审"),
    ("20261210-123841-35531c", "危险命令停在审批"),
    ("20261210-112502-1f0fec", "最短的一条 run"),
]

#: 不导出的调试事件：里有完整 prompt，既大又不该公开
SKIP = {"llm.request", "llm.response", "context.selected", "memory.loaded"}

_LOCAL_PATH = re.compile(r"[A-Za-z]:\\[^\s\"']+|/app/work")


def scrub(value):
    if isinstance(value, str):
        return _LOCAL_PATH.sub("<workspace>", value)
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, dict):
        return {key: scrub(item) for key, item in value.items()}
    return value


def summarise(events: list[dict]) -> dict:
    started = next((e for e in events if e.get("type") == "run.started"), {})
    data = started.get("data") or {}
    last = events[-1].get("type") if events else None
    status = {
        "run.finished": "finished",
        "run.failed": "failed",
        "run.paused": "waiting",
    }.get(str(last), "running")
    return {
        "run_id": events[0].get("run_id") if events else "?",
        "mode": data.get("mode") or "run",
        "task": data.get("task"),
        "model": data.get("model"),
        "workspace": "<workspace>",
        "events": len(events),
        "status": status,
        "updated_at": events[-1].get("ts") if events else None,
    }


def main() -> None:
    runs: list[dict] = []
    events_by_run: dict[str, list[dict]] = {}

    for run_id, label in WANTED:
        path = LOG_DIR / f"{run_id}.jsonl"
        if not path.exists():
            print(f"跳过 {run_id}（{label}）：日志不存在")
            continue

        events = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get("type") in SKIP:
                continue
            events.append(scrub(event))

        if not events:
            continue

        summary = summarise(events)
        summary["label"] = label
        runs.append(summary)
        events_by_run[str(summary["run_id"])] = events
        print(f"{label}: {len(events)} 条事件")

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "静态演示：这些是真实运行录下来的事件，页面不能发起新任务。",
        "runs": runs,
        "events": events_by_run,
    }

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(f"\n写出 {OUT}（{OUT.stat().st_size // 1024} KB，{len(runs)} 条 run）")


if __name__ == "__main__":
    main()
