"""Read-only question against a selected frozen step, independent of the repair graph."""
from __future__ import annotations

from pathlib import Path
from server.events import EventBus, JsonlEventSink
from server.studio.recording import question_directory
from server.studio.rules import Handbook, model_answer


async def ask(path: Path, packet: dict, step: dict, question: str, make_model) -> str:
    revision, source = next(iter(packet["rule_docs"].items()))
    search = Handbook(source).search(question)
    if search["revision"] != revision:
        raise ValueError("此版本的规则原文校验失败")
    query_id = search["query_id"]
    # Pin verification evidence to what the user could see when asking.
    anchor = step.get("anchor_seq", step["seq"])
    metadata = dict(query_id=query_id, version=step["version"], anchor_seq=anchor)
    sink = JsonlEventSink(question_directory(path) / f"{query_id}.jsonl")
    bus = EventBus(path.stem, [sink])
    try:
        bus.log("rules.retrieved", **metadata, search=search)
        model = make_model() if search["hits"] else None
        answer, receipt = await model_answer(search, model)
        bus.log("rules.answered", **metadata, answer=answer, **receipt)
    except Exception:
        bus.log("rules.answered", **metadata, answer={"citations": [], "partial": False},
                error="本次模型问答失败，可以查看已检索的原文后重试。")
    finally:
        sink.close()
    return query_id
