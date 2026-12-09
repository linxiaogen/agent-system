# agent-system

用 LangGraph 从零搭的 agent，CLI + Web（Web 在 M1 加入）。设计见 [DESIGN.md](DESIGN.md)。

**当前进度：M0** — 手写 StateGraph 的 ReAct 循环 + 文件/Shell 工具 + CLI + JSONL 日志。

---

## 快速开始

```powershell
# 0. 依赖已经装好（.venv + langgraph 1.3.0）。重建环境时：
#    .\scripts\fix_venv.ps1        # 先修 Windows 临时目录权限问题
#    .\.venv\Scripts\python.exe -m pip install -e ".[dev]" --no-build-isolation

# 1. 配置
Copy-Item .env.example .env
notepad .env        # 填 LLM_API_KEY（DeepSeek / OpenAI / 任意 OpenAI 兼容端点）

# 2. 体检
.\.venv\Scripts\agent.exe doctor

# 3. 一条命令跑完整演示：复制示例仓库 → 先证明测试是红的 → 交给 agent
.\scripts\demo.ps1

# 或者手工指定工作区
.\.venv\Scripts\agent.exe run "修好这个仓库里失败的测试" -w .tmp\work
```

跑完看日志：`data/logs/<run_id>.jsonl`，里面是每一次完整的 prompt 和响应。

## 测试（不需要 API key）

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

`tests/test_graph.py` 用一个脚本化的假模型驱动整张图，验证工具真的被执行、预算真的会停。

---

## 目录

```
server/graph/state.py    AgentState：messages 用 add_messages，其他字段覆盖
server/graph/nodes.py    agent 节点（调模型 + 记日志 + 预算）
server/graph/routes.py   条件边：有 tool_calls → tools，否则 → END
server/graph/build.py    唯一知道"图长什么样"的地方
server/tools/fs.py       list / read / write / edit，全部经过路径沙箱
server/tools/shell.py    run_command，强制超时 + 输出截断
server/obs.py            JSONL 日志
cli/main.py              M0 唯一交互面
```

**关键约束**：`cli/` 和 `server/` 都不 import LangGraph 之外的编排框架；
将来接入 Web 时，`server/graph` 与 `server/tools` 原样复用。

---

## M0 的学习点（对照代码看）

| 概念 | 在哪 |
|---|---|
| State + reducer | `graph/state.py` 的 `Annotated[..., add_messages]` |
| 节点 | `graph/nodes.py` 的 `call_model` |
| 条件边 | `graph/routes.py` 的 `route_after_agent` |
| 图的装配与编译 | `graph/build.py` |
| checkpointer 的接缝 | `build.py` 的 `checkpointer` 参数（M0 用 MemorySaver） |

**刻意没做**：没用 `create_agent` / `create_react_agent`。高层封装会把循环藏起来，
M2 学完 `interrupt()` 之后再回头看它们。

---

## Windows 说明

`sitecustomize.py` 是必需的补丁，不是垃圾文件。

Python 3.14 在 Windows 上会按 `mode` 参数给目录设 ACL，而 `tempfile.mkdtemp()`
默认用 `0o700`，于是建出来的临时目录连当前进程都写不进去 —— `pip install`、
`pytest tmp_path` 会直接报 `PermissionError`。这个文件把 Windows 上的 `os.mkdir`
恢复成忽略 mode 的行为（Windows 本来就靠 ACL 而不是 POSIX mode 管权限）。

它靠 `PYTHONPATH` 指向项目根目录自动加载。部署到 Linux 时它不生效，也不用删。
