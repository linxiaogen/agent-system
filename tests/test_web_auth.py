"""可写 Web 的闸门：没口令 = 全关，有口令 = 登录后才放行。

这条边界比功能重要：``POST /api/runs`` 会起子进程跑 agent，而 agent 能执行任意命令。
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.web import auth, runner
from server.web.app import app

PASSWORD = "let-me-in-please"


def _write_run(log_dir: Path, run_id: str, mode: str, last_type: str) -> None:
    """造一份最小日志：run.started(mode) + 一个终态事件。"""
    events = [
        {
            "run_id": run_id,
            "seq": 1,
            "ts": "2026-12-10T00:00:00+00:00",
            "type": "run.started",
            "data": {"mode": mode, "task": "t"},
        },
        {"run_id": run_id, "seq": 2, "ts": "2026-12-10T00:00:01+00:00", "type": last_type, "data": {}},
    ]
    text = "\n".join(json.dumps(event) for event in events) + "\n"
    (log_dir / f"{run_id}.jsonl").write_text(text, encoding="utf-8")


@pytest.fixture()
def client() -> TestClient:
    auth._fails.clear()
    return TestClient(app)


@pytest.fixture()
def no_password(monkeypatch) -> None:
    monkeypatch.delenv("AGENT_WEB_PASSWORD", raising=False)


@pytest.fixture()
def with_password(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_WEB_PASSWORD", PASSWORD)


# --------------------------------------------------------------------------- #
# 没配口令：写接口整体关闭
# --------------------------------------------------------------------------- #
def test_session_reports_readonly_without_password(client: TestClient, no_password: None) -> None:
    payload = client.get("/api/auth/session").json()
    assert payload == {"write_enabled": False, "authenticated": False}


def test_write_endpoints_are_closed_without_password(client: TestClient, no_password: None) -> None:
    assert client.post("/api/runs", json={"task": "x"}).status_code == 403
    assert client.post("/api/runs/r1/resume", json={"approve": True}).status_code == 403
    assert client.post("/api/runs/r1/cancel").status_code == 403


def test_login_is_refused_without_password(client: TestClient, no_password: None) -> None:
    assert client.post("/api/auth/login", json={"password": "whatever"}).status_code == 403


# --------------------------------------------------------------------------- #
# 有口令：登录换 cookie
# --------------------------------------------------------------------------- #
def test_login_flow_unlocks_write_endpoints(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    (tmp_path / "ws").mkdir()

    assert client.post("/api/runs", json={"task": "x"}).status_code == 401

    wrong = client.post("/api/auth/login", json={"password": "nope"})
    assert wrong.status_code == 401

    ok = client.post("/api/auth/login", json={"password": PASSWORD})
    assert ok.status_code == 200
    assert auth.COOKIE in client.cookies

    assert client.get("/api/auth/session").json()["authenticated"] is True

    spawned: dict = {}

    def fake_start(**kwargs):
        spawned.update(kwargs)
        return SimpleNamespace(pid=4242)

    monkeypatch.setattr(runner, "start_run", fake_start)
    created = client.post("/api/runs", json={"task": "修一下", "workspace": "ws"})
    assert created.status_code == 200, created.text
    assert created.json()["pid"] == 4242
    assert spawned["task"] == "修一下"
    assert spawned["workspace"] == (tmp_path / "ws").resolve()


def test_login_is_rate_limited(client: TestClient, with_password: None) -> None:
    for _ in range(5):
        assert client.post("/api/auth/login", json={"password": "bad"}).status_code == 401
    assert client.post("/api/auth/login", json={"password": "bad"}).status_code == 429
    # 就算这次给对，窗口内也该继续被挡
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 429


def test_expired_token_is_rejected(with_password: None) -> None:
    assert auth.verify_token(auth.issue_token(now=0)) is False
    assert auth.verify_token(auth.issue_token()) is True
    assert auth.verify_token("garbage") is False
    assert auth.verify_token(None) is False


# --------------------------------------------------------------------------- #
# 参数与状态校验
# --------------------------------------------------------------------------- #
def test_workspace_must_stay_under_root(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path / "root"))
    (tmp_path / "root").mkdir()
    (tmp_path / "outside").mkdir()
    client.post("/api/auth/login", json={"password": PASSWORD})

    escaped = client.post("/api/runs", json={"task": "x", "workspace": "../outside"})
    assert escaped.status_code == 400
    assert "之下" in escaped.json()["detail"]


def test_resume_needs_exactly_one_decision(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path
) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "r1.jsonl").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("AGENT_LOG_DIR", str(log_dir))
    client.post("/api/auth/login", json={"password": PASSWORD})

    both = client.post("/api/runs/r1/resume", json={"approve": True, "deny": True})
    assert both.status_code == 400
    neither = client.post("/api/runs/r1/resume", json={})
    assert neither.status_code == 400


def test_run_id_traversal_is_blocked(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path
) -> None:
    """真机事故：Windows 上 %5C 能过路由，run_id 被拼进日志路径造成任意写。

    修法是白名单校验；这里确认穿越请求被挡在门外，且没有文件被写出去。
    """
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    monkeypatch.setenv("AGENT_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    client.post("/api/auth/login", json={"password": PASSWORD})

    evil = "..%5C..%5Cpwned"
    for method, path in (
        ("post", f"/api/runs/{evil}/resume"),
        ("post", f"/api/runs/{evil}/cancel"),
        ("get", f"/api/runs/{evil}"),
        ("get", f"/api/runs/{evil}/events"),
        ("get", f"/api/runs/{evil}/history"),
    ):
        response = getattr(client, method)(path, **({"json": {"approve": True}} if method == "post" else {}))
        assert response.status_code == 404, f"{method} {path} -> {response.status_code}"

    assert not (tmp_path.parent / "pwned.resume.out").exists()
    assert not (tmp_path / "pwned.resume.out").exists()


def test_runner_workdir_is_cwd_not_module_path(tmp_path: Path, monkeypatch) -> None:
    """子进程的 cwd 必须跟着进程 cwd，不能从 __file__ 推。

    容器里正常 pip install 后模块在 site-packages，从 __file__ 推会让子进程
    往 site-packages 里 mkdir data/ → PermissionError（真机踩过）。
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_HOME", raising=False)
    assert runner._workdir() == tmp_path.resolve()

    monkeypatch.setenv("AGENT_HOME", str(tmp_path / "home"))
    assert runner._workdir() == (tmp_path / "home").resolve()


def test_chat_endpoint_guards(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path
) -> None:
    """接着聊：只有 run 模式、已结束、没在跑的时候才放行。"""
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    monkeypatch.setenv("AGENT_LOG_DIR", str(log_dir))
    client.post("/api/auth/login", json={"password": PASSWORD})

    _write_run(log_dir, "run-ok", "run", "run.finished")
    _write_run(log_dir, "run-fan", "fanout", "run.finished")
    _write_run(log_dir, "run-wait", "run", "run.paused")

    captured: dict = {}

    def fake_chat(run_id: str, text: str) -> SimpleNamespace:
        captured.update(run_id=run_id, text=text)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(runner, "start_chat", fake_chat)

    ok = client.post("/api/runs/run-ok/message", json={"text": "接着说"})
    assert ok.status_code == 200, ok.text
    assert captured == {"run_id": "run-ok", "text": "接着说"}

    assert client.post("/api/runs/run-fan/message", json={"text": "x"}).status_code == 400
    assert client.post("/api/runs/run-wait/message", json={"text": "x"}).status_code == 409
    assert client.post("/api/runs/nope/message", json={"text": "x"}).status_code == 404
    assert client.post("/api/runs/run-ok/message", json={"text": ""}).status_code == 422


def test_valid_run_id_rules() -> None:
    from server.obs import is_valid_run_id

    assert is_valid_run_id("20261210-035004-712b43")
    assert is_valid_run_id("abc_1.2-3")
    for bad in ("", None, "..", "../x", "a/b", "a\\b", "..\\..\\x", "x" * 65):
        assert not is_valid_run_id(bad), bad


def test_cancel_running_elsewhere_is_409(client: TestClient, with_password: None) -> None:
    client.post("/api/auth/login", json={"password": PASSWORD})
    assert client.post("/api/runs/not-running/cancel").status_code == 409


def test_unsupported_mode_rejected(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    client.post("/api/auth/login", json={"password": PASSWORD})
    response = client.post("/api/runs", json={"task": "x", "mode": "bogus"})
    assert response.status_code == 400
    assert "不支持的 mode" in response.json()["detail"]


@pytest.mark.parametrize(
    ("mode", "n"),
    [("fanout", 9), ("team", 5), ("team", 0)],
)
def test_mode_concurrency_limits(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path, mode: str, n: int
) -> None:
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    client.post("/api/auth/login", json={"password": PASSWORD})
    response = client.post("/api/runs", json={"task": "x", "mode": mode, "n": n})
    assert response.status_code == 400, response.text
    assert "并发路数" in response.json()["detail"]


@pytest.mark.parametrize(("mode", "n"), [("run", None), ("fanout", 2), ("team", 3)])
def test_each_mode_spawns_with_right_argv(
    client: TestClient, with_password: None, monkeypatch, tmp_path: Path, mode: str, n
) -> None:
    """Web 只是编排进程：真正跑图的是 CLI 子进程，argv 必须拼对。"""
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    client.post("/api/auth/login", json={"password": PASSWORD})

    captured: dict = {}
    fake = SimpleNamespace(pid=1)

    def fake_start(**kwargs):
        captured.update(kwargs)
        return fake

    monkeypatch.setattr(runner, "start_run", fake_start)
    body = {"task": "跑一下", "mode": mode}
    if n is not None:
        body["n"] = n
    response = client.post("/api/runs", json=body)

    assert response.status_code == 200, response.text
    assert captured["mode"] == mode
    if n is not None:
        assert captured["n"] == n
    else:
        assert captured["n"] is None


@pytest.mark.parametrize("mode", ["run", "team", "fanout"])
def test_selected_files_reach_the_cli_without_starting_a_model(client, with_password, monkeypatch, tmp_path, mode):
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT", str(tmp_path))
    (tmp_path / "source code.py").touch()
    captured = []

    def fake_spawn(run_id, argv, kind):
        captured.extend(argv)
        return SimpleNamespace(pid=1)

    monkeypatch.setattr(runner, "_spawn", fake_spawn)
    client.post("/api/auth/login", json={"password": PASSWORD})
    response = client.post("/api/runs", json={"task": "调研", "mode": mode, "selected_files": ["source code.py"]})
    if mode == "fanout":
        assert response.status_code == 400 and not captured
    else:
        assert response.is_success, response.text
        assert "--file=source code.py" in captured
