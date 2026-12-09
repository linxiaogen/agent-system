# Agent 系统设计方案 v2（LangGraph 版，待评审）

> 状态：草案，已按「用 LangGraph + 以学习为目标」重写
> 前一版（自研内核）见 git 历史 / 第 2 节说明

---

## 1. 目标

这件事有**两个并列目标**，不是一主一辅：

| | 目标 | 怎么衡量 |
|---|---|---|
| A | 交付一个可演示的工程 agent：CLI + Web，部署到服务器 | 5 分钟演示不卡壳 |
| B | 通过它**真正学会 LangGraph** | 能脱稿画出图、解释 checkpointer / interrupt / 子图，并能改 |

设计原则由此确定：**凡是脱离 LangGraph 也能做的部分，做成薄外壳；凡是 LangGraph 的核心概念，就按它的原生方式写，不绕开。**

非目标（v1）：多租户、高可用、RAG 检索、MCP 生态、移动端。

---

## 2. 为什么改主意（决策记录）

前一版我建议自研 250 行内核，理由是「迁移成本不对称」。那个判断在**只有交付目标**时是对的。加入学习目标后，输入变了：

- 框架的抽象不再是「耦合风险」，而是**要学的东西**；绕开它就学不到。
- 我原先最大的顾虑是 0.x 频繁 breaking change。**LangGraph 1.0 是稳定版且定为 LTS**，2.0 之前不破坏兼容，这个风险已经消失。
- 学习的最优路径是**按框架的惯用法写一遍**，不是"用框架但处处绕开它"——后者会学到一堆错误习惯。

保留的纪律（这部分不变）：**UI 不 import 任何框架类型**，只认领域事件协议。理由不是防框架，而是 UI 要能独立演化和测试。

---

## 3. 技术栈

| 层 | 选择 | 说明 |
|---|---|---|
| 语言 | Python 3.11+ | LangGraph 要求 3.10+ |
| 编排 | **langgraph ≥1.0,<2** | 状态图 + 持久化 + 人机交互 |
| 持久化 | langgraph-checkpoint-sqlite（AsyncSqliteSaver） | 图状态快照，按 thread 组织 |
| Web | FastAPI + uvicorn | SSE |
| 事件库 | SQLite (WAL) | 展示用事件流 + run 元数据 |
| 前端 | Vite + React + TS + Tailwind | |
| 流式 | SSE | 断线重连 + Last-Event-ID |
| LLM | LangChain 的 Chat 模型封装（OpenAI 兼容） | 换模型只改环境变量 |
| 部署 | Docker 单镜像 + Caddy | |

版本全部锁死在 lockfile 里。

---

## 4. 架构

```
┌──── 浏览器 ────┐        ┌──── CLI ────┐
│ 时间线/审批/diff│        │ 同一套事件流 │
└───────┬────────┘        └──────┬──────┘
        │ SSE / POST              │ 直接调同一个 service
┌───────▼─────────────────────────▼─────────────────────────────┐
│  FastAPI：/api/runs …                                          │
│      │                                                         │
│  RunService ── graph.astream(...) ──► 事件翻译层 ──► EventStore │
│      │                    │                        │           │
│      │            ┌───────▼────────┐               │           │
│      │            │ LangGraph 图    │               │           │
│      │            │ agent ⇄ tools  │               │           │
│      │            │ human_gate     │               │           │
│      │            └───────┬────────┘               │           │
│      │                    │ checkpointer            │           │
│      │            ┌───────▼────────┐        ┌──────▼────────┐  │
│      └────────────│ SQLite: 快照    │        │ SQLite: 事件   │  │
│                   │ (图状态，真相)   │        │ (展示，派生)   │  │
│                   └────────────────┘        └───────────────┘  │
└────────────────────────────────────────────────────────────────┘
```

**两层持久化，职责必须分清**（这是最容易搞混的地方）：

| | 存什么 | 谁是真相 | 用来做什么 |
|---|---|---|---|
| checkpointer | 每个 super-step 的图状态快照，按 thread_id + checkpoint_id | **图状态的真相** | 恢复、时间旅行、HITL |
| EventStore | 我要给 UI 看的领域事件 | **展示的真相** | 刷新接上、审计、回放 |

不要试图只用一个：checkpoint 是"状态快照"，不是你想要的"发生了什么"的叙事流。

---

## 5. 图设计

```python
class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]   # reducer 是核心概念
    approvals: list[Decision]
    budget: Budget
    workspace: str

builder = StateGraph(AgentState)
builder.add_node("agent", call_model)        # LLM 调用
builder.add_node("tools", ToolNode(tools))   # 工具执行
builder.add_node("gate", human_gate)         # interrupt() 在这里
builder.add_edge(START, "agent")
builder.add_conditional_edges("agent", route, {"tools": "tools", "gate": "gate", END: END})
builder.add_edge("tools", "agent")
builder.add_edge("gate", "agent")

graph = builder.compile(checkpointer=AsyncSqliteSaver(conn))
```

**运行**：

```python
config = {"configurable": {"thread_id": run_id}}     # thread_id 就用 run_id，别再造一套
async for mode, chunk in graph.astream(user_input, config,
                                       stream_mode=["messages", "updates", "custom"]):
    yield translate(mode, chunk)                      # → 领域事件
```

**人机暂停（LangGraph 最值钱的特性）**：

```python
async def human_gate(state):
    decision = interrupt({                     # 挂起，状态落 checkpoint
        "kind": "approval", "reason": "写 workspace 外路径", "args": pending,
    })
    return {"approvals": state["approvals"] + [decision]}
```

恢复就是再调一次图：

```python
await graph.ainvoke(Command(resume=decision), config=config)
```

**领域事件用 `get_stream_writer()` 主动发**，而不是让前端去猜 `updates` 的结构：

```python
writer = get_stream_writer()
writer({"type": "tool.call", "call_id": cid, "name": name, "args": args})
```

---

## 6. 事件协议与 API（与 v1 相同，保持）

```python
class Event(BaseModel):
    run_id: str; seq: int; ts: datetime; type: str; data: dict
```

| type | 要点 |
|---|---|
| `run.started` | task, model |
| `msg.delta` / `msg.completed` | 流式增量 / 整段 |
| `tool.call` / `tool.result` | call_id, name, args, ok, output, duration_ms |
| `approval.requested` / `approval.resolved` | 对应 interrupt / Command(resume) |
| `ask.requested` / `ask.resolved` | 同审批，语义是反问 |
| `artifact.created` | diff / file |
| `run.status` / `error` | 状态迁移 |

| Method | Path |
|---|---|
| POST | `/api/auth/login` |
| POST / GET | `/api/runs` |
| GET | `/api/runs/{id}` |
| GET | `/api/runs/{id}/events`（SSE，支持 Last-Event-ID） |
| POST | `/api/runs/{id}/input`（审批/回答/追加） |
| POST | `/api/runs/{id}/cancel` |
| GET | `/api/runs/{id}/artifacts/{name}` |

---

## 7. 目录结构

```
agent-system/
├─ DESIGN.md  pyproject.toml  Dockerfile  docker-compose.yml  Caddyfile
├─ server/
│  ├─ main.py                     # FastAPI + 静态托管
│  ├─ api/{auth,runs,events,artifacts}.py
│  ├─ graph/
│  │  ├─ state.py                 # AgentState + reducers
│  │  ├─ build.py                 # StateGraph 装配 + compile
│  │  ├─ nodes.py                 # call_model / human_gate
│  │  └─ routes.py                # 条件边决策
│  ├─ tools/{base,fs,shell,ask}.py
│  ├─ stream/translate.py         # LangGraph 流 → 领域事件（唯一懂框架的地方）
│  ├─ service/runs.py             # RunService：建 run、astream、resume、cancel
│  └─ store/{db,events}.py
├─ cli/main.py                    # 复用 RunService，不走 HTTP
├─ web/                           # Vite + React + TS
└─ data/                          # app.db + runs/<id>/
```

**关键：`stream/translate.py` 是唯一同时懂 LangGraph 和我的事件的地方**，其他模块都不 import langgraph。这不是防框架，是为了 UI 可独立测试。

---

## 8. 前端（与 v1 相同）

三栏：run 列表 / 事件时间线 / 产物。组件：`Timeline`、`ToolCard`（可折叠）、`ApprovalCard`、`DiffView`、`Composer`、`StatusBar`。

- `useRunStream`：EventSource + 指数退避，靠 `Last-Event-ID` 补发
- 增量渲染节流 ~30fps
- 不做乐观更新，事件流唯一真相

---

## 9. 安全

| 层 | v1 做法 |
|---|---|
| 访问 | 单口令 → 签名 cookie，全 API 校验 + 限流 |
| 文件 | 每 run 独立 workspace，canonicalize 后必须在其下 |
| 命令 | 允许，但超时 120s、输出截断 32KB、容器内非 root |
| 审批 | 写 workspace 外 / 装包 / 访问网络 / 批量删除 → `interrupt()` 挂起 |
| 预算 | 每 run token 上限、时长上限、并发上限 |
| 隔离 | **进程级，不是 VM 级**；公开演示再加一层容器 |

---

## 10. 部署

多阶段构建（Node 构建前端 → Python 运行时），FastAPI 托管静态文件；`docker compose up` 起 app + Caddy（自动 HTTPS）。

必须注意：
- **`uvicorn --workers 1`**：run 的图执行在进程内，多 worker 会分裂状态。要扩先抽队列。
- SSE 必须关代理缓冲（nginx：`proxy_buffering off` + `X-Accel-Buffering: no`；Caddy 默认可用）。
- 代理读超时要大于 run 最长时长。
- EventSource 不能带自定义 Header → 用同源 cookie 鉴权。
- SQLite 两套数据同卷持久化（`data/`）。

---

## 11. 学习路线 = 里程碑

每个阶段学一个 LangGraph 概念，同时产出一个能看见的功能。**不学「为了学」，学完立刻用在产品里。**

| 阶段 | 学的 LangGraph 概念 | 产品产出 | 验收 |
|---|---|---|---|
| **M0** | `StateGraph` / State TypedDict / **reducer** / 节点 / 条件边 / `compile` | CLI agent 能修 bug | 手写 ReAct，**不用** `create_agent` |
| **M1** | **checkpointer** / `thread_id` / `get_state` / 中断后恢复 | 重启进程能接上 | 杀进程重启，run 继续 |
| **M2** | **`interrupt()` + `Command(resume=)`** | 审批卡、反问 | 危险操作停下来等你点 |
| **M3** | `ToolNode` / 并行 tool calls / **`Send`（map-reduce fan-out）** / `Command(goto)` | 并行子任务 + 合并 | 一个任务拆 3 路并发 |
| **M4** | **子图 subgraph** / supervisor 多 agent / reflection 回环 | 多 agent 演示 | 编排 agent 分派给 2 个 worker |
| **M5** | `stream_mode="custom"` / `get_state_history` **时间旅行** | 历史回放 UI | 回到第 N 步重跑 |
| **M6** | 部署 + 可观测 | 上线 | 外网域名访问 |

估时：M0 1.5d / M1 1d / M2 1d / M3 1.5d / M4 2d / M5 1d / M6 1d，约 9 天。

**M0 刻意不用 `create_agent` / `create_react_agent`。** 高层封装是 LangGraph 的糖，先手写一遍才知道 interrupt、checkpoint 在哪一层发生；M2 之后再回头看它，会很快。

---

## 12. 学习者最容易踩的坑

1. **把业务状态塞进 `messages`** —— State 是你的，messages 只是其中一个字段。
2. **不理解 reducer** —— `add_messages` 是追加合并，普通字段是覆盖。搞错会丢消息或状态不更新。
3. **`thread_id` 又造一套** —— 它就是你的 `run_id`，别维护两套 ID 映射。
4. **在节点里做阻塞 IO** —— 节点必须 `async`，否则整个图卡住。
5. **一开始就用 `Command(goto=...)` 乱跳** —— 先用条件边把图跑直，需要动态路由再上 Command。
6. **没 checkpointer 就试 interrupt** —— 必失败，interrupt 依赖快照。
7. **把 `updates` 流直接怼给前端** —— 那是框架内部形状，前端会跟着框架改；走自己的 `translate.py`。
8. **`interrupt()` 之后用 `ainvoke` 从头跑** —— 必须用 `Command(resume=...)`，否则节点重头执行。

---

## 13. 待确认

1. 默认「代码/工程 agent」，同意？（换方向要改工具集和 UI 重心）
2. 公网演示权限：默认「可执行命令 + 独立 workspace + 危险操作审批」
3. 登录：默认单口令，不做用户体系
4. 模型：OpenAI 兼容协议 + DeepSeek，给 key 和 model 名即可
5. 服务器：有 Docker 吗？有域名吗？
6. 要不要现在就上 **LangSmith** 做 trace（免费额度够学习用，能看到图的每一步）——学习期我建议开
