"""Project the append-only log into a small, shareable case. Keep full prompts private."""
from __future__ import annotations

import json
import re
from pathlib import Path
from server.studio.rules import Handbook, fingerprint, grounded_answer


def events(path: Path):
    if path.exists():
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue  # The writer may still be finishing the last line.


def last_capture(path: Path) -> tuple[str | None, bool]:
    source = version = None
    verified = False
    for row in events(path):
        if row["type"] == "workspace.version":
            source = row["data"]["source"]
            version = row["data"]["version"]
            verified = False
        if row["type"] == "verification.finished" and row["data"]["version"] == version:
            verified = True
    return source, verified


def run_handbook(path: Path) -> Handbook | None:
    for row in events(path):
        if row["type"] == "rules.snapshot":
            data = row["data"]
            return Handbook(data["source"]) if fingerprint(data["source"]) == data["revision"] else None
    return None


def question_directory(path: Path) -> Path:
    return path.with_suffix(".questions")


def add_rule_snapshot(result: dict, data: dict):
    if fingerprint(data["source"]) == data["revision"]:
        result.setdefault("rule_docs", {})[data["revision"]] = data["source"]


def merge_questions(result: dict, path: Path):
    # A question has its own single-writer journal, so it can run beside a repair.
    # Preserve the CLI sequence numbers used by checkpoints and SSE clients.
    additions = []
    for journal in question_directory(path).glob("*.jsonl"):
        for row in events(journal):
            data = row["data"]
            if row["type"] == "rules.snapshot":
                add_rule_snapshot(result, data)
                continue
            if row["type"] not in {"rules.retrieved", "rules.answered"} or data["version"] not in result["versions"]:
                continue
            additions.append(dict(seq=data["anchor_seq"], time=row["ts"], kind=row["type"], **data))
            for key in result["usage"]:
                result["usage"][key] += data.get("usage", {}).get(key, 0)
    if not additions:
        return
    # Equal timestamps are ordered by journal and then retrieval before answer.
    result["steps"] = sorted([*result["steps"], *additions], key=lambda s: (
        s["time"], "anchor_seq" in s, s["seq"], s.get("query_id", ""), s["kind"] == "rules.answered"))


def validate_rule_sources(result: dict):
    books = {key: Handbook(source) for key, source in result.get("rule_docs", {}).items()}
    allowed = {}
    for step in result["steps"]:
        if search := step.get("search"):
            book = books.get(search["revision"])
            ids = set()
            for hit in search["hits"]:
                original = book.sections.get(hit["id"]) if book else None
                if original and all(hit.get(key) == original[key] for key in ("start", "end", "quote", "title")):
                    hit["check_id"] = original["check_id"]
                    ids.add(hit["id"])
                else:
                    # Keep the historical location visible without presenting an unverified quote.
                    hit["quote"] = ""
            allowed[search["query_id"]] = ids
        if answer := step.get("answer"):
            if not set(answer["citations"]).issubset(allowed.get(step["query_id"], set())):
                answer["citations"] = []
                step["error"] = "此版本的引用原文不可用。"


def project(path: Path) -> dict:
    result = {"id": path.stem, "model": "", "status": "running", "versions": {},
              "steps": [], "usage": {"input_tokens": 0, "output_tokens": 0}}
    version = None
    context = None
    retrieved = {}
    for row in events(path):
        kind = row["type"]
        data = row["data"]
        payload = {}
        if kind == "run.started":
            result["model"] = data.get("model", "")
            if project_name := data.get("challenge_project"):
                result["challenge"] = {"project": project_name}
        elif kind == "challenge.selected":
            result["challenge"]["problem"] = data["problem"]
        elif kind == "team.worker" and "challenge" in result:
            result["challenge"]["conclusion"] = data.get("text", "")
        elif kind == "approval.requested" and data.get("dispatch"):
            result["dispatch"] = {**data["dispatch"], "status": "pending"}
        elif kind == "approval.resolved" and "dispatch" in result:
            result["dispatch"]["status"] = data["status"]
        elif kind == "memory.loaded":
            result["project_memory"] = {"project": data["project"], "notes": data["notes"]}
            continue
        elif kind == "rules.snapshot":
            add_rule_snapshot(result, data)
            continue
        elif kind == "rules.retrieved":
            payload = {"search": data["search"], "query_id": data["search"]["query_id"]}
            retrieved[payload["query_id"]] = data["search"]
        elif kind == "msg.completed" and not data.get("tool_calls"):
            refs = re.findall(r"【规则:([a-f0-9]{32}):([\d.]+)】", data.get("text", ""))
            for query_id in dict.fromkeys(q for q, _ in refs if q in retrieved):
                ids = [key for q, key in refs if q == query_id]
                answer = grounded_answer(retrieved[query_id], {"citations": ids, "complete": True})
                if version and answer["citations"]:
                    # A single final response can cite more than one tool call.
                    result["steps"].append(dict(seq=row["seq"],
                        time=row["ts"], version=version, kind="rules.answered", query_id=query_id, answer=answer))
            continue
        elif kind == "workspace.version":
            version = data["version"]
            result["versions"][version] = data["source"]
            payload = {"diff": data["diff"], "parent": data["parent"]}
        elif kind == "verification.finished":
            version = data["version"]
            payload = {"checks": data["checks"], "suite": data["suite"]}
        elif kind == "context.selected":
            payload = {key: data[key] for key in ("step", "estimate_before", "estimate_after",
                       "limit", "schema_tokens", "messages", "user_messages", "changes", "fits", "sources")}
        elif kind == "llm.response":
            usage = data.get("usage") or {}
            for key in result["usage"]:
                result["usage"][key] += usage.get(key, 0)
            if context is not None:
                context["input_tokens"] = usage.get("input_tokens")
                context["output_tokens"] = usage.get("output_tokens")
            continue
        elif kind in ("tool.result", "worker.tool.result"):
            payload = {"tool": data.get("name"), "ok": data.get("ok"), "duration_ms": data.get("duration_ms")}
        elif kind == "ask.requested":
            result["question"] = data.get("question")
        elif kind in ("run.finished", "run.failed", "run.paused"):
            result["status"] = kind.split(".")[1]
            if kind == "run.failed":
                result["error"] = "运行中断，请到运行历史查看失败步骤。"
        elif kind in ("run.continued", "run.resumed"):
            retrieved.clear()
            result["status"] = "running"
            result.pop("question", None)
        else:
            continue
        if version:
            result["steps"].append({"seq": row["seq"], "kind": kind, "version": version,
                                    "time": row["ts"], **payload})
            if kind == "context.selected":
                context = result["steps"][-1]
    merge_questions(result, path)
    validate_rule_sources(result)
    return result
