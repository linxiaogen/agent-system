"""Web 侧的子进程注册表：只该记住"还活着"或"刚退出"的 run。

以前 ``_PROCS`` 只增不减，进程退出几十分钟后 ``is_known()`` 还说是 Web 起的，
于是查一个已经不存在的 run 返回 200 running 而不是 404，SSE 也会空等。
"""

from __future__ import annotations

import time

from server.web import runner


class _DeadProc:
    """假的 Popen：poll() 直接返回退出码。"""

    def poll(self) -> int:
        return 1


def test_finished_handle_is_pruned_after_grace(monkeypatch) -> None:
    monkeypatch.setattr(runner, "_PROCS", {})

    handle = runner.Handle(
        run_id="run-gone",
        pid=1,
        kind="run",
        started_at=0.0,
        proc=_DeadProc(),  # type: ignore[arg-type]
    )
    runner._PROCS["run-gone"] = handle

    # 刚退出：还在宽限期内，算"知道"（日志可能还在 flush）
    assert runner.is_known("run-gone") is True

    # 超过宽限期：回收，再查就是"不知道"
    handle.exited_at = time.monotonic() - runner._PRUNE_GRACE_SECONDS - 1
    assert runner.is_known("run-gone") is False
    assert "run-gone" not in runner._PROCS


def test_running_handle_is_kept(monkeypatch) -> None:
    monkeypatch.setattr(runner, "_PROCS", {})

    class _LiveProc:
        def poll(self) -> None:
            return None

    runner._PROCS["run-live"] = runner.Handle(
        run_id="run-live",
        pid=2,
        kind="run",
        started_at=0.0,
        proc=_LiveProc(),  # type: ignore[arg-type]
    )
    assert runner.is_known("run-live") is True
    assert runner.is_running("run-live") is True
