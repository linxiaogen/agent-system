"""Private, read-only projection of the inputs recorded at model invocation."""

from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from server.events import redact
from server.obs import is_valid_run_id
from server.web import auth, runs

router = APIRouter(prefix="/api/runs", dependencies=[Depends(auth.require)])


def _selection(request, rows_by_seq, mode):
    data = request["data"]
    ref = data.get("context_seq")
    if ref is None and mode == "run" and data.get("worker") is None:
        # Older single-agent runs logged these two events consecutively at the same step.
        ref = request["seq"] - 1
    row = rows_by_seq.get(ref) if type(ref) is int and ref < request["seq"] else None
    if not row or row["type"] != "context.selected":
        return None
    report = row["data"]
    if (report.get("fits") is not True or data.get("step") is None
            or report.get("step") != data["step"]):
        return None
    return report


def _worker_scope(data, dispatch):
    worker, round_no = data.get("worker"), data.get("round")
    if type(worker) is not int:
        return None
    if type(round_no) is int:
        return worker, round_no
    # 旧版打砖块派单只有一次分工和一名 worker，且请求和结果都没记轮次。
    if dispatch and worker == 0 and "round" not in data:
        return worker, None
    return None


def _original_outputs(results, request, header):
    """Only match earlier, unique tool receipts in the same execution scope."""
    data, seq = request["data"], request["seq"]
    mode = header.get("mode", "run") if header else None
    dispatch = header.get("breakout_dispatch") is True
    scope = _worker_scope(data, dispatch)
    if mode == "team" and scope is None:
        return {}
    outputs = {}
    for result in results:
        receipt = result["data"]
        if result["seq"] >= seq or not isinstance(receipt.get("output"), str):
            continue
        if mode == "team":
            if result["type"] != "worker.tool.result" or _worker_scope(receipt, dispatch) != scope:
                continue
        elif mode != "run" or result["type"] != "tool.result":
            continue
        key = (receipt.get("call_id"), receipt.get("name"))
        if all(isinstance(part, str) for part in key):
            outputs[key] = receipt["output"] if key not in outputs else None
    return outputs


def _message_forms(messages, report):
    ids = Counter(m.get("tool_call_id") for m in messages if isinstance(m, dict)
                  and isinstance(m.get("tool_call_id"), str))
    changes = report.get("changes") if report and report.get("messages") == len(messages) else None
    changed = None
    digest = False
    if isinstance(changes, list):
        changed = set()
        for change in changes:
            if isinstance(change, dict) and change.get("tool") == "context_digest":
                digest = True
            elif isinstance(change, dict) and isinstance(change.get("call_id"), str):
                changed.add(change["call_id"])
            else:
                changed = None
                break
    for message in messages:
        if changed is None or not isinstance(message, dict):
            yield "unknown"
        elif digest and message.get("name") == "context_digest":
            yield "digest"
        elif not changed or (message.get("type") or message.get("role")) != "tool":
            yield "original"
        else:
            call_id = message.get("tool_call_id")
            if not isinstance(call_id, str) or ids[call_id] != 1:
                yield "unknown"
            else:
                yield "compressed" if call_id in changed else "original"


def _message_rows(messages, report, outputs):
    # Artifacts and response_metadata are local bookkeeping. Only show the message
    # content and tool calls as model input, with any recorded path as provenance.
    calls_by_id = {}
    result = []
    for message, form in zip(messages, _message_forms(messages, report)):
        if not isinstance(message, dict):
            result.append({"role": "unknown", "content": message, "form": "unknown"})
            continue
        role = message.get("type") or message.get("role") or "unknown"
        name = message.get("name")
        call_id = message.get("tool_call_id")
        item = {"role": role, "name": name, "content": message.get("content"), "form": form}
        if role in ("ai", "assistant"):
            calls = message.get("tool_calls")
            if isinstance(calls, list):
                item["tool_calls"] = []
                for call in calls:
                    if not isinstance(call, dict):
                        continue
                    item["tool_calls"].append({k: call[k] for k in ("id", "name", "args") if k in call})
                    key = call.get("id")
                    if isinstance(key, str):
                        calls_by_id[key] = call if key not in calls_by_id else None
        if role == "tool":
            item["call_id"] = call_id
            artifact = message.get("artifact")
            call = calls_by_id.get(call_id) if isinstance(call_id, str) else None
            if not name and call:
                item["name"] = call.get("name")
            if isinstance(artifact, dict) and isinstance(artifact.get("path"), str):
                item["path"] = artifact["path"]
            elif call and call.get("name") == "read_file" and isinstance(call.get("args"), dict):
                item["path"] = call["args"].get("path")
            if item["form"] == "compressed" and isinstance(item["name"], str):
                original = outputs.get((call_id, item["name"]))
                if original is not None:
                    item["original_output"] = original
        result.append(item)
    return result


def project(events, selected_seq: int | None = None) -> dict[str, Any]:
    selections = {}
    calls = []
    user_requests = []
    results = []
    header = {}
    target_header = {}
    target = None
    for row in events:
        seq, kind, data = row.get("seq"), row.get("type"), row.get("data")
        if type(seq) is not int or not isinstance(data, dict):
            continue
        if kind == "run.started":
            header = data
        if kind in ("run.started", "run.continued"):
            text = data.get("task" if kind == "run.started" else "text")
            if isinstance(text, str):
                user_requests.append({"seq": seq, "text": text})
        if kind == "context.selected":
            selections[seq] = row
        if kind in ("tool.result", "worker.tool.result"):
            results.append(row)
        if kind == "llm.request":
            mode = header.get("mode", "run") if header else None
            report = _selection(row, selections, mode)
            messages = data.get("messages")
            calls.append({
                "seq": seq, "step": data.get("step"), "worker": data.get("worker"),
                "round": data.get("round"), "mode": mode,
                "has_compressed": bool(report and report.get("changes") and isinstance(messages, list)
                                       and any(f in {"compressed", "digest"}
                                               for f in _message_forms(messages, report))),
            })
            if selected_seq is None or selected_seq == seq:
                target = row
                target_header = header
    if selected_seq is not None and target is None:
        raise HTTPException(404, "没有这次模型请求")
    selected = None
    if target:
        messages = target["data"].get("messages")
        mode = target_header.get("mode", "run") if target_header else None
        report = _selection(target, selections, mode)
        files = target_header.get("selected_files")
        selected = {
            "seq": target["seq"],
            "messages": _message_rows(messages, report, _original_outputs(results, target, target_header))
            if isinstance(messages, list) else None,
            "requests": [r for r in user_requests if r["seq"] < target["seq"]],
            "selected_files": [path for path in files if isinstance(path, str)] if isinstance(files, list) else [],
            "selection": {k: report[k] for k in ("estimate_before", "estimate_after", "limit")
                          if k in report} if report else None,
        }
    model = target["data"].get("model") if target else None
    return {"model": model or target_header.get("model"), "calls": calls, "selected": selected}


@router.get("/{run_id}/context")
def inspect_context(run_id: str, response: Response, seq: int | None = Query(None, gt=0)):
    if not is_valid_run_id(run_id) or runs.event_path(run_id).with_suffix(".blind").exists() or not runs.event_path(run_id).is_file():
        raise HTTPException(404, "没有这个运行")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    return redact(project(runs.read_events(run_id), seq))
