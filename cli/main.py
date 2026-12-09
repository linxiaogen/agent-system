"""CLI：M0 的唯一交互面。

它直接调图（不走 HTTP），和将来的 Web 共用同一套 graph + tools + logger。
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import typer
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from rich.console import Console
from rich.panel import Panel

from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import RunLogger, new_run_id
from server.tools import build_default_tools

# Windows 控制台默认是 GBK，中文会变乱码。强制 UTF-8 输出。
if sys.platform == "win32":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001 - 被重定向到管道时可能不支持
            pass

load_dotenv()

app = typer.Typer(add_completion=False, help="LangGraph agent system (M0)")
console = Console()


# --------------------------------------------------------------------------- #
# 模型
# --------------------------------------------------------------------------- #
def make_model(override: str | None = None) -> Any:
    """按环境变量构造一个 OpenAI 兼容的聊天模型。"""
    api_key = os.getenv("LLM_API_KEY")
    if not api_key:
        console.print(
            Panel(
                "缺少 LLM_API_KEY。\n\n"
                "把 .env.example 复制成 .env，填上 LLM_API_KEY / LLM_BASE_URL / LLM_MODEL 再试。",
                title="[red]未配置模型",
                border_style="red",
            )
        )
        raise typer.Exit(code=2)

    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=override or os.getenv("LLM_MODEL", "deepseek-chat"),
        api_key=api_key,
        base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1"),
        temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
        timeout=120,
        max_retries=2,
    )


# --------------------------------------------------------------------------- #
# 渲染
# --------------------------------------------------------------------------- #
def _preview(value: Any, limit: int = 160) -> str:
    text = str(value).replace("\n", " ⏎ ")
    return text if len(text) <= limit else text[:limit] + "…"


def _render_update(node: str, update: dict) -> None:
    messages = update.get("messages") or []
    for message in messages:
        if isinstance(message, AIMessage) and message.tool_calls:
            for call in message.tool_calls:
                console.print(
                    f"[cyan]⚙ {call['name']}[/cyan]"
                    f" [dim]{_preview(call.get('args', {}), 200)}[/dim]"
                )
        elif message.type == "tool":
            ok = not str(message.content).startswith("ERROR:")
            mark = "[green]✓[/green]" if ok else "[red]✗[/red]"
            console.print(f"  {mark} [dim]{_preview(message.content)}[/dim]")


def _usage_of(update: dict) -> dict:
    for message in update.get("messages") or []:
        usage = getattr(message, "usage_metadata", None)
        if usage:
            return dict(usage)
    return {}


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
async def _run(
    task: str,
    workspace: Path,
    max_steps: int,
    model: Any,
    *,
    stream: bool = True,
) -> dict:
    run_id = new_run_id()
    logger = RunLogger(run_id)
    tools = build_default_tools(str(workspace), shell_timeout=int(os.getenv("SHELL_TIMEOUT", "120")))
    graph = build_agent(model=model, tools=tools, checkpointer=MemorySaver(), logger=logger)

    config = {
        "configurable": {"thread_id": run_id},
        "recursion_limit": max_steps * 2 + 4,
    }
    inputs = initial_state(workspace=str(workspace), max_steps=max_steps)
    inputs["messages"] = [HumanMessage(content=task)]

    logger.log("run.started", task=task, workspace=str(workspace),
               model=getattr(model, "model_name", "?"), max_steps=max_steps)

    console.print(f"[dim]run_id={run_id}  workspace={workspace}[/dim]\n")
    console.print(Panel(task, title="任务", border_style="blue"))

    usage_total: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    final_text = ""
    printed_delta = False

    try:
        async for mode, payload in graph.astream(
            inputs, config=config, stream_mode=["messages", "updates"]
        ):
            if mode == "messages":
                chunk, _meta = payload
                # messages 流里不只有 AI token，ToolMessage 也会混进来；
                # 工具输出由 updates 分支渲染，这里只打模型增量。
                if not isinstance(chunk, AIMessageChunk):
                    continue
                text = chunk.content
                if stream and isinstance(text, str) and text:
                    console.print(text, end="", highlight=False, markup=False)
                    printed_delta = True
                continue

            # mode == "updates"
            if printed_delta:
                console.print()
                printed_delta = False
            for node, update in (payload or {}).items():
                if not isinstance(update, dict):
                    continue
                if node == "agent":
                    usage = _usage_of(update)
                    for key in usage_total:
                        usage_total[key] += int(usage.get(key, 0) or 0)
                _render_update(node, update)
                for message in update.get("messages") or []:
                    if isinstance(message, AIMessage) and not message.tool_calls:
                        final_text = str(message.content or "")
    except KeyboardInterrupt:
        console.print("\n[yellow]已中断[/yellow]")
        logger.log("run.interrupted")
        raise typer.Exit(code=130)
    finally:
        logger.log("run.finished", usage=usage_total)
        logger.close()

    console.print()
    if final_text:
        console.print(Panel(final_text, title="结论", border_style="green"))
    console.print(
        f"[dim]tokens: in={usage_total['input_tokens']} out={usage_total['output_tokens']}"
        f" total={usage_total['total_tokens']}  日志: {logger.path}[/dim]"
    )
    return {"run_id": run_id, "final": final_text, "usage": usage_total, "log": str(logger.path)}


@app.command()
def run(
    task: str = typer.Argument(..., help="要 agent 完成的任务"),
    workspace: Path = typer.Option(Path.cwd(), "--workspace", "-w", help="工作目录"),
    max_steps: int = typer.Option(30, "--max-steps", "-m", help="模型调用轮数上限"),
    model: str | None = typer.Option(None, "--model", help="覆盖 LLM_MODEL"),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="不打印流式 token"),
) -> None:
    """在一个工作区里跑一个任务。"""
    ws = workspace.resolve()
    if not ws.exists():
        console.print(f"[red]工作目录不存在：{ws}[/red]")
        raise typer.Exit(code=2)
    asyncio.run(_run(task, ws, max_steps, make_model(model), stream=not quiet))


@app.command()
def doctor() -> None:
    """检查环境配置是否齐备。"""
    load_dotenv(override=True)
    rows = [
        ("python", sys.version.split()[0]),
        ("LLM_BASE_URL", os.getenv("LLM_BASE_URL", "[red]未设置[/red]")),
        ("LLM_MODEL", os.getenv("LLM_MODEL", "[red]未设置[/red]")),
        ("LLM_API_KEY", "已设置" if os.getenv("LLM_API_KEY") else "[red]未设置[/red]"),
        ("LANGSMITH_TRACING", os.getenv("LANGSMITH_TRACING", "off")),
    ]
    try:
        from importlib.metadata import version

        rows.append(("langgraph", version("langgraph")))
        rows.append(("langchain-core", version("langchain-core")))
    except Exception as exc:  # noqa: BLE001
        rows.append(("langgraph", f"[red]导入失败: {exc}[/red]"))

    console.print(Panel("\n".join(f"{k:<18}{v}" for k, v in rows), title="环境"))
    if not os.getenv("LLM_API_KEY"):
        raise typer.Exit(code=2)


def main() -> None:  # pragma: no cover - 入口
    app()


if __name__ == "__main__":
    main()
