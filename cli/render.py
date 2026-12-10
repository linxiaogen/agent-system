"""把领域事件画到终端。

和 Web 前端一样，这里**只认 ``Event``**，不 import 任何 LangGraph 类型：
渲染器能独立测试，框架升级也烧不到它（DESIGN.md §2 的纪律）。
"""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from server.events import Event


def _preview(value: Any, limit: int = 160) -> str:
    text = str(value).replace("\n", " ⏎ ")
    return text if len(text) <= limit else text[:limit] + "…"


def _diff_stats(diff: str) -> tuple[int, int]:
    """从 unified diff 里数增删行，给终端一个 +N/−N。"""
    added = sum(
        1 for line in diff.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )
    removed = sum(
        1 for line in diff.splitlines()
        if line.startswith("-") and not line.startswith("---")
    )
    return added, removed


class ConsoleSink:
    """CLI 的事件消费者。

    Args:
        stream: True 时按 token 增量打印；False 时只打整段（``--quiet``）。
    """

    def __init__(self, console: Console, *, stream: bool = True) -> None:
        self.console = console
        self.stream = stream
        self._mid_line = False

    def emit(self, event: Event) -> None:
        handler = getattr(self, f"_on_{event.type.replace('.', '_')}", None)
        if handler is not None:
            handler(event.data)

    # ------------------------------------------------------------------ #
    def _on_msg_delta(self, data: dict) -> None:
        text = data.get("text")
        if text and self.stream:
            self.console.print(text, end="", markup=False, highlight=False)
            self._mid_line = True

    def _on_msg_completed(self, data: dict) -> None:
        if self._mid_line:
            self.console.print()
            self._mid_line = False
            return
        text = data.get("text") or ""
        if text and not self.stream and not data.get("tool_calls"):
            self.console.print(text, markup=False, highlight=False)

    def _on_tool_call(self, data: dict) -> None:
        line = Text("⚙ ")
        line.append(str(data.get("name")), style="cyan")
        line.append(" " + _preview(data.get("args", {}), 200), style="dim")
        self.console.print(line)

    def _on_tool_result(self, data: dict) -> None:
        ok = bool(data.get("ok"))
        line = Text("  ")
        line.append("✓" if ok else "✗", style="green" if ok else "red")
        line.append(" " + _preview(data.get("output")), style="dim")
        if data.get("duration_ms") is not None:
            line.append(f"  {data['duration_ms']}ms", style="dim")
        self.console.print(line)

    def _on_artifact_created(self, data: dict) -> None:
        diff = str(data.get("diff") or "")
        added, removed = _diff_stats(diff)
        line = Text("  ")
        line.append(f"📄 {data.get('path')}", style="magenta")
        line.append(f"  +{added}/-{removed}", style="dim")
        self.console.print(line)

    # ------------------------------------------------------------------ #
    # 人机交互（M2）
    # ------------------------------------------------------------------ #
    def _on_approval_requested(self, data: dict) -> None:
        lines = [f"原因：{data.get('reason') or '需要确认'}"]
        for call in data.get("calls") or []:
            lines.append(f"· {call.get('name')}({_preview(call.get('args'), 200)})")
        lines.append("")
        lines.append("批准：agent resume <run_id> --approve")
        lines.append("拒绝：agent resume <run_id> --deny")
        self.console.print(
            Panel("\n".join(lines), title="[yellow]⚠ 需要审批", border_style="yellow")
        )

    def _on_approval_resolved(self, data: dict) -> None:
        ok = data.get("status") == "approved"
        line = Text("  ")
        line.append("✓ 已批准" if ok else "✗ 已拒绝", style="green" if ok else "red")
        line.append(f"  {data.get('reason') or ''}", style="dim")
        self.console.print(line)

    def _on_ask_requested(self, data: dict) -> None:
        self.console.print(
            Panel(
                str(data.get("question") or ""),
                title="[cyan]❓ agent 在问你",
                border_style="cyan",
            )
        )
        self.console.print('[dim]回答：agent resume <run_id> --answer "..."[/dim]')

    def _on_ask_resolved(self, data: dict) -> None:
        line = Text("  ")
        line.append("💬 已回答", style="cyan")
        line.append(f"  {_preview(data.get('answer'), 120)}", style="dim")
        self.console.print(line)

    # ------------------------------------------------------------------ #
    # 扇出（M3）
    # ------------------------------------------------------------------ #
    def _on_fanout_planned(self, data: dict) -> None:
        subtasks = data.get("subtasks") or []
        line = Text("⤴ ")
        line.append(f"拆成 {len(subtasks)} 路并发", style="cyan")
        self.console.print(line)
        for index, subtask in enumerate(subtasks, 1):
            self.console.print(Text(f"   {index}. {subtask}", style="dim"))

    def _on_worker_result(self, data: dict) -> None:
        line = Text("  ")
        line.append(f"├ [{data.get('index')}] ", style="dim")
        line.append(_preview(data.get("subtask"), 40), style="cyan")
        line.append(" → " + _preview(data.get("text"), 110), style="dim")
        if data.get("duration_ms") is not None:
            line.append(f"  {data['duration_ms']}ms", style="dim")
        self.console.print(line)

    def _on_fanout_joined(self, data: dict) -> None:
        self.console.print(
            Text(f"  └ 收齐 {data.get('count')} 路结论，汇总中…", style="dim")
        )
