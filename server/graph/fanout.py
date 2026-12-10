"""M3：``Send`` 扇出 + reducer 合并（map-reduce）。

一个任务怎么拆成两段：
::

    START → planner ──Send×N──► worker × N ──► reduce → END

三个 LangGraph 概念，各自解决一个问题：

1. **``Send``**：把一个节点**实例化 N 份**，每份带自己的输入。注意 worker 拿到的是
   Send 传进去的那个 dict，不是共享的整张 State——这正是「map」。
2. **reducer**：``findings: Annotated[list, operator.add]``。N 个 worker 各返回一条，
   LangGraph 用 reducer 把它们拼起来，而不是后写的覆盖先写的。这是「reduce」。
3. **``Command(goto=...)``**：planner 跑完才知道要发几路、发给谁，所以用
   ``Command(goto=[Send(...), ...])`` 动态路由，而不是提前画死的条件边
   （DESIGN.md §12 第 5 条：图跑直了再上 Command）。

和 M2 的区别：那边等**人**（interrupt），这边等**并发**（Send + 超步屏障）。
worker 之间互不阻塞，全部到齐后 reduce 才跑——这是 LangGraph 的超步（super-step）语义。
"""

from __future__ import annotations

import json
import operator
import os
import re
import time
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send

from server.obs import NullLogger

_IGNORED_DIRS = {
    ".git", "__pycache__", ".venv", "venv", "node_modules",
    ".pytest_cache", ".mypy_cache", "dist", "build", ".idea", ".vscode",
}


class FanoutState(TypedDict):
    """扇出图的状态。

    ``findings`` 必须带 reducer：每个 worker 只返回自己那一条，靠 ``operator.add``
    合并。去掉 reducer 就会变成「最后一个 worker 说了算」——最典型的 LangGraph 坑。
    """

    task: str
    workspace: str
    subtasks: list[str]
    findings: Annotated[list[dict], operator.add]
    summary: str


PLANNER_PROMPT = """你是一个任务拆分器。把用户的任务拆成 {n} 个**可以并行推进**的子任务。

要求：
- 每个子任务都能独立完成，彼此不需要对方的结果
- 子任务要具体，说清楚要产出什么
- 只输出 JSON，不要解释：{{"subtasks": ["...", "...", "..."]}}

例子：任务「评审这个项目的架构」
→ {{"subtasks": ["梳理模块划分与依赖方向", "评估错误处理与可观测性", "检查部署与安全边界"]}}"""

WORKER_PROMPT = """你是并行工作的子 agent，负责总任务里的一个子任务。

**你没有工具**：不能读写文件、不能执行命令、不能查网络。
只能基于下面给出的《工作区材料》推理，不要输出任何工具调用标记
（例如 <|DSML|>、bash、tool_call、function_call）。

要求：
- 只做你分到的这一件，不要复述总任务，不要写客套话
- 结论要具体、能落地，尽量带上材料里的依据（文件名 / 原文片段）
- 材料不足以回答时，明确说出「缺少什么信息」，不要编造
- 中文，300 字以内，分点写"""

REDUCE_PROMPT = """你负责汇总多个并行子任务的结论。

- 合并相同结论，不要逐条复述
- 指出冲突或矛盾的地方
- 最后给一段可以直接交付给用户的总结（不超过 400 字）"""


# --------------------------------------------------------------------------- #
# 辅助
# --------------------------------------------------------------------------- #
def _clip(text: str, size: int) -> str:
    """截断并明确标注。

    不标注的代价是真实踩过的：README 的前 900 字正好切在一个代码块中间，
    worker 于是断言「命令块未闭合，直接复制会报错」——那是它看不见后半段，
    不是文档有问题。留个标记，模型才知道自己拿到的是节选。
    """
    if len(text) <= size:
        return text
    return f"{text[:size]}\n……（此处已截断，全文共 {len(text)} 字）"


def workspace_context(workspace: str, limit: int = 4000) -> str:
    """给 planner 和 worker 一份工作区材料：文件树 + README + DESIGN + pyproject 节选。

    刻意不用工具：M3 的 worker 是叶子节点（一次模型调用），拿不到文件系统。
    所以这里一次性把「能读的文档」喂进去，让三路并发有共同的事实基础。
    （M4 会把 worker 升级成子图，那时它们才自己带工具去读代码。）

    注意**每一块单独截断**：文件树一长就会把后面的文档挤掉，worker 会因此说
    「材料里没有 DESIGN.md」——早先版本就踩过这个坑。
    """
    root = Path(workspace)
    if not root.exists():
        return "（工作区不存在）"

    paths: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_DIRS)
        rel = Path(dirpath).relative_to(root).as_posix()
        for name in sorted(filenames):
            paths.append(name if rel == "." else f"{rel}/{name}")
        if len(paths) >= 60:
            break

    tree = "\n".join(paths[:60]) if paths else "（空）"
    parts = ["《文件树》\n" + _clip(tree, 1000)]
    for name, title, size in (
        ("README.md", "README", 900),
        ("DESIGN.md", "DESIGN", 1500),
        ("pyproject.toml", "pyproject", 700),
    ):
        doc = root / name
        if not doc.is_file():
            continue
        try:
            # 不要在这里先切 [:size]：那样 _clip 看到长度没超就不会打标记了。
            # 截断只在一个地方做，标记才有保证。
            text = doc.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        parts.append(f"《{title} 节选》\n{_clip(text, size)}")

    return _clip("\n\n".join(parts), limit)


def parse_subtasks(text: str, *, limit: int, fallback: str) -> list[str]:
    """从模型输出里抠出子任务列表。

    模型不一定老实给 JSON，所以逐级降级：JSON 对象 → JSON 数组 → 去掉项目符号的
    行 → 实在不行就把原任务当一个子任务（宁可少拆，不要拆坏）。
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return [fallback]

    object_match = re.search(r"\{.*\}", cleaned, re.S)
    if object_match:
        try:
            data = json.loads(object_match.group(0))
            items = data.get("subtasks") if isinstance(data, dict) else None
            if isinstance(items, list) and items:
                return [str(item).strip() for item in items if str(item).strip()][:limit]
        except (json.JSONDecodeError, ValueError):
            pass

    array_match = re.search(r"\[.*\]", cleaned, re.S)
    if array_match:
        try:
            data = json.loads(array_match.group(0))
            if isinstance(data, list) and data:
                return [str(item).strip() for item in data if str(item).strip()][:limit]
        except (json.JSONDecodeError, ValueError):
            pass

    lines = [
        re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        for line in cleaned.splitlines()
    ]
    lines = [line for line in lines if line]
    if 1 < len(lines) <= limit + 3:
        return lines[:limit]

    return [fallback]


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


# --------------------------------------------------------------------------- #
# 图
# --------------------------------------------------------------------------- #
def build_fanout_agent(
    *,
    model: Any,
    logger: Any | None = None,
    n: int = 3,
    checkpointer: Any | None = None,
    usage: dict[str, int] | None = None,
) -> Callable:
    """装配扇出图：planner →（Send×N）→ worker×N → reduce。

    Args:
        usage: 可选的累计器。三个节点的人体量 token 都会加进来，CLI 直接读它。
    """
    logger = logger or NullLogger()
    usage = usage if usage is not None else {}
    width = max(1, min(int(n), 8))

    def _count(reply: Any) -> None:
        meta = getattr(reply, "usage_metadata", None) or {}
        for key in ("input_tokens", "output_tokens", "total_tokens"):
            usage[key] = usage.get(key, 0) + int(meta.get(key, 0) or 0)

    async def planner(state: FanoutState) -> Command:
        """拆任务，然后用 Command(goto=[Send, Send, ...]) 把 N 路一起发出去。"""
        start = time.perf_counter()
        context = workspace_context(state["workspace"])
        messages = [
            SystemMessage(content=PLANNER_PROMPT.format(n=width)),
            HumanMessage(
                content=f"任务：{state['task']}\n\n工作区概览：\n{context}"
            ),
        ]
        logger.log("llm.request", step="planner", messages=[m.model_dump() for m in messages])
        # 节点一律 async：阻塞调用会把整张图卡住，Send 的并发也就退化成串行
        reply = await model.ainvoke(messages)
        _count(reply)
        text = str(getattr(reply, "content", reply) or "")
        logger.log("llm.response", step="planner", message=text)

        subtasks = parse_subtasks(text, limit=width, fallback=state["task"])
        logger.log(
            "fanout.planned",
            subtasks=subtasks,
            duration_ms=_elapsed_ms(start),
        )

        return Command(
            update={"subtasks": subtasks},
            goto=[
                Send(
                    "worker",
                    {
                        "task": state["task"],
                        "subtask": subtask,
                        "index": index,
                        "context": context,
                    },
                )
                for index, subtask in enumerate(subtasks)
            ],
        )

    async def worker(state: dict) -> dict:
        """一路 worker：一个子任务，一次模型调用，返回一条 finding 交给 reducer。"""
        start = time.perf_counter()
        messages = [
            SystemMessage(content=WORKER_PROMPT),
            HumanMessage(
                content=(
                    f"总任务：{state['task']}\n\n"
                    f"你负责的子任务：{state['subtask']}\n\n"
                    f"《工作区材料》\n{state.get('context', '')}"
                )
            ),
        ]
        logger.log("llm.request", step=f"worker-{state['index']}", messages=[m.model_dump() for m in messages])
        reply = await model.ainvoke(messages)
        _count(reply)
        text = str(getattr(reply, "content", reply) or "")
        logger.log("llm.response", step=f"worker-{state['index']}", message=text)

        finding = {
            "index": state["index"],
            "subtask": state["subtask"],
            "text": text,
            "duration_ms": _elapsed_ms(start),
        }
        # 三路并发时这条日志的先后顺序是不确定的——这正是并发的证据
        logger.log("worker.result", **finding)
        return {"findings": [finding]}

    async def reduce(state: FanoutState) -> dict:
        """等所有 worker 到齐后汇总。findings 已经被 reducer 合并成一条列表。"""
        start = time.perf_counter()
        findings = sorted(state.get("findings") or [], key=lambda item: item.get("index", 0))
        body = "\n\n".join(
            f"### 子任务 {item['index'] + 1}：{item['subtask']}\n{item['text']}"
            for item in findings
        )
        messages = [
            SystemMessage(content=REDUCE_PROMPT),
            HumanMessage(content=f"总任务：{state['task']}\n\n各方结论：\n{body}"),
        ]
        logger.log("llm.request", step="reduce", messages=[m.model_dump() for m in messages])
        reply = await model.ainvoke(messages)
        _count(reply)
        summary = str(getattr(reply, "content", reply) or "")
        logger.log("llm.response", step="reduce", message=summary)
        logger.log("fanout.joined", count=len(findings), duration_ms=_elapsed_ms(start))
        return {"summary": summary}

    builder = StateGraph(FanoutState)
    builder.add_node("planner", planner)
    builder.add_node("worker", worker)
    builder.add_node("reduce", reduce)

    builder.add_edge(START, "planner")
    # planner 用 Command(goto=[Send...]) 自己决定下一批节点，所以这里没有静态出边
    builder.add_edge("worker", "reduce")
    builder.add_edge("reduce", END)

    return builder.compile(checkpointer=checkpointer)
