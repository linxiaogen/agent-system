"""把 run 变成**子进程**：Web 只做编排，不亲自跑图。

为什么不在 Web 进程里直接跑图？三个理由：

1. CLI 仍然是唯一执行入口，不用把 ``_run`` 的逻辑复制一份进 Web；
2. 进程隔离：一个 run 崩了/被杀，Web 照样活着；
3. 事件本来就写在 ``data/logs/<run_id>.jsonl``，SSE 端点直接 tail 就行，
   不需要跨进程传事件。

所以这里只干三件事：拼 argv、起进程、把 stdout 落到 ``data/weblogs/`` 方便排查。
命令一律用列表传参（``shell=False``），任务文本不会变成 shell 注入。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from server.obs import is_valid_run_id
from server.studio.memory import DEFAULT_PROJECT

#: 仓库根：CLI 用 ``python -m cli.main`` 起，cwd 必须是这里（data/ 是相对路径）
#:
#: 注意**不能**用 ``Path(__file__).parents[2]`` 推：本地 ``-e`` 装时文件就在仓库里，
#: 推出来是对的；但容器里正常 ``pip install .`` 后文件在 site-packages，会推到
#: site-packages 去，子进程于是往那儿 ``mkdir data`` —— 直接 PermissionError（真机踩过）。
def _workdir() -> Path:
    """子进程的工作目录：跟 Web 进程同一个 cwd，可用 AGENT_HOME 覆盖。"""
    override = os.getenv("AGENT_HOME")
    return Path(override).resolve() if override else Path.cwd()


OUT_DIR = Path("data/weblogs")


@dataclass
class Handle:
    run_id: str
    pid: int
    kind: str
    started_at: float
    proc: subprocess.Popen
    #: 进程退出的时刻（惰性记录，用于回收 registry）
    exited_at: float | None = None


class CapacityError(RuntimeError):
    """同时在跑的 run 已经到顶。调用方（Web）把它翻译成 429。"""


def max_parallel() -> int:
    """同时最多几个子进程。登录用户能无限发起，没有上限就等于给自己开 fork 炸弹。"""
    try:
        return max(1, int(os.getenv("AGENT_MAX_RUNS", "4")))
    except ValueError:
        return 4


def active_count() -> int:
    """当前真在跑的进程数（已经退出的不算，否则上限会越跑越少）。"""
    _prune()
    return sum(1 for handle in _PROCS.values() if handle.proc.poll() is None)


_PROCS: dict[str, Handle] = {}

#: 子进程退出后再留这么久：日志可能还在 flush，办完就回收
_PRUNE_GRACE_SECONDS = 30.0


def _prune() -> None:
    """回收已经退出的 handle。

    ``_PROCS`` 以前只增不减：进程早就退出了，``is_known()`` 还一直说"这个 run
    是 Web 起的"，于是查一个已经不存在的 run 会返回 200 "running"，
    SSE 也会给它开绿灯然后空等。
    """
    now = time.monotonic()
    for run_id, handle in list(_PROCS.items()):
        if handle.proc.poll() is None:
            handle.exited_at = None
            continue
        if handle.exited_at is None:
            handle.exited_at = now
            continue
        if now - handle.exited_at > _PRUNE_GRACE_SECONDS:
            _PROCS.pop(run_id, None)


def workspace_root() -> Path:
    """允许跑 run 的根目录。默认仓库根，可用 AGENT_WORKSPACE_ROOT 改。"""
    return Path(os.getenv("AGENT_WORKSPACE_ROOT", ".")).resolve()


def resolve_workspace(raw: str | None) -> Path:
    """把请求里的 workspace 解析成**根目录之下**的真实路径。

    这条检查是 Web 侧的第二道闸：即使拿到了口令，也别想指到任意目录去跑命令。
    """
    root = workspace_root()
    target = (root / raw).resolve() if raw else root
    if target != root and root not in target.parents:
        raise ValueError(f"工作区必须在 {root} 之下")
    if not target.is_dir():
        raise ValueError(f"工作区不存在：{target}")
    return target


def _spawn(run_id: str, argv: list[str], kind: str) -> Handle:
    # 第二道闸：run_id 会拼进日志路径，即便调用方漏了校验，这里也不允许穿越
    if not is_valid_run_id(run_id):
        raise ValueError(f"非法 run_id：{run_id!r}")

    # 所有形态（run / fanout / team / studio / resume / chat）都从这里起进程，
    # 所以并发上限放在这一个收口处，不用在每个接口上各写一遍。
    limit = max_parallel()
    if active_count() >= limit:
        raise CapacityError(f"同时在跑的 run 已达上限（{limit}），等其中一个结束再发起")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    log_path = OUT_DIR / f"{run_id}.{kind}.out"
    # 文件句柄交给子进程持有；每 run 一个，进程结束由 OS 回收
    out = log_path.open("ab")
    proc = subprocess.Popen(
        argv,
        cwd=str(_workdir()),
        stdout=out,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
    )
    handle = Handle(run_id=run_id, pid=proc.pid, kind=kind, started_at=time.time(), proc=proc)
    _PROCS[run_id] = handle
    return handle


#: 每种模式允许的并发路数（run 没有这个概念）
MODE_LIMITS: dict[str, tuple[int, int] | None] = {
    "run": None,
    "fanout": (1, 8),
    "team": (1, 4),
}
MODE_DEFAULT_N = {"fanout": 3, "team": 2}


def start_studio(run_id: str, project: str = DEFAULT_PROJECT, *, dispatch: bool = False, challenge: bool = False) -> Handle:
    argv = [sys.executable, "-m", "cli.main", "studio", "--run-id", run_id, f"--project={project}"]
    if dispatch:
        argv.append("--dispatch")
    if challenge:
        argv.append("--challenge")
    return _spawn(run_id, argv, "studio")


def start_run(
    *,
    task: str,
    workspace: Path,
    run_id: str,
    mode: str = "run",
    n: int | None = None,
    selected_files: list[str] | None = None,
    attachment_ids: list[str] | None = None,
    model: str | None = None,
    evaluation: bool = False,
) -> Handle:
    """按模式拼 argv。任务文本作为单个参数传入，不会变成 shell 注入。"""
    if mode not in MODE_LIMITS:
        raise ValueError(f"不支持的 mode：{mode}")

    argv = [sys.executable, "-m", "cli.main", mode, task, "-w", str(workspace)]
    if model:
        argv.extend(["--model", model])
    if evaluation and mode == "run":
        argv.append("--no-workspace-context")
    for name in selected_files or []:
        argv.append(f"--file={name}")
    for key in attachment_ids or []:
        argv.append(f"--attachment={key}")
    if MODE_LIMITS[mode] is not None:
        argv += ["-n", str(n or MODE_DEFAULT_N.get(mode, 2))]
    argv += ["--run-id", run_id]
    return _spawn(run_id, argv, mode)


def resume_run(
    run_id: str,
    *,
    approve: bool = False,
    deny: bool = False,
    answer: str | None = None,
) -> Handle:
    argv = [sys.executable, "-m", "cli.main", "resume", run_id]
    if approve:
        argv.append("--approve")
    elif deny:
        argv.append("--deny")
    elif answer is not None:
        argv += ["--answer", answer]
    return _spawn(run_id, argv, "resume")


def start_chat(run_id: str, text: str, attachment_ids: list[str] | None = None) -> Handle:
    """在已有 run 的上下文里接着说一句。

    复用同一个 thread 的 checkpoint，所以历史、预算、workspace 都接着用——
    这不是"新 run"，日志也追加到同一个 jsonl。
    """
    argv = [sys.executable, "-m", "cli.main", "chat", run_id, text]
    argv.extend(f"--attachment={key}" for key in attachment_ids or [])
    return _spawn(run_id, argv, "chat")


def get(run_id: str) -> Handle | None:
    _prune()
    return _PROCS.get(run_id)


def is_running(run_id: str) -> bool:
    _prune()
    handle = _PROCS.get(run_id)
    return bool(handle and handle.proc.poll() is None)


def wait(run_id: str, timeout: float = 3.0) -> bool:
    """等子进程自己退出（最多 timeout 秒），退出返回 True。

    暂停在审批上的 run，进程会打印完提示再退出；前端在这之前点「批准」很容易
    撞上「还在跑」。给一点宽限期，比让用户重试友好。
    """
    handle = _PROCS.get(run_id)
    if handle is None:
        return True
    if handle.proc.poll() is not None:
        return True
    try:
        handle.proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return True


def is_known(run_id: str) -> bool:
    """这个 run_id 是 Web 起过的吗？（用于刚起、日志还没落盘时也给 SSE 开绿灯）

    进程退出超过 ``_PRUNE_GRACE_SECONDS`` 后就不算"知道"了——否则一个早就没了的
    run 会被一直当成"正在启动"，查它返回 200 running 而不是 404。
    """
    _prune()
    return run_id in _PROCS


def cancel(run_id: str) -> bool:
    _prune()
    handle = _PROCS.get(run_id)
    if handle is None or handle.proc.poll() is not None:
        return False
    handle.proc.terminate()
    try:
        handle.proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        handle.proc.kill()
        handle.proc.wait(timeout=5)
    return True
