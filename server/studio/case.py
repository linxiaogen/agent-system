"""Isolated editable case, immutable JS versions, and independent verification."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from langchain_core.tools import tool

from server.tools.base import unified_diff
from server.tools.ask import build_ask_tools
from server.tools.fs import build_fs_tools
from server.tools.history import recall_tool_result
from server.studio.rules import Handbook

ASSETS = Path(__file__).with_name("assets")
TASK = "修复打砖块重复计分。连续两帧接触同一块砖只得 10 分，保留键盘操作和重新开始行为。"
PROMPT = """你是打砖块项目的工程 Agent。在独立案例副本中工作。
先使用 verify_game 复现，再 read_file 查看 game.js、edit_file 精确修改，最后 verify_game 验证。
game.js 是浏览器和验收器共用的规则文件。维持 newGame、hitBrick、movePaddle 三个接口。
验收有结果后，用简短中文报告改动和验证结果。"""


def workspace_for(run_id: str) -> Path:
    root = Path(os.getenv("AGENT_WORKSPACE_ROOT", ".")).resolve()
    return root / ".studio-work" / run_id


def prepare(run_id: str, *, challenge: bool = False) -> Path:
    workspace = workspace_for(run_id)
    workspace.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(ASSETS / ("challenge.js" if challenge else "game.js"), workspace / "game.js")
    return workspace


def verify(source: str, problem: dict | None = None) -> list[dict]:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("实时案例验收需要 Node.js。")
    if len(source.encode("utf-8")) > 64_000:
        raise ValueError("案例文件超过 64 KB")
    command = [node, "--max-old-space-size=48", str(ASSETS / "verify.cjs")]
    if problem:
        command.append(problem["sequence"])
    process = subprocess.run(
        command,
        input=source, encoding="utf-8", capture_output=True, timeout=5, check=True,
        env={k: os.environ[k] for k in ("SystemRoot", "WINDIR") if k in os.environ},
    )
    checks = json.loads(process.stdout)
    if problem:
        steps = [c for c in checks if c["id"].startswith("collision-")]
        for step, expected in zip(steps, problem["expected"], strict=True):
            step.update(expected=expected, ok=step["actual"] == expected)
    return checks


def case_tools(workspace: Path, handbook: Handbook | None = None, bus=None, *, dispatch: bool = False, problem=None):
    @tool
    def verify_game() -> str:
        """运行独立行为验收，返回各用例期望值与实测值。"""
        checks = verify((workspace / "game.js").read_text(encoding="utf-8"), problem)
        status = "PASS" if all(c["ok"] for c in checks) else "ERROR: 用例失败"
        return status + "\n" + json.dumps(checks, ensure_ascii=False)

    if dispatch:
        return [*build_fs_tools(str(workspace), editable_file="game.js"), verify_game]
    files = [t for t in build_fs_tools(str(workspace)) if t.name in {"read_file", "edit_file"}]
    tools = [*files, verify_game, recall_tool_result, *build_ask_tools()]
    if handbook is not None:
        @tool
        async def search_rules(question: str) -> str:
            """检索本次打砖块运行冻结的规则，返回原文、条款编号和行号。"""
            result = handbook.search(question[:500])
            bus.log("rules.retrieved", search=result)
            ids = ",".join(h["id"] for h in result["hits"])
            header = (f"规则 {result['revision']} §{ids} 问题 {result['query_id']}"
                      if ids else "本次检索未命中手册条款，没有可引用的条款编号。")
            return header + "\n" + json.dumps(result, ensure_ascii=False)

        tools.append(search_rules)
    return tools


class Capture:
    """Read after a tool batch settles, before the next model call or budget stop."""

    def __init__(self, workspace, bus, previous: str | None = None, verified: bool = False):
        self.workspace = workspace
        self.bus = bus
        self.previous = previous
        self.verified = verified

    async def __call__(self, state):
        source = (self.workspace / "game.js").read_text(encoding="utf-8")
        if source == self.previous and self.verified:
            return
        version = hashlib.sha256(source.encode()).hexdigest()
        prior = self.previous
        if source != prior:
            self.bus.log("workspace.version", version=version, source=source, path="game.js",
                         parent=hashlib.sha256(prior.encode()).hexdigest() if prior is not None else None,
                         diff=unified_diff("game.js", prior, source) if prior is not None else "")
            self.previous = source
            self.verified = False
        checks = await asyncio.to_thread(verify, source, state.get("problem"))
        self.bus.log("verification.finished", version=version, suite="breakout-v1", checks=checks)
        self.verified = True
