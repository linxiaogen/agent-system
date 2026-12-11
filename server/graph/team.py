"""M4：supervisor + 子图 worker + reflection 回环。

和 M3 的扇出看起来像，差别在「worker 是什么」：

- M3 的 worker 是**叶子节点**：一次模型调用，没有工具，只能读 planner 喂的材料。
- M4 的 worker 是**子图**：一个完整的 agent（``build_agent`` 编译出来的 agent⇄tools
  循环），能自己列目录、读文件、决定看什么，跑完再把结论交回父图。

图的形状：

::

    START → supervisor ──Send×N──► worker[子图] ×N ──► supervisor ──┬─ accept → END
              ▲                                                      │
              └──────────────── revise（reflection 回环）────────────┘

supervisor 一个节点干两件事，靠 ``state["results"]`` 是否为空来区分：

- 空 ⇒ **派活**：拆 N 份，``Command(goto=[Send(...), ...])`` 并发发出去
- 非空 ⇒ **评审**：够用就写 summary 收尾；不够就带着反馈再派一轮（最多
  ``max_rounds`` 轮，防止自我反省到天荒地老）

子图 worker 刻意只给**只读工具**（list_files / read_file）：它们要的是「调研」，
不是「改代码」。执行类动作留给主 agent——这也顺手避开了在子图里弹审批的复杂度。
"""

from __future__ import annotations

import json
import operator
import re
import time
from dataclasses import dataclass, field
from typing import Annotated, Any, TypedDict

from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, Send

from server.graph.build import build_agent
from server.chat_materials import RunUploads
from server.graph.model_input import UPLOAD_GUIDANCE, ask_role
from server.obs import NullLogger
from server.stream.translate import Translator
from server.tools.fs import build_fs_tools


class TeamState(TypedDict):
    task: str
    workspace: str
    assignments: list[dict]
    results: Annotated[list[dict], operator.add]
    review: str
    summary: str
    round: int


_TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens")


@dataclass
class TeamUsage:
    """One run's provider-reported totals. A missing counter makes the receipt partial."""

    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_TOKEN_FIELDS, 0))
    complete: bool = True

    def record(self, reply: Any) -> None:
        meta = getattr(reply, "usage_metadata", None) or {}
        for key in _TOKEN_FIELDS:
            value = meta.get(key)
            if type(value) is int and value >= 0:
                self.tokens[key] = self.tokens.get(key, 0) + value
            else:
                self.complete = False
                self.tokens.setdefault(key, 0)


class _MeasuredModel:
    """Count once at the model boundary, including tool decisions but excluding local budget stops."""

    def __init__(self, model: Any, usage: TeamUsage):
        self.model = model
        self.usage = usage

    def bind_tools(self, tools):
        bound = self.model.bind_tools(tools) if hasattr(self.model, "bind_tools") else self.model
        return _MeasuredModel(bound, self.usage)

    def bind(self, **kwargs):
        return _MeasuredModel(self.model.bind(**kwargs), self.usage)

    async def ainvoke(self, messages):
        reply = await self.model.ainvoke(messages)
        self.usage.record(reply)
        return reply


WORKER_SYSTEM_PROMPT = """你是团队里的调研 worker，只对自己的那份子任务负责。

工作区：__WORKSPACE__

你有且只有两个工具：list_files、read_file。**没有 shell，不能执行命令、不能写文件。**
需要证据就自己列目录、读文件，不要猜。

预算：你最多 **{max_steps} 轮**（一轮里可以并行读多个文件）。
**最后一轮必须直接给出结论，不要再调用任何工具**——到点还在读，你的成果就会
被「已达到步数上限」这句空话覆盖，等于白干。

做法：
1. 第一轮并行读 3-4 个最相关的文件，不要一次把整个仓库读完。
2. 结论必须有依据：引用文件名和关键原文片段。
3. 300 字以内分点回答，不要复述任务、不要写客套话。
4. 材料里确实没有答案时，直说「缺少什么」，不要编造。"""

SUPERVISOR_PLAN_PROMPT = """你是 supervisor，手下有 {n} 个 worker，每个都能读工作区文件
（只有 list_files / read_file，不能执行命令、不能改文件）。

把任务拆成 {n} 份**互不依赖**的调研分工。每份必须写清楚：看哪 1-3 个**具体文件**、
回答什么问题、产出什么。不要让 worker 自己去满仓库找——它们轮次有限。

只输出 JSON，不要解释：

{{"assignments": [{{"role": "角色名", "brief": "读 xxx.py 的 yyy，回答 zzz"}}]}}"""

SUPERVISOR_REVIEW_PROMPT = """你是 supervisor，下面是 worker 的调研结果。
判断这些结果是否**足以回答任务**。

- 够用 → {{"verdict": "accept", "summary": "给用户的最终结论，400 字以内，合并要点、指出矛盾"}}
- 不够 → {{"verdict": "revise", "feedback": "缺什么、哪里不对", "assignments": [{{"role": "...", "brief": "补充调研什么"}}]}}

只输出 JSON，不要解释。"""


# --------------------------------------------------------------------------- #
# 解析
# --------------------------------------------------------------------------- #
def extract_json(text: str) -> dict | None:
    """从模型输出里抠一个 JSON 对象；抠不出来返回 None（调用方走兜底）。"""
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    match = re.search(r"\{.*\}", cleaned, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except (json.JSONDecodeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def normalise_assignments(data: dict | None, *, task: str, limit: int) -> list[dict]:
    """把 supervisor 的输出整理成 [{role, brief}]，坏的输入退化成「一个人干全部」。"""
    fallback = [{"role": "调研", "brief": f"调研并回答：{task}"}]
    if not isinstance(data, dict):
        return fallback

    items = data.get("assignments")
    if not isinstance(items, list) or not items:
        return fallback

    cleaned: list[dict] = []
    for index, item in enumerate(items[:limit]):
        if isinstance(item, str):
            cleaned.append({"role": f"worker-{index + 1}", "brief": item.strip()})
        elif isinstance(item, dict):
            brief = str(item.get("brief") or item.get("task") or "").strip()
            if not brief:
                continue
            cleaned.append({"role": str(item.get("role") or f"worker-{index + 1}"), "brief": brief})
    return cleaned or fallback


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


async def run_worker(graph, inputs: dict, logger, index: int, *, round_no: int | None = None) -> dict:
    """独立运行 worker 子图，并把工具事件归到这名 worker。"""
    relay = Translator(logger, worker_index=index, worker_round=round_no)
    result = {}
    async for mode, chunk in graph.astream(
        inputs,
        config={"recursion_limit": inputs["budget"]["max_steps"] * 2 + 4,
                "metadata": {"worker": index, **({"round": round_no} if round_no is not None else {})}},
        stream_mode=["updates", "values"],
    ):
        if mode == "values":
            result = chunk or {}
        else:
            relay.feed(mode, chunk)
    return result


# --------------------------------------------------------------------------- #
# 图
# --------------------------------------------------------------------------- #
def build_team_agent(
    *,
    model: Any,
    workspace: str,
    logger: Any | None = None,
    n: int = 2,
    max_rounds: int = 2,
    max_worker_steps: int = 8,
    selected_files: tuple[str, ...] = (),
    uploads: RunUploads | None = None,
    checkpointer: Any | None = None,
    usage: TeamUsage | dict[str, int] | None = None,
) -> Any:
    """装配 supervisor + 子图 worker 的团队图。"""
    logger = logger or NullLogger()
    tally = usage if isinstance(usage, TeamUsage) else TeamUsage(usage if usage is not None else {})
    model = _MeasuredModel(model, tally)
    width = max(1, min(int(n), 4))
    rounds_cap = max(1, min(int(max_rounds), 4))
    materials = ""
    worker_materials = ""
    if selected_files:
        materials = "\n\n用户选择的材料（相对工作区的路径）：" + json.dumps(selected_files, ensure_ascii=False)
        worker_materials = (
            f"{materials}\n按分工用 read_file 实际读取相关材料，再依据返回的内容作答。"
            "在每条有依据的判断后标注【读取:凭据ID:起始行-结束行】，"
            "只引用工具实际返回的凭据 ID 和支持该判断的行号。"
        )

    async def _ask(system: str, human: str, *, step: str, round_no: int) -> str:
        reply = await ask_role(model, logger, system, human, uploads, step=step, round=round_no)
        text = str(getattr(reply, "content", reply) or "")
        logger.log("llm.response", step=step, message=text)
        return text

    # 子图：一个完整的 agent⇄tools 循环，但**只给只读工具**。
    # 这里原本传的是 build_fs_tools(workspace)（含 write_file / edit_file），
    # 和 prompt 里"你不能写文件"、文档里"只读"都是矛盾的——子图没有审批闸门，
    # 模型一旦决定写就直接写了。用 readonly=True 把这条边界落到代码上。
    worker_prompt = WORKER_SYSTEM_PROMPT.replace("{max_steps}", str(max_worker_steps))
    if uploads:
        worker_prompt += "\n" + UPLOAD_GUIDANCE + "附件足以回答分工时可直接给出依据。"
    worker_graph = build_agent(
        model=model,
        tools=build_fs_tools(workspace, readonly=True, selected_files=selected_files),
        system_prompt=worker_prompt,
        image_loader=uploads.load_images if uploads else None,
        checkpointer=None,
        logger=logger,
    )

    async def worker(payload: dict) -> dict:
        """一个 worker = 跑一次子图。这里拿到的是 Send 传进来的 payload。"""
        start = time.perf_counter()
        brief = payload["brief"] + worker_materials
        inputs = {
            "messages": [uploads.message(brief) if uploads else HumanMessage(content=brief)],
            "workspace": workspace,
            "budget": {
                "max_steps": max_worker_steps,
                "steps_used": 0,
                "max_tokens": 0,
                "tokens_used": 0,
            },
            "approvals": [],
        }
        result = await run_worker(
            worker_graph, inputs, logger, payload["index"], round_no=payload["round"]
        )

        messages = result.get("messages") or []
        text = str(messages[-1].content) if messages else ""

        # 撞预算时子图只会回一句「已达到步数上限」，那不是结论。标记出来，
        # 让 supervisor 知道这份调研不可用，而不是拿空话去汇总。
        stopped = "已达到步数上限" in text or "已达到 token 预算上限" in text
        if stopped:
            text = "（未完成：预算耗尽，没来得及总结）"

        finding = {
            "index": payload["index"],
            "role": payload.get("role") or f"worker-{payload['index'] + 1}",
            "brief": payload["brief"],
            "text": text,
            "stopped": stopped,
            "round": payload.get("round", 1),
            "steps": (result.get("budget") or {}).get("steps_used", 0),
            "tools": sum(1 for m in messages if getattr(m, "type", "") == "tool"),
            "duration_ms": _elapsed_ms(start),
        }
        logger.log("team.worker", **finding)
        return {"results": [finding]}

    async def supervisor(state: TeamState) -> Command:
        round_no = int(state.get("round") or 1)
        results = state.get("results") or []

        # ---------- 派活（第一轮，或 revise 之后） ----------
        if not results:
            start = time.perf_counter()
            feedback = state.get("review") or ""
            human = f"任务：{state['task']}{materials}"
            if feedback:
                human += f"\n\n上一轮被指出：{feedback}\n请针对性地重新分工。"
            text = await _ask(SUPERVISOR_PLAN_PROMPT.format(n=width), human, step="supervisor-plan", round_no=round_no)
            assignments = normalise_assignments(
                extract_json(text), task=state["task"], limit=width
            )
            logger.log("team.planned", round=round_no, assignments=assignments,
                       duration_ms=_elapsed_ms(start))
            return Command(
                update={"assignments": assignments, "round": round_no},
                goto=[
                    Send(
                        "worker",
                        {
                            "index": index,
                            "role": item["role"],
                            "brief": item["brief"],
                            "round": round_no,
                        },
                    )
                    for index, item in enumerate(assignments)
                ],
            )

        # ---------- 评审 ----------
        start = time.perf_counter()
        ordered = sorted(results, key=lambda item: (item.get("round", 1), item.get("index", 0)))
        body = "\n\n".join(
            f"### 第{item.get('round', 1)}轮 · {item['role']}\n"
            f"分工：{item['brief']}\n结论：{item['text']}"
            for item in ordered
        )
        review_prompt = SUPERVISOR_REVIEW_PROMPT
        if selected_files:
            review_prompt += (
                "\n汇总时，在有依据的每条判断后保留 worker 给出的【读取:凭据ID:起始行-结束行】。"
                "引用须与该判断对应，保留原凭据和行号，缺少依据的判断注明待核实。"
            )
        text = await _ask(
            review_prompt,
            f"任务：{state['task']}\n\n已有结论：\n{body}",
            step="supervisor-review",
            round_no=round_no,
        )
        verdict = extract_json(text) or {}
        decision = str(verdict.get("verdict") or "accept").lower()
        logger.log(
            "team.review",
            verdict=decision,
            round=round_no,
            feedback=str(verdict.get("feedback") or ""),
            duration_ms=_elapsed_ms(start),
        )

        # 预算兜底：轮数到顶就强行收尾，避免自我反省停不下来
        if decision != "revise" or round_no >= rounds_cap:
            summary = str(verdict.get("summary") or "").strip()
            if not summary:
                summary = "\n\n".join(f"【{item['role']}】{item['text']}" for item in ordered)
            if decision == "revise":
                summary += f"\n\n（已达到 {rounds_cap} 轮上限，以上是最新结论。）"
            logger.log("team.accepted", round=round_no, forced=decision == "revise")
            return Command(update={"summary": summary}, goto=END)

        next_assignments = normalise_assignments(
            verdict, task=state["task"], limit=width
        )
        logger.log("team.revise", round=round_no, assignments=next_assignments)
        return Command(
            update={
                "review": str(verdict.get("feedback") or ""),
                "round": round_no + 1,
                "assignments": next_assignments,
            },
            goto=[
                Send(
                    "worker",
                    {
                        "index": index,
                        "role": item["role"],
                        "brief": item["brief"],
                        "round": round_no + 1,
                    },
                )
                for index, item in enumerate(next_assignments)
            ],
        )

    builder = StateGraph(TeamState)
    builder.add_node("supervisor", supervisor)
    builder.add_node("worker", worker)

    builder.add_edge(START, "supervisor")
    # supervisor 用 Command(goto=...) 决定下一批；worker 到齐后统一回到 supervisor
    builder.add_edge("worker", "supervisor")

    return builder.compile(checkpointer=checkpointer)
