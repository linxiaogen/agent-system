"""可写 Web 的闸门：没口令 = 全关，有口令 = 登录后才放行。

这条边界比功能重要：``POST /api/runs`` 会起子进程跑 agent，而 agent 能执行任意命令。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.web import auth, runner
from server.web.app import app

PASSWORD = "let-me-in-please"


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
    client: TestClient, with_password: None
) -> None:
    client.post("/api/auth/login", json={"password": PASSWORD})
    both = client.post("/api/runs/r1/resume", json={"approve": True, "deny": True})
    assert both.status_code in {400, 409}
    neither = client.post("/api/runs/r1/resume", json={})
    assert neither.status_code in {400, 409}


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
