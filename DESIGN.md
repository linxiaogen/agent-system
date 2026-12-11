# Agent 系统设计方案 v2（LangGraph 版）

> 状态：**M0–M6 已实现**（2026-12）。范围与偏差见 §11 的「状态」列和 §14。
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
| 前端 | Vite + React + TS + Tailwind | 已实现（`web/`），产物由 FastAPI 托管 |
| 流式 | SSE | 断线重连（自己实现指数退避）+ `seq` 去重 |
| LLM | LangChain 的 Chat 模型封装（OpenAI 兼容） | 换模型只改环境变量 |
| 部署 | Docker 多阶段 + Caddy | Node 构建前端 → Python 运行时 |

版本锁定情况：**前端有 `web/package-lock.json`**（`npm ci` 可复现），
**Python 侧仍没有 lockfile**（`pyproject.toml` 是范围约束），见 §14.2。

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

三张图、三份状态。下面每个都写清**状态字段 / reducer / 拓扑**，以及代码在哪儿——
「fanout 的状态长什么样」这类问题应该能在这里查到，不用去猜。

单 agent 是 M0，扇出是 M3，团队是 M4。

### 5.1 单 agent（M0，`server/graph/build.py`）

状态（`server/graph/state.py`）：

| 字段 | 类型 | reducer | 备注 |
|---|---|---|---|
| `messages` | `list[AnyMessage]` | `add_messages` | 节点返回的新消息是**追加** |
| `workspace` | `str` | 无 | 不可变配置，也放进 State 以便快照 |
| `budget` | `Budget` | 无 | 覆盖语义：节点必须整份返回 |
| `approvals` | `list[dict]` | 无 | gate 自己 `+ [decision]` 拼上去 |

```python
class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]   # reducer 是核心概念
    approvals: list[dict]        # 审批记录；没有 reducer，gate 自己拼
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

拓扑：

```
START → agent ─┬─(有 tool_calls)──► tools ─┐
               │                           │
               └─(命中危险模式)──► gate ─┬──┘
                                          │
                                          └──► agent（被拒绝时回去重规划）
        tools / gate 都回到 agent，直到它不再要求工具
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

### 5.2 扇出（M3，`server/graph/fanout.py`）

状态：

| 字段 | 类型 | reducer | 备注 |
|---|---|---|---|
| `task` | `str` | 无 | 总任务 |
| `workspace` | `str` | 无 | |
| `subtasks` | `list[str]` | 无 | planner 写一次 |
| `findings` | `list[dict]` | **`operator.add`** | N 路各返回一条，靠 reducer 合并 |
| `summary` | `str` | 无 | reduce 写一次 |

```python
class FanoutState(TypedDict):
    task: str
    workspace: str
    subtasks: list[str]
    findings: Annotated[list[dict], operator.add]   # ← 少了这个就"最后一个说了算"
    summary: str

builder.add_node("planner", planner)
builder.add_node("worker", worker)
builder.add_node("reduce", reduce)
builder.add_edge(START, "planner")
# planner 里 return Command(goto=[Send("worker", {...}) for ...])
builder.add_edge("worker", "reduce")
builder.add_edge("reduce", END)
```

拓扑：

```
START → planner ──Send×N──► worker ×N → reduce → END
```

`planner` 的返回值是 `Command(update={"subtasks": ...}, goto=[Send(...), ...])`：

```python
return Command(
    update={"subtasks": subtasks},
    goto=[Send("worker", {"task": ..., "subtask": sub, "index": i, "context": ctx})
          for i, sub in enumerate(subtasks)],
)
```

两个要点：

- **发几路由运行期决定**，所以用 `Command(goto=...)` 而不是画死的条件边。
  路数 `width = max(1, min(n, 8))`；planner 输出解析失败时降级成 1 路（`fallback=task`）。
- `Send` 的第二个参数是 worker 的**独立输入**（不是完整 state）：每个 worker 只看到
  自己那份 `subtask` 和同一份 `context`（工作区材料），彼此看不到对方。

还有一个容易忽略的点：`operator.add` 只保证**都合并进来**，**不保证顺序**——
并发分支写回的先后是不确定的。所以每个 worker 的返回值里带上 `index`，`reduce`
先 `sorted(key=index)` 重排再去拼汇总 prompt：

```python
findings = sorted(state.get("findings") or [], key=lambda item: item.get("index", 0))
```

（日志里 `worker.result` 的先后顺序每次都不一样，那就是并发实锤。）

`context` 是 `workspace_context()` 一次性烘好的《工作区材料》：文件树（前 60 条）
+ README / DESIGN / pyproject 各截一段，总预算 4000 字符，**每块单独截断**。
所以 worker 看不到源码——它没有工具，这是 M3 的刻意边界（§14.1）。

### 5.3 团队（M4，`server/graph/team.py`）

状态：

| 字段 | 类型 | reducer | 备注 |
|---|---|---|---|
| `task` | `str` | 无 | |
| `workspace` | `str` | 无 | |
| `assignments` | `list[dict]` | 无 | supervisor 本轮派出去的活 |
| `results` | `list[dict]` | **`operator.add`** | 每个 worker 一条 |
| `review` | `str` | 无 | 评审意见（决定 accept / revise） |
| `summary` | `str` | 无 | 最终结论 |
| `round` | `int` | 无 | 返工轮次，`max_rounds` 封顶（1–4） |

拓扑：

```
START → supervisor ──Send×N──► worker[子图] ×N ──► supervisor ──┬─ accept → END
          ▲                                                     │
          └──────────── revise（reflection 回环）───────────────┘
```

`supervisor` 是**一个节点两种角色**，靠 `results` 是否为空区分：

- `results == []` ⇒ 拆活，`Command(goto=[Send("worker", {...}), ...])`
- `results != []` ⇒ 评审：够用就写 `summary` 收尾，不够就把 `review` 带上再派一轮

worker 是**子图**（`build_agent` 编译出来的完整 agent⇄tools 循环，`ainvoke` 调用），
只挂 `list_files` / `read_file` 两个只读工具（`build_fs_tools(workspace, readonly=True)`）
——所以它能自己读源码，这是和 M3 的根本差别。**这条边界写在代码里**：早先直接传
`build_fs_tools()`，四个工具全给了 worker，和 prompt 里"你不能写文件"矛盾；
子图没有审批闸门，等于给了一张不受监督的写权限。`tests/test_team.py` 有用例盯着。

worker 子图用 `astream` 跑（不是 `ainvoke`），挂一个 `Translator(logger, worker_index=i)`：
它把子图里的工具调用翻译成 `worker.tool.call` / `worker.tool.result`（带 worker 编号），
**不发** `msg.delta` / `msg.completed`——子图的节点名和主图一样，混在一起前端会把
worker 的过程当成人机对话，甚至把子图的结束当整条 run 结束。界面据此在 worker 卡片上
显示"用过 list_files、read_file"，而不是只给一个 `tools=8` 的计数。

### 5.4 三种模式怎么选、怎么触发

CLI 是**子命令**，没有 `--mode` 参数：

```powershell
agent run    "任务" -w .                      # 单 agent，能改代码
agent fanout "任务" -w . -n 3                 # N 路并发评审（1-8）
agent team   "任务" -w . -n 2                 # M 个 worker 子图调研（1-4）
```

Web 是请求体里的 `mode` 字段（`POST /api/runs`）：

```json
{"task": "…", "mode": "run|fanout|team", "n": 3, "workspace": "相对路径或绝对路径"}
```

`mode` 由 `server/web/runner.py` 映射成 CLI 子命令，拼出来的 argv 是
`[python, -m, cli.main, <mode>, <task>, -w, <workspace>]`（fanout/team 再追加 `-n`）。
`run` 的 `n` 无意义；`fanout` 只在 1–8、`team` 只在 1–4，越界时接口层直接 **400**
（`app.py` 里先校验，不等到子进程起来才报错）。

### 5.5 失败、重试、以及审批在三种模式下的差别

| | 失败时 | 会 `interrupt()` 吗 | 重试 |
|---|---|---|---|
| `run` | 发 `run.failed`，checkpoint 保留 | **会**（危险命令的 gate、`ask_user`） | `agent resume <run_id>` 从最后一个快照接着跑，失败点之前的步骤不重做 |
| `fanout` | 发 `run.failed`，整张图结束 | **不会**：worker 无工具、无 gate | 只能整条重来（新 run，或 Web 上的「重试」） |
| `team` | 同上；但撞 `max_rounds` 是**正常收尾**（结论标 `stopped`），不是失败 | **不会**：worker 只有只读工具 | 同上 |

所以「fanout 分支里的审批怎么归并」这个问题不成立：**fanout / team 里根本没有审批节点**，
审批只发生在 `run` 模式的 `gate` 上。这是刻意的——在子图里弹审批，要解决
「哪个 worker 在等」和「批准后怎么回到那个 worker」两张状态表的同步，
换来的收益很小。要执行类动作，就用 `run`（§14.2 记了这笔）。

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
| `worker.tool.call` / `worker.tool.result` | 同上，外加 `worker` 编号——team 子图内部的工具调用 |
| `approval.requested` / `approval.resolved` | 对应 interrupt / Command(resume) |
| `ask.requested` / `ask.resolved` | 同审批，语义是反问 |
| `artifact.created` | diff / file |
| `run.status` / `error` | 状态迁移 |

| Method | Path | 现状 |
|---|---|---|
| GET | `/api/auth/session` | ✅ 是否配了口令 / 是否已登录 |
| POST | `/api/auth/login` | ✅ 单口令换签名 cookie |
| POST | `/api/runs` | ✅ 起 run（`mode=run/fanout/team`），spawn CLI 子进程 |
| GET | `/api/runs` | ✅ 列表 |
| GET | `/api/runs/{id}` | ✅ 摘要 |
| GET | `/api/runs/{id}/events` | ✅ SSE，支持 `Last-Event-ID`、`follow=1`、`debug=1` |
| GET | `/api/runs/{id}/context` | 登录后按模型请求的事件序号读取当时输入，未指定序号时展示最后一次请求 |
| GET | `/api/runs/{id}/history` | ✅ 快照列表（M5 时间旅行的数据源） |
| POST | `/api/runs/{id}/resume` | ✅ 批准 / 拒绝 / 回答 |
| POST | `/api/runs/{id}/message` | ✅ 在已有 run 的上下文里接着说一句（仅 `mode=run`） |
| POST | `/api/runs/{id}/cancel` | ✅ |
| GET | `/api/runs/{id}/artifacts/{name}` | ❌ 未做（diff 已随 `artifact.created` 事件下发） |

---

## 7. 目录结构

```
agent-system/
├─ DESIGN.md  pyproject.toml  README.md
├─ cli/
│  ├─ main.py                     # run / fanout / team / resume / history / replay / web / doctor
│  └─ render.py                   # 事件 → 终端渲染（不认识 LangGraph）
├─ server/
│  ├─ events.py                   # Event(seq) + EventBus + JSONL sink + 密钥脱敏
│  ├─ obs.py                      # 消息序列化 + NullLogger
│  ├─ graph/
│  │  ├─ state.py                 # AgentState + reducers
│  │  ├─ build.py                 # 主图装配（agent ⇄ tools + gate）
│  │  ├─ nodes.py                 # call_model / human_gate
│  │  ├─ routes.py                # 条件边
│  │  ├─ policy.py                # 审批策略（哪些命令必须先问人）
│  │  ├─ fanout.py                # M3：planner → Send×N → worker → reduce
│  │  └─ team.py                  # M4：supervisor → Send×N → worker[子图] → 评审
│  ├─ stream/translate.py         # LangGraph 流 → 领域事件（唯一懂框架的模块）
│  ├─ store/checkpoints.py        # AsyncSqliteSaver + 历史快照
│  ├─ tools/{base,fs,shell,ask}.py
│  └─ web/
│     ├─ app.py                   # FastAPI：读取接口 + 登录 + 写接口
│     ├─ runs.py                  # 扫 data/logs 的读取层（可单测）
│     ├─ runner.py                # 把 run 变成子进程
│     ├─ auth.py                  # 单口令 + HMAC cookie + 限流
│     └─ static/index.html        # 单页前端
├─ tests/                         # 96 个测试
└─ data/                          # agent.db + logs/ + weblogs/（gitignore）
```

**与最初设计的差异**：`service/runs.py`（RunService）没有单独建层——CLI 就是执行入口，
Web 通过 spawn `python -m cli.main ...` 复用它。这样少一层封装、进程天然隔离，
代价是 Web 只能轮询日志文件而不是进程内拿事件。

**关键：`stream/translate.py` 是唯一同时懂 LangGraph 和我的事件的地方**，其他模块都不 import langgraph。这不是防框架，是为了 UI 可独立测试。

---

## 8. 前端

三栏：run 列表 / 事件时间线 / **产物**（写过的文件 + diff，可收起）。组件：
`Timeline`、`ToolCard`（**可折叠**，输出超过 800 字符自动收起）、`ApprovalCard`、
`AskCard`、`DiffView`、`Composer`、`StatusBar`、`RunList`、`LoginForm`、`Markdown`、
`ArtifactsPane`、`PlanCard`（拆任务/派活，可折叠）、`ContinueBox`（接着聊）
——都在 `web/src/components/`，一件一个文件。

**状态以事件流为准，不看列表接口。** `GET /api/runs` 的 `status` 是刷新那一刻的快照，
run 刚暂停时它还是 `running`；如果审批按钮的可用性跟着它走，就会出现"已登录却显示
登录后可以批准"。所以 `useRunStream` 从事件里推出 `phase`（running / waiting /
finished / failed），UI 一律用它（`liveStatus`）。同理，收到 `run.paused` **不能关流**，
否则用户点完批准，后续事件没人接，界面就停在"等你审批"。

**刚创建的 run 先在本地挂着。** `POST /api/runs` 只是 spawn 子进程，日志要等 CLI
起来（约 1.5–2s）才落盘，这期间 `/api/runs` 里还没有它。前端把它放进 `pending`
合并进列表，否则"选中项不在列表里就清空"的逻辑会把刚发起的界面清掉——看起来像卡死。

底部只有**一个输入框**：没选中 run 时是新建任务，选中一条已结束的 `run` 时变成
"接着聊"（复用同一个 thread）。历史快照面板暂时下线——`GET /api/runs/{id}/history`
和 `agent history` 都还在，需要时再挂回界面。

主题：深色 / 浅色两套，颜色全走 CSS 变量（`@theme` + `:root[data-theme="light"]`
覆盖），组件里不写死色值。首屏由 `index.html` 的内联脚本先定主题，避免闪白。

承诺的三条，实现情况：

| 承诺 | 实现 |
|---|---|
| `useRunStream`：EventSource + 指数退避 | ✅ `web/src/useRunStream.ts`：0.5s 起翻倍、10s 封顶；重连后服务端会从头重放，靠单调递增的 `seq` 去重（比依赖 `Last-Event-ID` 更省事，因为我们自己控制重连时机） |
| 增量渲染节流 ~30fps | ✅ 事件先进缓冲，每 33ms 才 `setState` 一次 |
| 不做乐观更新，事件流唯一真相 | ✅ 界面全部由 `blocks.ts` 从事件折叠出来；审批按钮点了也只是发请求，等 `approval.resolved` 事件回来才改状态 |

额外的：

- 事件协议在 `web/src/types.ts` 里是**判别式联合**（discriminated union），字段写错
  编译期就报错。写这个类型时当场发现 `api.history` 的返回结构我是凭记忆写的
  （写成 `next`，实际是 `checkpoint_id` / `results`）
- `blocks.ts` 是纯函数，配了 21 条 vitest 用例（`npm test`；连同 `groupRuns.ts`、
  Markdown 解析一共 39 条）

---

### 8.1 通用工作台的证据与对照

文件选择记录在 `run.started` 中。单 Agent 和 Team 成功读取所选文件后，工具回执保存版本、返回行区间和原文。结论引用只能绑定此前的读取回执。测试验证匹配完整 pytest 节点名，参数值也是节点身份的一部分。

团队视图按轮次和成员归集分工、读取和评审。上下文检查器按 `llm.request` 的序号读取模型输入，再按该请求关联的 `context.selected` 解释压缩。含工作区文件的运行回放、模型输入和调试原文需要登录。

运行对照保留两侧的初始任务、追加指令和各自的执行证据。活动时长按各次执行区间相加。新 Team 记录累计 supervisor 和所有 worker 的模型调用用量；任一调用缺报或历史数据不足时，界面将总用量显示为未知。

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

**已落地**：单镜像（不需要 Node 阶段——前端是纯静态单页，原设计的多阶段构建用不上）、
`docker compose` 起 app + 可选 Caddy（自动 HTTPS），都在仓库根。

必须注意（逐条对应实现）：

| 要求 | 实现 | 位置 |
|---|---|---|
| `uvicorn --workers 1` | `uvicorn.run(..., workers=1)` 写死；compose 里 `replicas: 1` | `cli/main.py` |
| SSE 关代理缓冲 | Caddy `reverse_proxy { flush_interval -1 }`；app 里也带 `X-Accel-Buffering: no` | `Caddyfile` / `app.py` |
| 代理读超时 > run 时长 | Caddy 默认无响应超时；子进程本身**还没有超时**（见 §14.2） | — |
| EventSource 不能带 Header | 同源 cookie（`agent_session`），SSE 天然可用 | `auth.py` |
| 数据同卷持久化 | 命名卷 `agent-data` 挂 `/app/data`（checkpoint 库 + JSONL + 子进程输出） | `docker-compose.yml` |
| 非 root | `USER agent`（uid 10001），因为容器里 agent 能执行任意命令 | `Dockerfile` |
| 口令不走默认值 | `AGENT_WEB_PASSWORD` 是 compose 的必填变量，没设直接拒绝启动 | `docker-compose.yml` |

**上线还剩什么**：域名 + 服务器（`SITE_ADDRESS=你的域名` 后 `--profile proxy` 起 Caddy），
以及把 workspace 挂载从 `./.tmp/docker-work` 换成真实仓库目录。

---

## 11. 学习路线 = 里程碑

每个阶段学一个 LangGraph 概念，同时产出一个能看见的功能。**不学「为了学」，学完立刻用在产品里。**

| 阶段 | 学的 LangGraph 概念 | 产品产出 | 验收 | 状态 |
|---|---|---|---|---|
| **M0** | `StateGraph` / State TypedDict / **reducer** / 节点 / 条件边 / `compile` | CLI agent 能修 bug | 手写 ReAct，**不用** `create_agent` | ✅ |
| **M1** | **checkpointer** / `thread_id` / `get_state` / 中断后恢复 | 重启进程能接上 | 杀进程重启，run 继续 | ✅ |
| **M2** | **`interrupt()` + `Command(resume=)`** | 审批卡、反问 | 危险操作停下来等你点 | ✅ |
| **M3** | `ToolNode` / 并行 tool calls / **`Send`（map-reduce fan-out）** / `Command(goto)` | 并行子任务 + 合并 | 一个任务拆 3 路并发 | ✅ |
| **M4** | **子图 subgraph** / supervisor 多 agent / reflection 回环 | 多 agent 演示 | 编排 agent 分派给 2 个 worker | ✅ |
| **M5** | `stream_mode="custom"` / `get_state_history` **时间旅行** | 历史回放 UI | 回到第 N 步重跑 | ✅ |
| **M6** | 部署 + 可观测 | 上线 | 外网域名访问 | ⚠️ 应用层 + 容器化完成（Dockerfile / compose / Caddy 已构建并验证）；差真实域名与服务器 |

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

---

## 14. 实现偏差与已知限制（2026-12 记）

实现过程中改掉/简化了原设计的地方，以及**明确没做到**的部分。这一节比前 13 节更可信，
因为它写的是跑过的东西。

### 14.1 与原设计不同

| 原设计 | 实际做法 | 原因 |
|---|---|---|
| Vite + React + TS + Tailwind | **已按设计实现**（曾经先做了一版单页 vanilla，后来重写） | 见 §14.4 |
| `service/runs.py` 的 RunService | Web spawn `python -m cli.main ...` 子进程 | 少一层封装、进程隔离；代价是只能轮询日志 |
| 事件存 SQLite(WAL) EventStore | 只有 JSONL | 两层持久化目前只落地了 checkpointer 那层 |
| `gate → agent`（§5 的图） | 批准 → `tools`，拒绝 → `agent` | 按原样会让模型重复发同一个危险调用，撞 gate 死循环 |
| worker 全都能用工具 | M3 的 worker 是叶子节点；M4 的才是子图 | 分级学习：先学 `Send` 机制，再学子图 |

### 14.2 明确没做的

1. **部署只到容器层**：Dockerfile / compose / Caddyfile 都有了，镜像在本机构建并跑通
   （非 root、healthy、容器内发起 run 成功）；**没有**真实域名和服务器，所以 TLS 证书
   那一步没验证过。
2. **审批不是沙箱**：`policy.py` 是正则名单。真机上已经出现过一次绕过——
   `rm -f` 被拦后，模型改用 `python -c "os.remove(...)"` 删同样的文件。已补规则，
   但这是打地鼠；真正隔离要靠容器（§9 最后一行说的就是这个）。
3. **没有用户体系**：单口令 + 签名 cookie，改口令 = 所有会话失效；没有按用户权限。
4. **前端测试只覆盖纯逻辑**：`blocks.ts`（事件 → 时间线）21 条、`groupRuns.ts`
   （分组 / 过滤）10 条、Markdown 解析 8 条，共 39 条 vitest 用例，
   `tsc --noEmit` 兜类型，Python 侧还有「index.html 引用的 js/css 必须能取到」
   兜白屏；但组件行为、DOM 交互、SSE 重连退避都还没有测试（要接
   `@testing-library/react` + `jsdom`）。
5. **EventStore / 回放游标**：SSE 的重连靠自己重放 + `seq` 去重，没有独立的事件库，
   所以「跨 run 检索事件」做不到。
6. **审批只在 `run` 模式里**：`fanout` 的 worker 是叶子节点（没有工具），`team` 的
   worker 只有只读工具，所以这两条路径上根本没有 gate。要执行类动作就用 `run`
   （差别见 §5.5）——在子图里弹审批要同步「哪个 worker 在等」和「批准后回到哪个
   worker」，收益抵不上复杂度。

### 14.3 验收是怎么做的

| 里程碑 | 验证方式 |
|---|---|
| M0 | 修好 `examples/buggy_calc` 的 4 个红测试 |
| M1 | 真起一个 run，跑到第 2 步时 `job_kill` 杀进程，`agent resume` 接着跑完 |
| M2 | 真模型触发 `rm -rf` → 挂起 → `--approve` 执行；`ask_user` → 挂起 → `--answer` |
| M3 | 3 路并发各 0.25s，总墙钟 < 0.6s；`worker.result` 到达顺序乱序 = 并发证据 |
| M4 | 2 个 worker 子图各 3 步、5-6 次工具调用，评审一次通过 |
| M5 | `agent history` 列快照；`agent replay --step 5` 后历史从 9 个涨到 13 个（新分支） |
| M6 | 浏览器里登录 → 发起 run → 看流式输出；审批卡片上点批准；`agent demo` 回归 |

### 14.4 前端为什么先做了一版，又重写了

第一版为了省掉构建步骤，用单页 vanilla JS 写了 769 行（一个 `index.html` 装下全部）。
它跑通了，但代价逐渐显出来：

- 组件全挤成 12 个函数，`Timeline` 的每种卡片都在同一个 `render()` 里做 `if`
- **没有类型**：事件字段全靠约定，我把 `call_id` 写成 `id`、`output` 写成 `result`，
  界面少了一块才发现
- Markdown 是"拼字符串 + innerHTML"，XSS 全凭每条路径都记得转义
- §8 承诺的重连退避和 30fps 节流一条都没做

于是按原设计重写：`web/` 目录、Vite + React + TS + Tailwind、组件一件一文件、
事件协议做成判别式联合、Markdown 解析成 React 节点（浏览器天然转义）、
重连和节流都补上。代价是多了 Node 工具链和一次构建（`npm run build`），
换来的是改字段会编译报错、而不是上线后白屏。
