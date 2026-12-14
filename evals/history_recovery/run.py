"""Prepare offline fixtures once, then run a named cell once with the configured provider."""
import argparse
import asyncio
import hashlib
import json
import os
import shutil
import time
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, messages_from_dict, messages_to_dict

from cli import main as cli
from evals.context_stats import record
from server.graph.build import _prompt, _schema_tokens, build_agent
from server.graph.nodes import model_input
from server.graph.state import initial_state
from server.obs import is_valid_run_id
from server.tools.conversation import HISTORY_GUIDE, read_history, search_history
from server.tools.fs import build_fs_tools
from server.tools.history import recall_tool_result
from server.tools.test_run import build_test_tool

SPEC = Path(__file__).with_name("cases.json")
PROMPT = "你是打砖块项目的助手。请用自然语言简洁回答当前问题，依据本会话可核对的信息，不要猜测。"
LIMITS = {"A": 20000, "B": 3200, "C": 3200}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def load(path):
    return json.loads(path.read_text("utf8"))


def hash_of(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_history(history):
    node = history["test"]
    selected = (node.split("::")[0],)
    reader = next(t for t in build_fs_tools(".", readonly=True, selected_files=selected) if t.name == "read_file")
    run = build_test_tool(Path.cwd(), selected)
    calls = [
        dict(id="read-branches", name="read_file", args=dict(path=selected[0], start_line=21, end_line=85)),
        dict(id="run-deny", name="run_test", args=dict(node_id=node)),
    ]
    receipts = [tool.invoke({**call, "type": "tool_call"}) for tool, call in zip([reader, run], calls)]
    if "approve" not in receipts[0].content or receipts[1].artifact["evidence"]["status"] != "passed":
        raise RuntimeError(str(receipts[1].content)[:500])
    return [HumanMessage("打砖块派单记录。阅读两个参数分支，只实际运行拒绝分支，保留执行记录。"),
            AIMessage("", tool_calls=calls), *receipts, AIMessage("已记录本轮工具结果。")]


def seed(case, history, receipts):
    filler = "这是普通场景的色彩记录，供设计师核对背景亮度。" * 32
    if case == 6:
        messages = list(receipts)
    else:
        first = history["first"] if case != 4 else "打砖块初版设计记录。"
        fact = history["initial"] if case == 4 else history["night"]
        messages = [HumanMessage(first + filler + "\n" + fact + "\n" + filler), AIMessage("收到。")]
    if case == 4:
        messages += [HumanMessage(history["update"]), AIMessage("已更新。")]
    for i in range(1, 8):
        text = "\n".join(f"色卡{i} 样本{n:02d} 亮度{(n * 17 + i) % 101:03d}" for n in range(36))
        messages += [HumanMessage(text), AIMessage(f"收到第{i}批色卡。")]
    return messages


def setup(mode, messages):
    os.environ.update(AGENT_CONTEXT_BUDGET=str(LIMITS[mode] + 4096),
                      AGENT_OUTPUT_RESERVE="4096", AGENT_CONTEXT_TARGET="0.4")
    tools = [search_history, read_history, recall_tool_result] if mode == "C" else []
    prompt = PROMPT if tools else PROMPT + HISTORY_GUIDE
    state = initial_state(workspace=str(Path.cwd()), max_steps=7)
    state["messages"] = messages
    selected, report = model_input(state, _prompt(prompt, tools), _schema_tokens(tools))
    return state, prompt, tools, selected, report


def prepare(root):
    assert not (root / "prepared.json").exists()
    root.mkdir(exist_ok=True, parents=True)
    if (root / SPEC.name).exists():
        assert hash_of(root / SPEC.name) == hash_of(SPEC)
    else:
        shutil.copyfile(SPEC, root / SPEC.name)
    spec = load(SPEC)
    receipts = test_history(spec["history"])
    data = {}
    for case in spec["cases"]:
        n = case["id"]
        history = seed(n, spec["history"], receipts) + [HumanMessage(case["question"])]
        save(root / f"seed{n}.json", messages_to_dict(history))
        folded = None
        for mode in LIMITS:
            _, _, _, msgs, r = setup(mode, history)
            visible = [m.content for m in msgs]
            if not r["fits"] or (mode == "A") != (r["folded"] == 0):
                raise ValueError((n, mode, r["estimate_after"], r["folded"]))
            if mode == "B":
                folded = visible
            if mode == "C" and folded != visible:
                raise ValueError(f"mismatched inputs in {n}")
            if n in (2, 3):
                assert all((s in str(visible)) == (mode == "A") for s in ("QZ-7391", "林工"))
            data[mode + str(n)] = dict(folded=r["folded"], estimate=r["estimate_after"],
                                        seed=hash_of(root / f"seed{n}.json"))
            print(mode, n, r["folded"], r["estimate_after"])
    save(root / "prepared.json", dict(cases=hash_of(SPEC), cells=data, limits=LIMITS))



async def run(root, cell):
    prepared = load(root / "prepared.json")
    spec = load(SPEC)
    mode, n = cell
    rid = f"{root.name}-{cell}"
    assert is_valid_run_id(rid)
    assert prepared["cases"] == hash_of(SPEC) == hash_of(root / SPEC.name)
    seed_file = root / f"seed{n}.json"
    frozen = prepared["cells"][cell]
    assert prepared["limits"] == LIMITS and hash_of(seed_file) == frozen["seed"]
    messages = messages_from_dict(load(seed_file))
    state, prompt, tools, visible, report = setup(mode, messages)
    state["workspace"] = str((root / "workspace").resolve())
    (root / "workspace").mkdir(exist_ok=True)
    assert report["fits"] and report["folded"] == frozen["folded"]
    if n in ("2", "3"):
        assert all((s in str([m.content for m in visible])) == (mode == "A") for s in ("QZ-7391", "林工"))
    output = root / cell
    path = cli.LOG_DIR / f"{rid}.jsonl"
    if path.exists() or output.exists():
        raise FileExistsError(f"已有记录，不能覆盖 {rid}")
    cli.console.quiet = True
    model = cli.make_model(max_retries=0)
    if model.model_name != spec["model"] or model.temperature != spec["temperature"]:
        raise ValueError("模型或温度与预登记不一致")
    model.disable_streaming = True
    model.max_tokens = 4096
    async with cli.open_checkpointer(cli.DEFAULT_DB) as saver:
        assert not await cli.read_state(saver, rid)
        output.mkdir()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".private").touch()
        bus, sink = cli._bus_for(rid, False)
        translator = cli.Translator(bus)
        start = time.monotonic()
        try:
            bus.emit("run.started", task=messages[0].content, mode="run", workspace=state["workspace"],
                     model=model.model_name, max_steps=7, max_tokens=0, fixture=True, cell=cell)
            for m in messages[1:]:
                if isinstance(m, HumanMessage):
                    bus.emit("run.continued", text=m.content, fixture=m is not messages[-1])
                else:
                    translator.feed("updates", {"fixture": {"messages": [m]}})
            translator.final_text = ""
            graph = build_agent(model=model, system_prompt=prompt, tools=tools, logger=bus, checkpointer=saver)
            await cli._drive(graph, state, cli.thread_config(rid), translator, bus)
            bus.emit("run.finished", usage=translator.usage)
        finally:
            sink.close()
            shutil.copyfile(path, output / "events.jsonl")
            stats = record(path, rid)
            save(output / "result.json", dict(run=rid, model=model.model_name, seconds=round(time.monotonic()-start, 3),
                 usage=translator.usage, answer=translator.final_text, stats=stats, sha256=hash_of(path)))
    print(cell, translator.usage["total_tokens"], translator.final_text[:100], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepare", action="store_true")
    group.add_argument("--live", choices=[k+str(n) for k in LIMITS for n in range(1, 7)])
    args = parser.parse_args()
    if args.prepare:
        prepare(args.root)
    else:
        asyncio.run(run(args.root, args.live))
