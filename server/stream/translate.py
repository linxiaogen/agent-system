"""流式翻译层：把 LangGraph 的流变成领域事件。

``translate.py`` 是**整个项目里唯一** import LangGraph / LangChain 消息类型的模块
（DESIGN.md §7 的硬约束）。它存在的原因很实际：框架的 ``updates`` / ``messages``
是内部形状，升级就变；而 ``Event`` 是我的产品契约，CLI 和 Web 都只认它。

对应关系：

| 流 | 事件 |
|---|---|
| ``messages`` 里的 ``AIMessageChunk`` | ``msg.delta``（流式增量） |
| ``updates`` 的 ``agent`` 节点 | ``msg.completed``（整段 + 工具调用意图） |
| ``updates`` 的 ``tools`` 节点 | ``tool.result`` / ``artifact.created`` |
| ``updates`` 的 ``__interrupt__`` | ``approval.requested`` / ``ask.requested`` |

``tool.call`` 从 AI 消息的 ``tool_calls`` 里发：模型「说要调什么」和工具「真的调完」
是两件事，UI 需要先看到前者（工具还没跑完时就得显示卡片）。
"""

from __future__ import annotations

import re
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage

from server.events import EventBus
from server.guard import claims_success_despite_failure, parse_exit

#: ``artifact`` 里这些键单独成事件，不塞进 ``tool.result`` 的数据里
_ARTIFACT_KEYS = {"diff", "path", "kind"}

#: 这些节点的输出是**内部协议**（拆任务的 JSON、评审 JSON），不是给用户看的正文。
#: 它们的 token 不转成 msg.delta——否则网页上会出现一坨原始 JSON。
#: 对应的人类可读信息由 fanout.planned / team.worker / team.review 等事件承载。
_INTERNAL_NODES = {"supervisor", "planner", "worker", "reduce"}
_CHECK_PREFIXES = ("【历史:", "【历史：", "<｜dsml｜", "<|dsml|", "<tool_call")
_PREFIX_LENGTH = max(map(len, _CHECK_PREFIXES))


class Translator:
    """一条 run 一个实例：持有累计 usage 与最后一段回答文本。

    ``worker_index`` 不为 None 时，这个实例是给 **team 的 worker 子图**用的：
    子图的节点名（agent / tools）和父图一模一样，如果照常发 ``msg.completed`` /
    ``tool.call``，前端会把 worker 的内部过程当成人机对话，甚至把子图的
    ``run.finished`` 当成整条 run 结束。所以子图只发带 ``worker`` 编号的
    ``worker.tool.call`` / ``worker.tool.result``，其余一律不发。
    """

    def __init__(
        self, bus: EventBus, *, worker_index: int | None = None, worker_round: int | None = None
    ) -> None:
        self.bus = bus
        self.worker_index = worker_index
        self.worker_fields = {"worker": worker_index}
        if worker_round is not None:
            self.worker_fields["round"] = worker_round
        self.usage: dict[str, int] = {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        self.final_text = ""
        self._sent = 0
        self._pending = ""
        self._wait_for_answer = False
        #: 最后一次 run_command 的退出码。结论要跟它对账——见 honesty_issue()
        self.last_exit: int | None = None

    # ------------------------------------------------------------------ #
    # 入口
    # ------------------------------------------------------------------ #
    def feed(self, mode: str, payload: Any) -> None:
        """喂一个 ``graph.astream(stream_mode=[...])`` 的 (mode, payload)。"""
        if mode == "messages":
            self._on_message_chunk(payload)
        elif mode == "updates":
            self._on_update(payload)
        elif mode == "custom":
            # 节点用 get_stream_writer() 主动发的领域事件：约定 payload 是
            # {"type": "...", ...其余字段...}（DESIGN.md §5）
            self._on_custom(payload)
        # 其他 stream_mode（values / debug）当前不用，静默忽略

    def _on_custom(self, payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        data = {key: value for key, value in payload.items() if key != "type"}
        self.bus.emit(str(payload.get("type") or "custom"), **data)

    # ------------------------------------------------------------------ #
    # messages：模型 token 增量
    # ------------------------------------------------------------------ #
    def _on_message_chunk(self, payload: Any) -> None:
        chunk, meta = payload if isinstance(payload, tuple) else (payload, None)
        # messages 流里 ToolMessage 也会混进来，工具输出由 updates 分支负责
        if not isinstance(chunk, AIMessageChunk):
            return
        # 子图的正文不推流：worker 的结论由 team.worker 一次性带回来
        if self.worker_index is not None:
            return
        node = meta.get("langgraph_node") if isinstance(meta, dict) else None
        if node in _INTERNAL_NODES:
            return
        text = chunk.content
        if not isinstance(text, str) or not text or self._wait_for_answer:
            return
        # 正文照常流式输出。协议开头可能横跨多个 token，命中后等节点核验再发余下部分。
        text = self._pending + text
        self._pending = ""
        for match in re.finditer("[【<]", text):
            tail = text[match.start():match.start() + _PREFIX_LENGTH].lower()
            if tail.startswith(_CHECK_PREFIXES):
                self._wait_for_answer = True
            elif any(prefix.startswith(tail) for prefix in _CHECK_PREFIXES):
                self._pending = text[match.start():]
            else:
                continue
            text = text[:match.start()]
            break
        if text:
            self._sent += len(text)
            self.bus.emit("msg.delta", text=text, node=node)

    # ------------------------------------------------------------------ #
    # updates：节点跑完的输出
    # ------------------------------------------------------------------ #
    def _on_update(self, payload: Any) -> None:
        # 中断（审批 / 反问）在 updates 里是一个特殊 key，不是节点更新
        interrupts = (payload or {}).get("__interrupt__")
        if interrupts:
            for item in interrupts:
                self._on_interrupt(item)

        for node, update in (payload or {}).items():
            if node == "__interrupt__":
                continue
            if not isinstance(update, dict):
                continue
            for message in update.get("messages") or []:
                if isinstance(message, AIMessage):
                    self._on_ai_message(node, message)
                elif isinstance(message, ToolMessage):
                    self._on_tool_message(message)

    def _on_interrupt(self, item: Any) -> None:
        """把 ``Interrupt`` 翻译成请求事件：审批还是反问，由 payload 里的 kind 决定。"""
        value = getattr(item, "value", item)
        request_id = getattr(item, "id", None)
        if not isinstance(value, dict):
            self.bus.emit("ask.requested", request_id=request_id, question=str(value))
            return

        kind = value.get("kind")
        data = {key: val for key, val in value.items() if key != "kind"}
        if kind == "question":
            self.bus.emit("ask.requested", request_id=request_id, **data)
        else:
            self.bus.emit("approval.requested", request_id=request_id, **data)

    def _on_ai_message(self, node: str, message: AIMessage) -> None:
        usage = getattr(message, "usage_metadata", None)
        if usage:
            for key in self.usage:
                self.usage[key] += int(usage.get(key, 0) or 0)

        calls = [
            {
                "call_id": call.get("id"),
                "name": call.get("name"),
                "args": call.get("args", {}),
            }
            for call in (message.tool_calls or [])
        ]
        text = str(message.content or "")
        if self.worker_index is not None:
            # 子图：只把工具调用发出去，正文留给 team.worker 汇总
            for call in calls:
                self.bus.emit("worker.tool.call", **self.worker_fields, **call)
            return

        if (self._wait_for_answer or self._pending) and len(text) > self._sent:
            self.bus.emit("msg.delta", text=text[self._sent:], node=node)
        self._sent = 0
        self._pending = ""
        self._wait_for_answer = False
        self.bus.emit(
            "msg.completed",
            node=node,
            text=text,
            tool_calls=calls,
            usage=dict(usage) if usage else None,
        )
        for call in calls:
            self.bus.emit("tool.call", **call)

        # 没有工具调用 = 这一轮的终答
        if text and not calls:
            self.final_text = text

    def _on_tool_message(self, message: ToolMessage) -> None:
        artifact = getattr(message, "artifact", None) or {}
        if not isinstance(artifact, dict):
            artifact = {}

        output = str(message.content or "")
        payload = {
            "call_id": getattr(message, "tool_call_id", None),
            "name": getattr(message, "name", None),
            "ok": bool(artifact.get("ok", getattr(message, "status", None) != "error" and not output.startswith("ERROR:"))),
            "output": output,
            "duration_ms": artifact.get("duration_ms"),
        }
        if artifact.get("evidence"):
            payload["evidence"] = artifact["evidence"]

        if self.worker_index is not None:
            if "path" in artifact:
                payload["path"] = artifact["path"]
            self.bus.emit("worker.tool.result", **self.worker_fields, **payload)
            return

        if payload["name"] == "run_command":
            parsed = parse_exit(output)
            if parsed is not None:
                self.last_exit = parsed

        self.bus.emit("tool.result", **payload)

        # 写/改文件才产出 artifact 事件，给 UI 的 diff 视图用
        diff = artifact.get("diff")
        if diff:
            self.bus.emit(
                "artifact.created",
                path=artifact.get("path"),
                kind=artifact.get("kind", "file"),
                diff=diff,
            )

    # ------------------------------------------------------------------ #
    # 运行时护栏
    # ------------------------------------------------------------------ #
    def honesty_issue(self) -> str | None:
        """结论和最后一次命令的退出码对不上时，返回一句可展示的警告。

        在 ``run.finished`` **之前**调用：事件流一旦以终态收尾，就不该再补东西，
        否则 SSE 的客户端和审计脚本都会看到"终态之后还有事件"。
        """
        return claims_success_despite_failure(self.last_exit, self.final_text)
