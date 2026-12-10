"""上公网前的三条边界，各自回归。

1. 走 HTTPS 时会话 cookie 必须带 `Secure`（否则票据会跟着明文请求发出去）；
2. 登录失败表必须有界（公网长期被扫，按 IP 累积的 dict 不能只增不减）；
3. 同时跑的子进程必须有上限（否则登录用户能无限 spawn）。
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from server.web import auth, runner
from server.web.app import app

PASSWORD = "let-me-in-too"


@pytest.fixture()
def client(monkeypatch) -> TestClient:
    monkeypatch.setenv("AGENT_WEB_PASSWORD", PASSWORD)
    auth._fails.clear()
    runner._PROCS.clear()
    return TestClient(app)


# --------------------------------------------------------------------------- #
# 1. Secure cookie
# --------------------------------------------------------------------------- #
def test_cookie_is_secure_behind_https(client: TestClient) -> None:
    response = client.post(
        "/api/auth/login",
        json={"password": PASSWORD},
        # 反代到应用这一段是明文，真实协议只看这个头
        headers={"x-forwarded-proto": "https"},
    )
    assert response.status_code == 200
    assert "secure" in response.headers["set-cookie"].lower()


def test_cookie_stays_usable_on_plain_http(client: TestClient) -> None:
    """本地 http 不能带 Secure——带了浏览器就不回传，登录直接失效。"""
    response = client.post("/api/auth/login", json={"password": PASSWORD})
    assert response.status_code == 200
    assert "secure" not in response.headers["set-cookie"].lower()


def test_forwarded_proto_uses_leftmost_value(client: TestClient) -> None:
    """多级代理时最左边才是客户端真实协议：`http, https` 说明客户端走的是 http，
    不能被后面的 https 骗成 Secure（那样 cookie 反而会被浏览器丢掉）。"""
    response = client.post(
        "/api/auth/login",
        json={"password": PASSWORD},
        headers={"x-forwarded-proto": "http, https"},
    )
    assert response.status_code == 200
    assert "secure" not in response.headers["set-cookie"].lower()


# --------------------------------------------------------------------------- #
# 2. 失败表有界
# --------------------------------------------------------------------------- #
def test_failure_table_drops_expired_entries() -> None:
    now = time.time()
    auth._fails.clear()
    for index in range(auth._MAX_TRACKED_CLIENTS + 500):
        auth._fails[f"10.0.{index // 256}.{index % 256}"] = [now - 10_000]  # 全部过期

    auth._prune_fails(now)

    assert auth._fails == {}


def test_failure_table_keeps_recent_entries() -> None:
    now = time.time()
    auth._fails.clear()
    for index in range(auth._MAX_TRACKED_CLIENTS + 10):
        auth._fails[f"10.1.0.{index}"] = [now]

    auth._prune_fails(now)

    # 还在窗口内的记录不能丢，否则限流会被清空
    assert len(auth._fails) == auth._MAX_TRACKED_CLIENTS + 10


# --------------------------------------------------------------------------- #
# 3. 并发上限
# --------------------------------------------------------------------------- #
def _alive() -> SimpleNamespace:
    return SimpleNamespace(poll=lambda: None)


def _exited() -> SimpleNamespace:
    return SimpleNamespace(poll=lambda: 0)


def test_active_count_ignores_exited_processes() -> None:
    runner._PROCS.clear()
    runner._PROCS["a"] = runner.Handle("a", 1, "run", time.time(), _alive())
    runner._PROCS["b"] = runner.Handle("b", 2, "run", time.time(), _exited())

    assert runner.active_count() == 1


def test_spawn_refuses_when_saturated(client: TestClient, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("AGENT_MAX_RUNS", "1")
    monkeypatch.chdir(tmp_path)
    runner._PROCS["busy"] = runner.Handle("busy", 1, "run", time.time(), _alive())

    with pytest.raises(runner.CapacityError):
        runner.start_run(task="x", workspace=tmp_path, run_id="fresh-run", mode="run")


def test_capacity_error_becomes_429(client: TestClient, monkeypatch) -> None:
    """上限触顶要在 HTTP 层给 429，而不是 500——前端要能区分"等一会"和"坏了"。"""
    assert client.post("/api/auth/login", json={"password": PASSWORD}).status_code == 200

    def boom(**_: object) -> None:
        raise runner.CapacityError("同时在跑的 run 已达上限（1）")

    monkeypatch.setattr(runner, "start_run", boom)

    response = client.post("/api/runs", json={"task": "随便", "mode": "run"})

    assert response.status_code == 429
    assert "上限" in response.json()["detail"]
