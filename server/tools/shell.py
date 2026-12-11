"""Shell 工具。

M0 的边界：
- 只允许在 workspace 里执行
- 强制超时
- stdout / stderr 各自截断，避免一次 ``cat`` 把上下文吃光
- 非零退出码不抛异常：把 exit_code 明确回给模型，它才知道该修

返回 ``(content, artifact)``：``artifact`` 里的 ``exit_code`` / ``duration_ms``
会被翻译层变成 ``tool.result`` 事件，UI 不必去正则里抠退出码。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from langchain_core.tools import BaseTool, tool

from server.tools.base import elapsed_ms, fail, truncate

_OUTPUT_LIMIT = 8_000

#: 不下发给子进程的变量：agent 能跑任意命令，一条 `env` 就能把密钥读出来再写进
#: 总结里（审计发现的）。子进程不需要这些——调用 LLM 的是 agent 进程本身。
_SECRET_ENV = ("LLM_API_KEY", "AGENT_WEB_PASSWORD")


def subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    for name in _SECRET_ENV:
        env.pop(name, None)
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def build_shell_tools(workspace: str, default_timeout: int = 120) -> list[BaseTool]:
    root = Path(workspace).resolve()

    @tool(response_format="content_and_artifact")
    def run_command(command: str, timeout: int = 120):
        """在工作区执行一条 shell 命令，返回退出码和输出。

        用来跑测试、看目录、执行脚本。不要用它做交互式命令（如 vim、python 交互模式）。
        非零退出码表示命令失败，输出里会有错误信息。

        Args:
            command: 要执行的命令，例如 "python -m pytest -q"。
            timeout: 超时秒数，默认 120。
        """
        start = time.perf_counter()
        limit = max(1, min(int(timeout), int(default_timeout)))
        # 让 agent 的 shell 用「和 agent 自己同一个解释器」：否则 venv 里的
        # pytest / 依赖在子进程中看不见，会得到莫名其妙的 ModuleNotFoundError。
        env = subprocess_env()
        try:
            proc = subprocess.run(  # noqa: S602 - 这是 agent 的核心能力
                command,
                shell=True,
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=limit,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
        except subprocess.TimeoutExpired:
            return fail(
                f"ERROR: 命令超过 {limit}s 未完成，已终止：{command}",
                start,
                command=command,
                timed_out=True,
            )
        except OSError as exc:
            return fail(f"ERROR: 命令无法执行：{exc}", start, command=command)

        parts = [f"exit_code: {proc.returncode}"]
        if proc.stdout.strip():
            parts.append("--- stdout ---\n" + truncate(proc.stdout.rstrip(), _OUTPUT_LIMIT))
        if proc.stderr.strip():
            parts.append("--- stderr ---\n" + truncate(proc.stderr.rstrip(), _OUTPUT_LIMIT))
        if not proc.stdout.strip() and not proc.stderr.strip():
            parts.append("(无输出)")

        content = "\n".join(parts)
        artifact = {
            "command": command,
            "exit_code": proc.returncode,
            "timed_out": False,
            "duration_ms": elapsed_ms(start),
            "ok": proc.returncode == 0,
        }
        if proc.returncode == 0:
            return content, artifact
        # 失败时 content 不一定是 ERROR: 前缀，但 artifact.ok 已经说明真相
        return content, artifact

    return [run_command]


def python_cmd() -> str:
    """当前解释器，方便工具描述里举例。"""
    return sys.executable
