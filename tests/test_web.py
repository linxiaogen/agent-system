"""M6：只读回放 Web 层。

两件事要钉住：接口能正确读到 CLI 写下的东西，以及**确实没有写入口**
（能发起 run 的接口一个都不能有，否则审批机制没跟上就是 RCE）。
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import NullLogger
from server.store.checkpoints import open_checkpointer, thread_config
from server.tools import build_default_tools
from server.web.app import app
from tests.test_graph import ScriptedModel

client = TestClient(app)


def _event(run_id: str, seq: int, type_: str, **data) -> dict:
    return {
        "run_id": run_id,
        "seq": seq,
        "ts": "2026-12-10T00:00:00.000+00:00",
        "type": type_,
        "data": data,
    }


def _write_log(log_dir: Path, run_id: str, events: list[dict]) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / f"{run_id}.jsonl").open("w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")


@pytest.fixture()
def logs(tmp_path: Path, monkeypatch) -> Path:
    log_dir = tmp_path / "logs"
    monkeypatch.setenv("AGENT_LOG_DIR", str(log_dir))
    monkeypatch.setenv("AGENT_DB_PATH", str(tmp_path / "agent.db"))
    return log_dir


def test_list_runs_summarises_logs(logs: Path) -> None:
    _write_log(logs, "run-a", [
        _event("run-a", 1, "run.started", mode="run", task="修 bug", model="m1"),
        _event("run-a", 2, "run.finished"),
    ])
    _write_log(logs, "run-b", [
        _event("run-b", 1, "run.started", mode="fanout", task="评审"),
        _event("run-b", 2, "approval.requested", reason="装依赖"),
    ])

    payload = client.get("/api/runs").json()
    assert payload["count"] == 2
    by_id = {item["run_id"]: item for item in payload["runs"]}
    assert by_id["run-a"]["status"] == "finished"
    assert by_id["run-a"]["task"] == "修 bug"
    assert by_id["run-a"]["events"] == 2
    assert by_id["run-b"]["mode"] == "fanout"
    assert by_id["run-b"]["status"] == "waiting", "停在审批上要显示 waiting"


def test_unknown_run_is_404(logs: Path) -> None:
    assert client.get("/api/runs/nope").status_code == 404
    assert client.get("/api/runs/nope/events").status_code == 404
    assert client.get("/api/runs/nope/history").status_code == 404


def test_events_are_sse_frames(logs: Path) -> None:
    _write_log(logs, "run-sse", [
        _event("run-sse", 1, "run.started", mode="run", task="t"),
        _event("run-sse", 2, "msg.delta", text="你好"),
        _event("run-sse", 3, "run.finished"),
    ])

    response = client.get("/api/runs/run-sse/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    body = response.text
    assert "id: 1" in body and "id: 3" in body
    assert '"type": "msg.delta"' in body
    # SSE 帧之间必须有空行，否则浏览器不会 dispatch
    assert "\n\n" in body


def test_last_event_id_resumes(logs: Path) -> None:
    _write_log(logs, "run-resume", [
        _event("run-resume", 1, "run.started"),
        _event("run-resume", 2, "msg.delta", text="a"),
        _event("run-resume", 3, "msg.delta", text="b"),
    ])

    body = client.get(
        "/api/runs/run-resume/events", headers={"Last-Event-ID": "2"}
    ).text
    assert "id: 3" in body
    assert "id: 1" not in body, "带 Last-Event-ID 时不该重发旧事件"


def test_history_returns_snapshots(logs: Path, tmp_path: Path) -> None:
    """历史接口读的是 checkpoint 库，不需要模型。"""
    _write_log(logs, "run-hist", [_event("run-hist", 1, "run.started", mode="run")])

    db = tmp_path / "agent.db"
    workspace = tmp_path / "ws"
    workspace.mkdir()

    async def _run() -> None:
        async with open_checkpointer(db) as saver:
            graph = build_agent(
                model=ScriptedModel([_ai("done")]),
                tools=build_default_tools(str(workspace)),
                checkpointer=saver,
                logger=NullLogger(),
            )
            await graph.ainvoke(
                initial_state(workspace=str(workspace), max_steps=3, task="hi"),
                config=thread_config("run-hist"),
            )

    asyncio.run(_run())

    payload = client.get("/api/runs/run-hist/history").json()
    snapshots = payload["snapshots"]
    assert snapshots, "跑过一次就该有快照"
    assert [item["index"] for item in snapshots] == list(range(len(snapshots)))
    assert all(item["checkpoint_id"] for item in snapshots)


def _ai(content: str):
    from langchain_core.messages import AIMessage

    return AIMessage(content=content)


def test_index_is_served(logs: Path) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert 'id="root"' in response.text, "React 的挂载点没了"


def test_frontend_assets_are_served(logs: Path) -> None:
    """index.html 引用的 js/css 必须能取到，否则打开就是白屏。

    这条同时兜住「改了前端忘了 build」——那时 index.html 还是旧壳，
    引用的 hash 文件名已经不存在了。
    """
    page = client.get("/").text
    assets = re.findall(r"/static/assets/[\w.\-]+", page)
    assert assets, "index.html 里没有引用任何构建产物，可能忘了 npm run build"

    for asset in assets:
        response = client.get(asset)
        assert response.status_code == 200, f"{asset} 取不到：{response.status_code}"
        assert len(response.content) > 500, f"{asset} 内容太小，可能是空文件"


def test_llm_prompts_are_filtered_by_default(logs: Path, monkeypatch) -> None:
    """llm.request 带完整 prompt（可能含密钥），默认不该推给浏览器。"""
    _write_log(logs, "run-secret", [
        _event("run-secret", 1, "run.started"),
        _event("run-secret", 2, "llm.request", messages=[{"content": "KEY=sk-abcdef"}]),
        _event("run-secret", 3, "msg.completed", text="hi"),
    ])

    default = client.get("/api/runs/run-secret/events").text
    assert "sk-abcdef" not in default, "默认不该把 prompt 原文推给浏览器"
    assert "id: 3" in default

    monkeypatch.setenv("AGENT_WEB_PASSWORD", "context-test")
    with TestClient(app) as viewer:
        url = "/api/runs/run-secret/events?debug=1"
        assert viewer.get(url).status_code == 401
        assert viewer.post("/api/auth/login", json={"password": "context-test"}).is_success
        assert "sk-abcdef" in viewer.get(url).text


def test_legacy_log_format_is_still_readable(logs: Path) -> None:
    """M0 早期的扁平日志没有 seq/type/data，不能因此变成「0 事件」。"""
    _write_log(logs, "run-legacy", [
        {"ts": "2026-12-10T01:00:00+00:00", "run_id": "run-legacy",
         "event": "run.started", "task": "老任务", "workspace": "ws"},
        {"ts": "2026-12-10T01:00:09+00:00", "run_id": "run-legacy",
         "event": "run.finished", "usage": {}},
    ])

    payload = client.get("/api/runs").json()
    item = next(row for row in payload["runs"] if row["run_id"] == "run-legacy")
    assert item["task"] == "老任务"
    assert item["events"] == 2, "没有 seq 时按行数算"
    assert item["status"] == "finished"

    body = client.get("/api/runs/run-legacy/events").text
    assert "id: 1" in body and "id: 2" in body, "按行号补 seq"
    assert '"type": "run.started"' in body


def test_write_endpoints_are_gated(logs: Path, monkeypatch) -> None:
    """写接口存在，但必须挡在门外：没配口令 403，配了没登录 401。"""
    monkeypatch.delenv("AGENT_WEB_PASSWORD", raising=False)
    assert client.post("/api/runs", json={"task": "x"}).status_code == 403
    assert client.post("/api/runs/r1/cancel").status_code == 403

    monkeypatch.setenv("AGENT_WEB_PASSWORD", "pw")
    assert client.post("/api/runs", json={"task": "x"}).status_code == 401
    assert client.post("/api/runs/r1/cancel").status_code == 401
    assert client.post("/api/runs/r1/resume", json={"approve": True}).status_code == 401
