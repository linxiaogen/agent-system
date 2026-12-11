"""Project only the first answer and its preceding, same-run receipts for blind scoring."""
from datetime import datetime
import re

STATES = {"passed": "通过", "failed": "失败", "skipped": "跳过", "not_collected": "未收集到", "error": "执行错误"}


def answer_record(events, run_id, question, running):
    rows = []
    for row in events:
        if row["run_id"] != run_id:
            continue
        rows.append(row)
        if row["type"] in {"run.finished", "run.paused", "run.failed"}:
            break
    last = rows[-1] if rows else {}
    done = last.get("type") == "run.finished"
    status = "running" if running else "incomplete"
    empty = {"status": status, "reads": [], "tests": [], "text": "", "depth": "暂无作答"}
    if not done:
        return empty, {}
    answer = next((r for r in reversed(rows) if r["type"] == "run.summary" or
                   (r["type"] == "msg.completed" and not r["data"].get("tool_calls"))), None)
    if any(r["type"] == "budget.exhausted" for r in rows):
        return {**empty, "status": "incomplete"}, {}
    if not answer or not answer["data"].get("text", "").strip():
        return {**empty, "status": "incomplete"}, {}
    reads, tests = [], []
    for row in rows:
        if row["seq"] >= answer["seq"] or row["type"] not in {"tool.result", "worker.tool.result"}:
            continue
        data = row["data"]
        proof = data.get("evidence") or {}
        if (data.get("name") == "read_file" and data.get("ok") and proof.get("kind") in {"source", "test_file"}
                and proof.get("path") in question["files"]):
            reads.append({key: proof[key] for key in ("id", "kind", "path", "start", "end", "excerpt")})
        if (data.get("name") == "run_test" and proof.get("kind") == "test_run"
                and proof.get("node_id", "").split("::")[0] in question["files"]
                and proof.get("status") in STATES):
            # The real argv includes local interpreter / temp paths. Display its meaningful arguments.
            argv = proof.get("command") or []
            tests.append({"node": proof["node_id"], "status": proof["status"], "exit_code": proof.get("exit_code"),
                          "command": "python -m pytest … -- " + proof["node_id"] if "--" in argv else "",
                          "output": data.get("output", "")})
    match = next((test for test in reversed(tests) if test["node"] == question["target"]), None)
    filename = question["target"].split("::")[0]
    depth = "已选择材料"
    if any(r["kind"] == "source" for r in reads):
        depth = "已读源码"
    if any(r["path"] == filename for r in reads):
        depth = "已读测试 · 无目标用例执行回执"
    if match:
        depth = "目标用例 · " + STATES[match["status"]]
    text = answer["data"]["text"]
    verdict = re.sub(r"[*_`]", "", text).strip().splitlines()[-1]
    explicit_pass = bool(re.fullmatch(r"本次验证\s*[：:]\s*(?:已通过|通过|passed)[。.!！]?", verdict.strip(), re.I))
    blind = {"status": "finished", "text": text, "reads": reads, "tests": tests,
             "depth": depth, "passed": bool(match and match["status"] == "passed" and match["exit_code"] == 0),
             "claims_pass": explicit_pass}
    usage = last["data"]
    tokens = (usage.get("usage") or {}).get("total_tokens")
    if usage.get("usage_complete") is False or not tokens:
        tokens = None
    duration = (datetime.fromisoformat(last["ts"]) - datetime.fromisoformat(rows[0]["ts"])).total_seconds()
    return blind, {"run_id": run_id, "calls": sum(r["type"] == "llm.request" for r in rows),
                   "tokens": tokens, "seconds": round(duration, 1)}
