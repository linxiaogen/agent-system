"""用本地桩服务验证**真实 ChatGPT 客户端路径**。

假模型（ScriptedModel）绕过了 langchain-openai，测不到：
- tool schema 怎么被序列化进请求
- OpenAI 的 ``tool_calls`` 怎么被解析回 ``AIMessage.tool_calls``
- ToolNode 怎么执行并回填 ToolMessage

这个测试补上那一段：起一个 127.0.0.1 的 OpenAI 兼容桩，让 ChatOpenAI 真的发 HTTP。
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import MemorySaver

from server.graph.build import build_agent
from server.graph.state import initial_state
from server.obs import NullLogger
from server.tools import build_default_tools


def _completion(content: str | None, tool_calls: list[dict] | None = None) -> dict:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "chatcmpl-fake",
        "object": "chat.completion",
        "created": 0,
        "model": "fake-model",
        "choices": [{
            "index": 0,
            "message": message,
            "finish_reason": "tool_calls" if tool_calls else "stop",
        }],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


class _StubHandler(BaseHTTPRequestHandler):
    """第一次请求要求调用 edit_file，看到 tool 结果后收尾。"""

    requests: list[dict] = []

    def do_POST(self) -> None:  # noqa: N802 - http.server 的命名
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        type(self).requests.append(body)

        already_has_tool_result = any(
            m.get("role") == "tool" for m in body.get("messages", [])
        )
        if already_has_tool_result:
            payload = _completion("修好了，测试通过")
        else:
            payload = _completion(
                None,
                tool_calls=[{
                    "id": "call_abc",
                    "type": "function",
                    "function": {
                        "name": "edit_file",
                        "arguments": json.dumps({
                            "path": "calc.py",
                            "old_string": "return a - b",
                            "new_string": "return a + b",
                        }),
                    },
                }],
            )

        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: Any) -> None:  # noqa: ARG002 - 静音
        pass


async def test_chatopenai_tool_calling_roundtrip(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8"
    )

    _StubHandler.requests = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        model = ChatOpenAI(
            model="fake-model",
            api_key="test-key",  # noqa: S106 - 桩服务不校验
            base_url=f"http://127.0.0.1:{port}/v1",
            temperature=0,
            timeout=10,
            max_retries=0,
        )
        graph = build_agent(
            model=model,
            tools=build_default_tools(str(workspace)),
            checkpointer=MemorySaver(),
            logger=NullLogger(),
        )
        state = initial_state(workspace=str(workspace), max_steps=6)
        state["messages"] = [HumanMessage(content="修好 add")]
        result = await graph.ainvoke(
            state, config={"configurable": {"thread_id": "stub"}}
        )
    finally:
        server.shutdown()
        server.server_close()

    assert (workspace / "calc.py").read_text(encoding="utf-8").endswith("return a + b\n")
    assert result["messages"][-1].content == "修好了，测试通过"

    # 真实请求里必须带上工具定义，否则模型根本不知道 edit_file 存在
    first = _StubHandler.requests[0]
    assert first["tools"], "请求里没有 tools 字段"
    names = {t["function"]["name"] for t in first["tools"]}
    assert {"edit_file", "run_command"} <= names

    # 第二轮请求里必须带回工具执行结果
    second = _StubHandler.requests[1]
    tool_messages = [m for m in second["messages"] if m.get("role") == "tool"]
    assert tool_messages and "已修改" in str(tool_messages[0]["content"])
