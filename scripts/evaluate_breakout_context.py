"""Frozen paired experiment. Prepare offline, then run four independent real sessions."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_core.utils.function_calling import convert_to_openai_tool

from cli.main import make_model
from server.graph.build import build_agent
from server.graph.context import estimate, select_context
from server.graph.state import initial_state
from server.studio import case
from server.tools.fs import build_fs_tools
from server.tools.history import recall_tool_result

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / "evals/breakout_context/case.json"
BROWSER_TEST = ROOT / "web/scripts/check-breakout-controls.mjs"
TRACE_ID = "collision_trace"
TYPES = {"human": HumanMessage, "ai": AIMessage, "tool": ToolMessage}


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_bytes())


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def public_message(message):
    return {key: message[key] for key in ("type", "content", "name", "tool_call_id", "tool_calls")
            if message.get(key) is not None}


def make_trace(source):
    # Drive the original scoring function, logging every frame in a deterministic fixture.
    program = source + """
const s = newGame();
console.log("修复前逐帧采样，坐标为整数像素。");
for (let frame = 1; frame <= 360; frame++) {
  const contact = [43,44].includes(frame) ? 27 : null;
  const before = s.score;
  if (contact !== null) hitBrick(s, contact);
  console.log(JSON.stringify({frame, x: (frame*3)%720, y: (frame*2)%330,
                             contact, before, after: s.score}));
}
"""
    return subprocess.run(["node", "-"], input=program, capture_output=True,
                          encoding="utf-8", check=True).stdout


def check_controls(template, workspace):
    process = subprocess.run(["node", str(BROWSER_TEST), str(template), str(workspace)],
                             capture_output=True, encoding="utf-8", timeout=30)
    if process.returncode:
        raise RuntimeError(process.stderr[-1800:])
    return json.loads(process.stdout)


def verify(template, workspace):
    rules = case.verify((workspace / "game.js").read_text(encoding="utf-8"))
    return rules + check_controls(template, workspace)


def tools_for(template, workspace):
    @tool
    def verify_game() -> str:
        """在当前文件上独立测试计分、重开，以及浏览器键盘、轻点和拖动行为，返回各项观测。"""
        return json.dumps(verify(template, workspace), ensure_ascii=False)

    files = [t for t in build_fs_tools(str(workspace)) if t.name in {"read_file", "edit_file"}]
    return [*files, verify_game, recall_tool_result]


def frozen_messages(directory):
    return [TYPES[m["type"]](**m) for m in load(directory / "history.json")]


def prepare(directory):
    directory.mkdir(parents=True, exist_ok=False)
    template = directory / "frame.html"
    start = directory / "start"
    start.mkdir()
    spec = load(CASE)
    save(directory / "case.json", spec)
    frame = (ROOT / "web/src/studio/game-frame.html").read_text(encoding="utf-8")
    first, last = frame.index('  document.addEventListener("keydown"'), frame.index("  launch.onclick")
    controls = frame[first:last]
    template.write_text(frame[:first] + "/* GAME_CONTROLS */\n" + frame[last:], encoding="utf-8")
    (start / "controls.js").write_text(controls, encoding="utf-8")
    versions = load(ROOT / "web/src/studio/featured.json")["versions"]
    original, repaired = versions.values()
    (start / "game.js").write_text(repaired, encoding="utf-8")
    trace = make_trace(original)
    history = [HumanMessage(content=spec["initial"])]

    def turn(call_id, name, args, output):
        history.append(AIMessage(content="", tool_calls=[{"id": call_id, "name": name, "args": args}]))
        history.append(ToolMessage(content=output, name=name, tool_call_id=call_id))

    turn(TRACE_ID, "verify_game", {}, trace)
    turn("old_source", "read_file", {"path": "game.js"}, original)
    turn("missed_edit", "edit_file", {"path": "game.js", "old_string": "score += ten;", "new_string": ""},
         "ERROR: 没有找到指定的旧文本，文件保持原状。")
    turn("fixed_score", "edit_file", {"path": "game.js", "old_string": original, "new_string": repaired},
         "已更新 game.js")
    turn("latest_source", "read_file", {"path": "game.js"}, repaired)
    turn("rules_check", "verify_game", {}, json.dumps(case.verify(repaired), ensure_ascii=False))
    history.extend([AIMessage(content="计分修复已完成，规则验收已通过。"), HumanMessage(content=spec["followup"])])
    save(directory / "history.json", [public_message(m.model_dump()) for m in history])
    initial = verify(template, start)
    assert {c["id"] for c in initial if not c["ok"]} == {"tap-left", "tap-right"}, initial
    assert {c["id"] for c in case.verify(original) if not c["ok"]} == {"same-brick"}
    # Positive control exercises the independent browser oracle before any paid call.
    reference = directory / "calibration"
    shutil.copytree(start, reference)
    prefix = controls[:controls.index('  canvas.addEventListener("pointerdown"')]
    (reference / "controls.js").write_text(prefix + """
let origin, moved;
canvas.onpointerdown = e => { canvas.setPointerCapture(e.pointerId); origin=e.clientX; moved=false; };
canvas.onpointermove = e => {
  if (canvas.hasPointerCapture(e.pointerId) && Math.abs(e.clientX-origin)>4) { moved=true; drag(e); }
};
canvas.onpointerup = e => {
  if (!moved) {
    const r=canvas.getBoundingClientRect();
    movePaddle(state,e.clientX-r.left<r.width/2?"left":"right"); paint();
  }
};
""", encoding="utf-8")
    positive = verify(template, reference)
    assert all(c["ok"] for c in positive), positive
    model_input = [SystemMessage(content=spec["system"]), *frozen_messages(directory)]
    schema = estimate([convert_to_openai_tool(t) for t in tools_for(template, start)])
    preflight = {}
    for group, limit in [("A", spec["full_input_limit"]), ("B", spec["compact_input_limit"])]:
        _, report = select_context(model_input, schema, limit)
        changes = [c["call_id"] for c in report["changes"]]
        assert report["fits"] and (not changes if group == "A" else TRACE_ID in changes)
        preflight[group] = report
    save(directory / "preflight.json", {"negative": initial, "positive": positive, "groups": preflight})
    files = [directory / f for f in ("case.json", "history.json", "start/controls.js", "start/game.js", "frame.html")]
    save(directory / "manifest.json", {"files": {str(f.relative_to(directory)): fingerprint(f) for f in files},
                                       "verifier": fingerprint(BROWSER_TEST), "runner": fingerprint(Path(__file__)),
                                       "rules_verifier": fingerprint(case.ASSETS / "verify.cjs")})
    print("预检通过", {g: r["estimate_after"] for g, r in preflight.items()}, flush=True)


class Journal:
    def __init__(self, path):
        self.path = path
        self.events = []

    def log(self, kind, **data):
        if kind == "llm.request":
            data["messages"] = [public_message(m) for m in data["messages"]]
        elif kind == "llm.response":
            data["message"] = public_message(data["message"])
        event = {"type": kind, "data": data}
        self.events.append(event)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(event, ensure_ascii=False) + "\n")


async def run_one(directory, label, spec, model):
    run = directory / label
    run.mkdir()
    workspace = run / "workspace"
    shutil.copytree(directory / "start", workspace)
    group = label[0]
    limit = spec["full_input_limit" if group == "A" else "compact_input_limit"]
    os.environ["AGENT_CONTEXT_WINDOW"] = str(limit + spec["output_reserve"])
    os.environ["AGENT_OUTPUT_RESERVE"] = str(spec["output_reserve"])
    journal = Journal(run / "events.jsonl")
    graph = build_agent(model=model, tools=tools_for(directory / "frame.html", workspace),
                        logger=journal, system_prompt=spec["system"])
    state = initial_state(workspace=".", max_steps=spec["max_steps"], max_tokens=spec["max_tokens"])
    state["messages"] = frozen_messages(directory)
    started = time.perf_counter()
    result = await graph.ainvoke(state, {"recursion_limit": 2 * spec["max_steps"] + 4})
    elapsed = round(time.perf_counter() - started, 2)
    checks = verify(directory / "frame.html", workspace)
    events = journal.events
    requests = [e["data"]["messages"] for e in events if e["type"] == "llm.request"]
    answers = [e["data"] for e in events if e["type"] == "llm.response"]
    reports = [e["data"] for e in events if e["type"] == "context.selected"]
    original = next(m.content for m in state["messages"] if getattr(m, "tool_call_id", None) == TRACE_ID)
    traces = [next(m["content"] for m in batch if m.get("tool_call_id") == TRACE_ID) for batch in requests]
    changes = [c for r in reports for c in r["changes"]]
    valid = bool(traces) and (all(t == original for t in traces) and not changes if group == "A"
                              else traces[0] != original and any(c["call_id"] == TRACE_ID for c in changes))
    metrics = {"label": label, "valid": valid, "model": model.model_name, "seconds": elapsed,
               "calls": len(answers), "first_input": answers[0]["usage"]["input_tokens"] if answers else None,
               "recalls": sum(c["name"] == "recall_tool_result" for a in answers for c in a["message"]["tool_calls"]),
               "checks": checks, "answer": result["messages"][-1].content}
    for name in ("input_tokens", "output_tokens"):
        metrics[name] = sum(a["usage"][name] for a in answers)
    save(run / "result.json", metrics)
    print(label, {k: metrics[k] for k in ("valid", "calls", "seconds", "input_tokens", "recalls")}, flush=True)


async def live(directory):
    manifest = load(directory / "manifest.json")
    assert all(fingerprint(directory / f) == h for f, h in manifest["files"].items())
    assert fingerprint(BROWSER_TEST) == manifest["verifier"] and fingerprint(Path(__file__)) == manifest["runner"]
    assert fingerprint(case.ASSETS / "verify.cjs") == manifest["rules_verifier"]
    spec = load(directory / "case.json")
    model = make_model(max_retries=0)
    for label in spec["order"]:
        if (directory / label / "result.json").exists():
            continue
        print("运行", label, model.model_name, flush=True)
        await run_one(directory, label, spec, model)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "live"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    dest = args.directory.resolve()
    if args.action == "prepare":
        prepare(dest)
    else:
        asyncio.run(live(dest))
