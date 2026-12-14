"""工具层的单元测试：路径沙箱和输出裁剪是安全边界，必须单独验证。"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.tools import BaseTool

from server.tools import build_default_tools
from server.tools.base import WorkspaceError, resolve_inside, truncate


def _by_name(tools: list[BaseTool], name: str) -> BaseTool:
    for item in tools:
        if item.name == name:
            return item
    raise AssertionError(f"没有工具 {name}，实际有 {[t.name for t in tools]}")


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
    (ws / "sub").mkdir()
    return ws


def test_resolve_inside_rejects_escape(workspace: Path) -> None:
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, "../outside.txt")
    with pytest.raises(WorkspaceError):
        resolve_inside(workspace, str(workspace.parent / "x.txt"))


def test_resolve_inside_allows_nested(workspace: Path) -> None:
    target = resolve_inside(workspace, "sub/new.txt")
    assert target == (workspace / "sub" / "new.txt").resolve()


def test_read_file_escape_returns_error_not_exception(workspace: Path) -> None:
    read_file = _by_name(build_default_tools(str(workspace)), "read_file")
    out = read_file.invoke({"path": "../../secret.txt"})
    assert out.startswith("ERROR:")


@pytest.mark.parametrize("readonly", [False, True])
def test_file_tools_filter_private_paths_even_when_explicit(workspace, readonly):
    from server.tools.fs import build_fs_tools

    tools = build_fs_tools(str(workspace), readonly=readonly)
    search = _by_name(tools, "search_text")
    read = _by_name(tools, "read_file")
    for path in [".env", "sub/.ENV.local", "sub/service.pem", "credentials.json", ".ssh/config", "key.txt"]:
        target = workspace / path
        target.parent.mkdir(exist_ok=True)
        target.write_text("DEMO_CONFIG=private_fixture", encoding="utf-8")
        assert read.invoke({"path": path}).startswith("ERROR:")
        assert "private_fixture" not in search.invoke({"path": path, "pattern": "DEMO_CONFIG"})
    (workspace / "app.py").write_text("print(DEMO_CONFIG)", encoding="utf-8")
    output = search.invoke({"pattern": "DEMO_CONFIG"})
    assert "private_fixture" not in output and "app.py:1" in output


async def test_search_does_not_send_private_config_to_model_or_replay(workspace, monkeypatch):
    import cli.main as cli
    from langchain_core.messages import AIMessage
    from server.web.app import _stream
    from tests.test_graph import ScriptedModel, _tool_call

    logs = workspace.parent / "logs"
    monkeypatch.setattr(cli, "LOG_DIR", logs)
    monkeypatch.setenv("AGENT_LOG_DIR", str(logs))
    (workspace / ".env").write_text("DEMO_CONFIG=private_fixture", encoding="utf-8")
    (workspace / "app.py").write_text("print(DEMO_CONFIG)", encoding="utf-8")
    model = ScriptedModel([_tool_call("search_text", {"pattern": "DEMO_CONFIG"}), AIMessage("done")])
    run = await cli._run("检查配置引用", workspace, 5, model, stream=False,
                         db_path=workspace.parent / "test.db")
    replay = "".join([s async for s in _stream(run["run_id"], 0, False, False)])
    for output in [str(model.seen[-1]), Path(run["log"]).read_text(encoding="utf-8"), replay]:
        assert "app.py:1" in output and "private_fixture" not in output


def test_redact_configuration_values_in_logs():
    from server.events import redact

    line = "config.txt:2: AGENT_WEB_PASSWORD=fixture-value"
    assert redact({"output": line}) == {"output": "config.txt:2: AGENT_WEB_PASSWORD=***"}


async def test_legacy_search_replay_masks_private_hits(tmp_path, monkeypatch):
    import json
    from server.web.app import _stream

    monkeypatch.setenv("AGENT_LOG_DIR", str(tmp_path))
    event = {"seq": 1, "type": "tool.result", "data": {"name": "search_text",
             "output": "src/.env.local:3: DEMO_CONFIG=fixture-value\napp.py:4: visible"}}
    (tmp_path / "history.jsonl").write_text(json.dumps(event) + "\n", encoding="utf-8")
    replay = "".join([s async for s in _stream("history", 0, False, False)])
    assert "fixture-value" not in replay and "app.py:4: visible" in replay


def test_edit_file_requires_unique_match(workspace: Path) -> None:
    edit = _by_name(build_default_tools(str(workspace)), "edit_file")

    ok = edit.invoke({"path": "a.txt", "old_string": "world", "new_string": "there"})
    assert "已修改" in ok
    assert (workspace / "a.txt").read_text(encoding="utf-8") == "hello\nthere\n"

    missing = edit.invoke({"path": "a.txt", "old_string": "nope", "new_string": "x"})
    assert missing.startswith("ERROR:")


def test_write_file_creates_parents(workspace: Path) -> None:
    write = _by_name(build_default_tools(str(workspace)), "write_file")
    write.invoke({"path": "deep/nested/x.txt", "content": "v"})
    assert (workspace / "deep" / "nested" / "x.txt").read_text(encoding="utf-8") == "v"


def test_list_files_skips_scratch_dirs(tmp_path: Path) -> None:
    """`.tmp` / `data` 这类脚手架目录不该混进目录列表。

    真机事故：agent 数「这个项目有多少个文件」，把 .tmp 下的测试产物和 data 里的
    300 个日志也数进去，答成了 204 个。
    """
    workspace = tmp_path / "ws"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    for scratch in (".tmp", "data"):
        (workspace / scratch).mkdir()
        (workspace / scratch / "junk.txt").write_text("noise\n", encoding="utf-8")

    listing = _by_name(build_default_tools(str(workspace)), "list_files")
    out = listing.invoke({"path": ".", "recursive": True})
    assert "src/app.py" in out
    assert "junk.txt" not in out, f".tmp/data 不该出现：{out}"


def test_run_command_does_not_leak_secrets(tmp_path: Path, monkeypatch) -> None:
    """`env` 一条命令就能把密钥读出来——子进程环境里不该有它。"""
    monkeypatch.setenv("LLM_API_KEY", "not-a-real-key")
    workspace = tmp_path / "ws"
    workspace.mkdir()

    shell = _by_name(build_default_tools(str(workspace)), "run_command")
    out = shell.invoke({
        "command": (
            'python -c "import os; '
            "print(os.environ.get('LLM_API_KEY', 'ABSENT'))\""
        )
    })
    assert "ABSENT" in out, out
    assert "not-a-real-key" not in out


def test_truncate_announces_cut() -> None:
    out = truncate("x" * 100, limit=10)
    assert out.startswith("x" * 10)
    assert "已截断 90" in out


# --------------------------------------------------------------------------- #
# search_text：先定位再读，别整文件读
# --------------------------------------------------------------------------- #
def test_search_text_finds_lines_across_files(workspace: Path) -> None:
    (workspace / "sub" / "deep.py").write_text("def target():\n    pass\n", encoding="utf-8")
    search = _by_name(build_default_tools(str(workspace)), "search_text")

    out = search.invoke({"pattern": "def target"})

    assert "sub/deep.py:1:" in out
    assert "1 处匹配" in out


def test_search_text_reports_no_match(workspace: Path) -> None:
    search = _by_name(build_default_tools(str(workspace)), "search_text")

    out = search.invoke({"pattern": "根本不存在的东西"})

    assert "没有匹配" in out


def test_search_text_rejects_escape(workspace: Path) -> None:
    search = _by_name(build_default_tools(str(workspace)), "search_text")

    out = search.invoke({"pattern": "x", "path": "../../"})

    assert out.startswith("ERROR:")


def test_search_text_survives_bad_regex(workspace: Path) -> None:
    """模型经常手滑写坏正则：退回字面量搜，别抛异常。"""
    (workspace / "a.txt").write_text("a[b\n", encoding="utf-8")  # 未闭合的字符类，正则不合法
    search = _by_name(build_default_tools(str(workspace)), "search_text")

    out = search.invoke({"pattern": "a[b"})

    assert "按字面量搜索" in out
    assert "a.txt:1:" in out


def test_search_text_skips_binary_and_ignored_dirs(workspace: Path) -> None:
    (workspace / "blob.bin").write_bytes(b"\x00\x01needle\x00")
    (workspace / "node_modules").mkdir()
    (workspace / "node_modules" / "x.js").write_text("needle\n", encoding="utf-8")
    (workspace / "ok.txt").write_text("needle\n", encoding="utf-8")
    search = _by_name(build_default_tools(str(workspace)), "search_text")

    out = search.invoke({"pattern": "needle"})

    assert "ok.txt:1:" in out
    assert "blob.bin" not in out
    assert "node_modules" not in out


def test_search_text_caps_results(workspace: Path) -> None:
    (workspace / "many.txt").write_text("hit\n" * 50, encoding="utf-8")
    search = _by_name(build_default_tools(str(workspace)), "search_text")

    out = search.invoke({"pattern": "hit", "max_results": 5})

    assert "已到上限" in out
    assert out.count("many.txt:") == 5


def test_readonly_tools_can_search(workspace: Path) -> None:
    """team 的 worker 是只读的，但也应该能搜——不然它只能逐个文件读。"""
    from server.tools.fs import build_fs_tools

    names = {tool.name for tool in build_fs_tools(str(workspace), readonly=True)}

    assert names == {"list_files", "read_file", "search_text"}
