"""Execute an exact pytest node in the selected workspace and retain its receipt."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from langchain_core.tools import tool

from server.tools.base import elapsed_ms, fail, truncate
from server.tools.materials import is_test, material_path
from server.tools.shell import subprocess_env


def outcome(reports, node_id, exit_code):
    if any(r["phase"] == "collect" and r["outcome"] == "failed" for r in reports):
        return "error"
    phases = {r["phase"]: r for r in reports if r["nodeid"] == node_id}
    if not phases:
        return "not_collected" if exit_code in {4, 5} else "error"
    if any(r["outcome"] == "failed" for key, r in phases.items() if key != "call"):
        return "error"
    if any(r["outcome"] == "skipped" or r["xfail"] for r in phases.values()):
        return "skipped"
    if phases.get("call", {}).get("outcome") == "failed":
        return "failed"
    if exit_code == 0 and all(
        phases.get(k, {}).get("outcome") == "passed"
        for k in ("setup", "call", "teardown")
    ):
        return "passed"
    return "error"


def build_test_tool(root: Path, selected_files: tuple[str, ...]):
    @tool(response_format="content_and_artifact")
    def run_test(node_id: str):
        """运行已选择的 Python 测试文件中的一个完整 pytest 用例编号（含所需参数 ID），返回可核对的执行记录。"""
        start = time.perf_counter()
        file, sep, test = node_id.partition("::")
        if (
            not sep
            or not test
            or file not in selected_files
            or not file.endswith(".py")
            or not is_test(Path(file))
            or file.startswith("-")
            or any(ch in node_id for ch in "\x00\r\n")
        ):
            return fail("ERROR: 需要已选择文件中的完整 pytest 用例编号", start)
        try:
            path = material_path(root, file)
        except (ValueError, OSError):
            return fail("ERROR: 测试文件路径已失效", start)
        if not path.is_file():
            return fail("ERROR: 测试文件不存在", start)
        with tempfile.TemporaryDirectory(prefix="workbench-pytest-") as tmp:
            receipt = Path(tmp) / "report.jsonl"
            argv = [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "server.tools.pytest_receipt",
                "-q",
                "--rootdir",
                str(root),
                "--basetemp",
                str(Path(tmp) / "work"),
                "--",
                node_id,
            ]
            env = subprocess_env()
            env.update(
                AGENT_PYTEST_REPORT=str(receipt),
                AGENT_PYTEST_NODE=node_id,
                PYTHONIOENCODING="utf-8",
            )
            try:
                proc = subprocess.run(
                    argv,
                    cwd=root,
                    env=env,
                    capture_output=True,
                    timeout=120,
                    encoding="utf-8",
                    errors="replace",
                )
                code = proc.returncode
                output = truncate((proc.stdout + proc.stderr).strip(), 12000)
                reports = (
                    [
                        json.loads(line)
                        for line in receipt.read_text(encoding="utf-8").splitlines()
                    ]
                    if receipt.exists()
                    else []
                )
                status = outcome(reports, node_id, code)
            except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
                code, output, status = None, str(exc), "error"
        evidence = {
            "kind": "test_run",
            "node_id": node_id,
            "command": argv,
            "exit_code": code,
            "status": status,
        }
        return (
            f"{node_id} · {status} · exit_code={code}\n{output}",
            {
                "ok": status == "passed",
                "evidence": evidence,
                "duration_ms": elapsed_ms(start),
            },
        )

    return run_test
