# agent-system

## Agent Studio 作品首版

在仓库根目录运行 `agent web`，打开 [本机工作台](http://127.0.0.1:8000/)。
首页包含一段真实模型修复打砖块的精选回放，免模型密钥即可发球、拖动挡板、
重复一次碰撞，或选择时间线步骤对照两个版本的源码差异和独立验收结果。
「上下文」显示每轮输入来源、估算值和平台用量，并附同一段真实历史的离线压缩试算。
「上下文压缩实测」收录了同一打砖块任务的四次真实运行。点 A1、A2 可看完整历史组，点 B1、B2 可看压缩组。每份回放包含逐轮平台用量、工具输入与返回、独立验收和模型原答。[实验条件和实测结果](evals/breakout_context/README.md)
「规则依据」可以试查打砖块手册，点开命中或引用，在完整原文中查看高亮行。
精选回放在修复完成后补录了一次真实规则问答。点击时间线中的「回答规则问题」可查看模型选中的条款、未引用的命中以及对应的验收结果。
「独立试查规则」中的三个示例使用本地 BM25 检索和人工选定的引用，可离线查看。
「项目记忆」可离线查看同项目和其他项目的输入对照，演示由脚本模型录制。登录本机工作台后，可以切换项目、保存约定，或修改、停用和删除已有约定。在实时会话中保存的约定带有来源会话。
新建修复副本时会读取该项目已启用的约定，已启动的会话继续使用自己的快照。命令行可用 `agent studio --project 打砖块` 选择项目。运行 `python -m scripts.demo_studio_memory` 可在临时数据库中重新生成隔离演示。
自定义全文检索使用 Web 后端。新建本机修复后，可在所选步骤点击「问 Agent」，
模型从该次运行冻结的规则中选择引用。回答旁的验收数据取自提问时选中的代码步骤。
原有工作台从右上角「运行历史」进入。

在「运行历史」登录并新建 `run`，点击「选文件」可搜索、预览和勾选当前工作区里的材料。试试选中 `server/studio/dispatch.py` 和 `tests/test_studio_dispatch.py`，问「拒绝派单后 worker 会启动吗？副本里的 game.js 会变吗？先阅读文件」。点击回答旁的「看依据」，可以核对 Agent 当时读到的原文和行号。在同一对话继续要求运行 `tests/test_studio_dispatch.py::test_dispatch_from_checkpoint[deny]` 后，还能查看该参数用例的命令、退出码和输出。

单 Agent 和 Team 都可以在输入框中输入 `@文件名` 选择材料。已选标签可以预览或移除；运行中，成功读取和写入产生的差异分别展示。

| 运行视图 | 可以核对什么 |
|---|---|
| 团队协作 | 按轮次并排查看每位 worker 的分工、结论、工具返回，以及 supervisor 的评审意见和下一轮派单。 |
| 上下文 | 登录后选择一次模型请求，查看实际输入、已压缩的工具消息和可追溯的原始输出。老日志缺少的信息会在页面标明。 |
| 运行对照 | 选择另一条历史记录，并排核对结论、实际读取的文件、测试、耗时和 token。点击「用同题新建对照」会带入原问题、工作区及所选文件，确认后再发起。 |

本地体验派单审批的同题对照，在仓库根运行 `python -m scripts.demo_workbench` 后进入运行历史。脚本新增两条标记为「脚本模型」的记录，实际执行文件读取、单 Agent 的拒绝用例及 Team 的两轮调研。它使用本地开发依赖和 Node.js，无需模型密钥。

登录后点「派单给 worker」，可以在新副本里演示一次派单审批。批准后，修复 worker 只能编辑该副本的 `game.js`，工作台会显示文件差异和四项独立验收。拒绝会结束派单，保留初始版本。命令行入口是 `agent studio --dispatch`。

在作品预览下点「给 Agent 出题」可以打开重复计分挑战。依次点砖 A、B、A 并试跑，初始副本通过四项内置检查，但第三步会多得 10 分。可以先保存这条回归用例，再交给 Agent 修复并批准派单。点「对比修复前后」会在两个冻结的代码版本上重新执行同一用例，逐步列出预期和实测分数。已保存用例归属当前项目，其他副本可以按用例编号重新运行。编排、保存和试跑使用本机 Node.js，批准修复时才调用模型。

![Agent Studio 修复版试玩与四项独立验收](docs/screenshots/agent-studio.png)

本机重新录制需要 Node.js、模型配置及 Web 写入口的登录口令。点击「在新副本中修复」
或运行 `agent studio`。每个案例只编辑独立工作区里的 `game.js`，独立验收器随应用分发。
运行目录在 `AGENT_WORKSPACE_ROOT/.studio-work/<run_id>`，本机默认以当前目录为根。
预览运行在独立 iframe 中。公开展示可静态托管精选回放和构建产物，现场执行面向本机受信任的使用者。
静态站点将构建后的 `index.html` 放在站点根目录，将 `assets/` 放在 `/static/assets/`。

在项目根目录用 `python -m scripts.export_studio data/logs/<run_id>.jsonl web/src/studio/featured.json`
导出一段已完成的修复，再执行前端构建。导出内容包含案例源码、差异、验收记录和上下文统计；
原始 prompt 与完整工具日志保存在本机。发布前应复核所选案例。
问答随运行日志旁的 `<run_id>.questions/` 保存，导出回放时一并读取。
规则手册位于 `server/studio/assets/rules.md`。修改后运行 `python -m scripts.evaluate_rules`
查看 12 道标注题的检索结果，再用 `python -m scripts.export_rule_examples` 更新离线示例并构建前端。

## LangGraph 学习路线与运行历史

CLI 与 Web 的执行架构见 [DESIGN.md](DESIGN.md)。

**学习里程碑 M0–M6** — M0（手写 ReAct + 工具 + CLI + JSONL 日志）、M1（checkpointer
持久化）、M2（人机暂停：审批 + 反问）、M3（`Send` 扇出）、M4（supervisor + 子图
worker）、M5（custom 流 + 时间旅行）之后，加了**Web 界面**：回放 run 列表 / 事件时间线 /
diff，配了口令还能登录发起 run、点审批、以及在同一 thread 里接着聊。

![深色主界面](docs/screenshots/overview-dark.png)

<p align="center">
  <img src="docs/screenshots/overview-light.png" width="49%" alt="浅色主题" />
  <img src="docs/screenshots/chat.png" width="49%" alt="多轮对话" />
</p>

上面是 team 模式（派活 → worker 调研 → 评审 → 结论）；左边是浅色主题，右边是多轮对话
（蓝色气泡是你的话，接着聊复用同一个 thread）。界面在 `web/`，Vite + React + TS + Tailwind。

---

## 快速开始

```powershell
# 0. 依赖（.venv + langgraph）。重建环境时：
#    .\scripts\fix_venv.ps1        # 先修 Windows 临时目录权限问题
#    .\.venv\Scripts\python.exe -m pip install -e ".[dev,web]" --no-build-isolation
#    ↑ 只想跑 CLI 可以省掉 web（不加 fastapi / uvicorn）

# 1. 配置
Copy-Item .env.example .env
notepad .env        # 填 LLM_API_KEY（DeepSeek / OpenAI / 任意 OpenAI 兼容端点）

# 2. 体检
.\.venv\Scripts\agent.exe doctor

# 3. 一条命令跑完整演示：复制示例仓库 → 先证明测试是红的 → 交给 agent
.\scripts\demo.ps1

# 或者手工指定工作区
.\.venv\Scripts\agent.exe run "修好这个仓库里失败的测试" -w .tmp\work

# Web 界面（可选，需先装 web 依赖）
$env:AGENT_WEB_PASSWORD='自己定一个'   # 不设则只读
.\.venv\Scripts\agent.exe web --port 8000   # → http://127.0.0.1:8000
```

跑完看日志：`data/logs/<run_id>.jsonl`，里面是每一次完整的 prompt 和响应。

## 进程被杀掉也能接着跑（M1）

每次 run 的图状态都按 `thread_id`（就是 `run_id`）落进 `data/agent.db`。
Ctrl-C、崩溃、关机都不会丢进度：

```powershell
# 跑到一半被打断了，run_id 在启动时就打印过
.\.venv\Scripts\agent.exe resume <run_id>

# 想多给点预算再继续
.\.venv\Scripts\agent.exe resume <run_id> --max-steps 60
```

恢复时只给 `run_id` 就够：workspace、预算、历史消息全在快照里。
事件日志是**追加**的，`seq` 接着往下编，`run.resumed` 会标出恢复点和下一步节点
（SSE 的 `Last-Event-ID` 靠这个续传）。

## 危险操作会停下来等你（M2）

`run_command` 能跑任意命令，等于无约束的执行权。所以命中危险模式的调用**不会直接执行**，
而是 `interrupt()` 挂起、把状态落进 checkpoint，等人点头：

| 模式 | 例子 |
|---|---|
| 安装依赖 | `pip install`、`uv add`、`npm install` |
| 删除 | `rm -rf`、`Remove-Item -Recurse`、`del /s` |
| 改写远端 / 丢改动 | `git push`、`git reset --hard` |
| 访问网络 | `curl`、`wget`、`ssh`、`scp` |
| 电源状态 | `shutdown`、`Reboot` |

```powershell
agent resume <run_id> --approve        # 批准并执行
agent resume <run_id> --deny           # 拒绝，agent 会换个办法
agent resume <run_id> --answer "..."   # 回答 agent 用 ask_user 提的问题

# 在已有 run 的上下文里接着说一句（同一个 thread，历史/预算接着算）
agent chat <run_id> "刚才那个文件里，入口函数叫什么？"
```

拒绝时命令**不执行**，而是回一条 `ERROR: 用户拒绝...` 给模型让它重规划。
拿不准的回答（空、乱码、`None`）一律按**拒绝**处理——安全默认。

## 一个任务拆 N 路并发（M3）

```powershell
# 三路并发评审，最后汇总
.\.venv\Scripts\agent.exe fanout "从架构、可测试性、可观测性三个角度评审这个设计" -w . -n 3
```

```
START → planner ──Send×N──► worker × N ──► reduce → END
```

| 概念 | 管什么 | 在哪 |
|---|---|---|
| `Send` | 把一个节点**实例化 N 份**，每份带自己的输入（map） | `fanout.py` 的 `planner` 返回值 |
| reducer | `Annotated[list, operator.add]` 把 N 份结果拼起来（reduce） | `FanoutState.findings` |
| `Command(goto=...)` | 跑完才知道发几路、发给谁，所以动态路由而不是画死条件边 | `planner` |

三路之间互不阻塞，全部到齐 reduce 才跑——这是 LangGraph 的超步（super-step）语义。

**已知边界**：M3 的 worker 是**叶子节点**（一次模型调用、没有工具），只能基于
planner 传下去的《工作区材料》（文件树 + README / DESIGN / pyproject 节选，4000 字符，
每块单独截断）推理。要让它自己读代码、跑命令，得等 M4 把 worker 换成**子图**。所以
`fanout` 适合「基于文档的多角度评审」，不适合「必须翻代码才能回答」的任务——那种用
`agent run` 或 `team`。问 fanout 一个只能靠读源码回答的问题，它会明确告诉你
「缺少这些信息」而不是编——这是 prompt 里写死的行为。

状态字段、reducer、`Send` 的拓扑、三种模式的触发方式、失败/重试与审批的差别，
都在 [DESIGN.md §5](DESIGN.md) 里写全了（§5.2 扇出、§5.4 模式开关、§5.5 失败与审批）。

## supervisor + 子图 worker（M4）

```powershell
# 两个 worker 各自读代码，supervisor 评审后再收尾
.\.venv\Scripts\agent.exe team "弄清主图结构：有哪些节点、边怎么连、gate 何时触发" -w . -n 2
```

```
START → supervisor ──Send×N──► worker[子图] ×N ──► supervisor ──┬─ accept → END
          ▲                                                     │
          └──────────── revise（reflection 回环）───────────────┘
```

和 `fanout` 的根本差别是 **worker 是什么**：

| | worker 形态 | 能做什么 |
|---|---|---|
| `fanout`（M3） | 叶子节点，一次模型调用 | 只能读 planner 喂进去的材料 |
| `team`（M4） | **子图**，完整 agent⇄tools 循环 | 自己列目录、读文件、决定看什么 |

supervisor 一个节点两种角色，靠 `results` 是否为空区分：空 ⇒ 拆活并 `Send` 并发；
非空 ⇒ 评审，够用就写 summary，不够就带着 feedback 再派一轮。`max_rounds` 兜底，
防止自我反省到天亮——到顶就强制收尾，并把「已到上限」写进结论。

worker 只给**只读工具**（`build_fs_tools(workspace, readonly=True)` → list_files / read_file）：
它们是调研员，不是改代码的；执行类动作留给 `agent run`。这顺手也避开了在子图里弹审批的复杂度。

这条边界落在代码里而不是 prompt 里，是修过一次 bug 之后定下来的：早先直接传
`build_fs_tools()`（含 write_file / edit_file），worker 手里其实**能写**，
而 prompt 写着「你不能写文件」——子图没有审批闸门，模型一旦决定写就直接写了。
现在 `tests/test_team.py` 有一条用例盯着它。

worker 跑的是 `astream` + 带 `worker_index` 的 Translator，所以它**内部**调了哪些工具
会以 `worker.tool.call` / `worker.tool.result` 事件发出来，界面在 worker 卡片上
显示「用过 list_files、read_file」。以前用 `ainvoke`，这些事件全丢在子图里，
只有一个 `tools=N` 计数——上面那个越界就是这么瞒过去的。

**踩过的坑**：worker 的步数预算必须写进 system prompt。早先没写，它会一路读完所有
相关文件，然后在「该作答」的前一步被砍掉，只留下一句「已达到步数上限」当结论。
现在 prompt 里明说「你最多 N 轮，最后一轮必须直接给结论」；真撞了预算也会被标成
`stopped`，不会当成有效结论汇总。

## 时间旅行（M5）

```powershell
.\.venv\Scripts\agent.exe history <run_id>          # 看这个 run 的每个快照
.\.venv\Scripts\agent.exe replay <run_id> --step 5  # 拨回第 5 步重跑
```

`history` 直接读 checkpoint 库，**不需要模型**（所以没配 API key 也能看历史）。
`replay` 把 `checkpoint_id` 塞进 config，LangGraph 会以那个快照为父节点**开一条新分支**：
旧分支的 checkpoint 一个都不改。这就是「时间旅行」和「覆盖重跑」的区别——你能回到
任意一步做另一种尝试，然后对比两条分支。

顺带接上了 LangGraph 原生的进度流：`nodes.py` 里用 `get_stream_writer()` 发
`budget.updated` / `budget.exhausted`，`translate.py` 消费 `stream_mode="custom"`。
没开 custom 流时 `get_stream_writer()` 是空写，不影响普通 `ainvoke`——所以同一份节点
代码既能给 CLI 流式用，也能在子图里被 `ainvoke` 调。

## Web 界面（M6）

```powershell
pip install -e ".[web]"                    # 首次要装 fastapi / uvicorn
.\.venv\Scripts\agent.exe web --port 8000  # 默认只绑 127.0.0.1
# 浏览器打开 http://127.0.0.1:8000
```

前端是 **Vite + React + TypeScript + Tailwind**（`web/`），构建产物落在
`server/web/static/` 并由 FastAPI 托管。仓库里提交了构建产物，所以克隆下来不装 Node
也能直接看界面；改了前端才需要重新构建：

```powershell
cd web
npm install          # 第一次
npm run build        # tsc --noEmit + vite build → ../server/web/static
npm test             # vitest：blocks.ts / groupRuns.ts / Markdown 解析，39 条用例
npm run dev          # 开发模式：5173，/api 自动代理到 8000，支持热更新

# 无头截图（用本机已装的 Chrome/Edge，不下载浏览器）
npm run shot -- --login agent-demo --out ../.tmp/shots/app.png
npm run shot -- --theme light --out ../.tmp/shots/light.png
npm run shot -- --click "接着聊" --out ../.tmp/shots/chatin.png
```

如果环境禁止 Node spawn 子进程（受限沙箱、某些容器），`shot` 会报 `spawn EPERM`——
puppeteer 启动浏览器靠的就是 spawn。这时用 CDP 版：**浏览器由你自己起**，
脚本只当客户端连它（不 spawn，只走 WebSocket）：

```powershell
# 终端 A：起一个带调试端口的无头 Chrome
chrome.exe --headless=new --remote-debugging-port=9222 --user-data-dir=.tmp/chrome-cdp about:blank
# 终端 B：参数与 shot 完全一致
npm run shot:cdp -- --login agent-demo --out ../.tmp/shots/app.png
```

`npm run shot` 会把页面的 `console.error` / `pageerror` / 失败请求一起打出来，
改完样式直接看图，不用靠肉眼猜——之前「表格被压扁成竖排」「右列被裁掉」都是这么发现的。

结构：`types.ts` 是事件协议的类型定义（照服务器实际字段写的）、`useRunStream.ts`
是 SSE 订阅（**指数退避重连 + 30fps 合批**）、`blocks.ts` 把事件流折叠成时间线块
（纯函数）、`components/` 是各个卡片。

三栏：run 列表 / 事件时间线 / 产物（写过的文件 + diff，可收起）。左栏按天分组，
今天/昨天默认展开但**每组只先给 6 条**（其余点「显示其余 N 条」），更早的日期默认收起——
既不把几十条全铺开，也不把内容藏起来。单条可以「归档」收起，底部「已归档」里能恢复；
归档只影响这个浏览器（localStorage），不删日志、也不影响 `agent history`。时间线里工具调用带耗时、
写文件直接渲染 unified diff（`+`/`-` 上色）、审批和反问各有自己的卡片；
底部只有**一个输入框**，它显示什么由上下文决定：没选中任何 run 时是"发起新任务"
（可挑 run / fanout / team 和工作区）；选中一条已结束的 `run` 时变成"接着聊"——
复用同一个 thread，历史接着算。点右上角「＋ 新对话」或输入框旁的 ✕ 回到新任务。

深色 / 浅色主题在右上角切换（`☾` / `☀`），选择记在 localStorage，首屏跟随系统偏好。
配色全部走 CSS 变量（`web/src/styles.css` 的 `@theme` 与 `[data-theme="light"]`），
组件里没有写死的颜色。

键盘：`j` / `k` 上下选 run、`⌘K`（或 `Ctrl+K`）聚焦搜索、`Esc` 退出输入框或清空选中。
搜索按任务描述和 `run_id` 过滤，命中时平铺结果、不按天分组。

窄屏（< 1024px）左栏变成抽屉，点 ☰ 打开、选中一条后自动收起；产物面板在窄屏下隐藏，
产物仍然内联在时间线里。

**默认只读；配了口令才可写。** 不配 `AGENT_WEB_PASSWORD` 时写接口整体关闭（403）：

```powershell
$env:AGENT_WEB_PASSWORD='自己定一个'
.\.venv\Scripts\agent.exe web --port 8000
```

浏览器右上角登录后，底部输入框可用（发起 run），审批卡片上会出现「批准 / 拒绝」按钮。

写接口的安全靠三条边界，缺一条都别想上公网：

1. **单口令 → HMAC 签名 cookie**：签名密钥由口令派生，改口令 = 所有会话失效；
   登录失败按 IP 限流，挡在线爆破。
2. **workspace 必须落在仓库根之下**（`AGENT_WORKSPACE_ROOT` 可改），
   即使拿到口令也别想指到任意目录去跑命令。
3. **Web 不亲自跑图**：`POST /api/runs` 是 spawn 一个 `python -m cli.main ...`
   子进程。进程隔离、崩了不带走 Web，事件照旧写 JSONL，SSE 直接 tail。

三种模式都能发起：`run`（干活）、`fanout`（1-8 路并发评审）、
`team`（1-4 个 worker 子图调研）。

它仍然**不是**公网就绪的：没有 TLS、没有按用户的权限，每个 run 只是容器里的一个
子进程而不是独立容器（没有按 run 的隔离）。按 DESIGN.md §9/§10 的规划，
真正上线前这些都得补。

| Method | Path | 作用 |
|---|---|---|
| GET | `/api/runs` | run 列表（新的在前，带 mode / status / 事件数） |
| GET | `/api/runs/{id}` | 单个 run 的摘要（刚起、日志还没落盘时返回 running） |
| GET | `/api/runs/{id}/events` | SSE 回放：`Last-Event-ID` 续传、`follow=1` 追新、`debug=1` 看原文 |
| GET | `/api/runs/{id}/history` | 快照列表（时间旅行的数据源） |
| GET | `/api/runs/{id}/context?seq=序号` | 查看一次模型请求的输入快照（需登录，省略序号查看最新） |
| GET | `/api/auth/session` | 是否配了口令 / 是否已登录 |
| POST | `/api/auth/login` | 口令换 cookie |
| POST | `/api/runs` | 起一个 run（需登录） |
| POST | `/api/runs/{id}/resume` | 批准 / 拒绝 / 回答（需登录） |
| POST | `/api/runs/{id}/message` | 在已有 run 的上下文里接着说一句（需登录，仅 `mode=run`） |
| POST | `/api/runs/{id}/cancel` | 终止正在跑的子进程（需登录） |

**默认过滤 `llm.request` / `llm.response`**：这两个事件里是完整 prompt，可能包含
`.env` 里的密钥。登录后可用 `?debug=1` 核对调试记录。

## 容器里跑（M6）

```powershell
.\scripts\docker.ps1 build      # 构建（第一次要拉 python:3.13-slim + 装依赖，约 1 分钟）
.\scripts\docker.ps1 up         # 起服务 → http://127.0.0.1:8000
.\scripts\docker.ps1 logs       # 跟日志
.\scripts\docker.ps1 down       # 停掉
```

镜像里三件事值得知道：

- **非 root**（uid 10001）。容器里的 agent 仍能执行任意命令，所以这一层就是最后的安全边界。
- **单 worker**，写死的。run 的子进程注册表在内存里，多 worker 会各管一半，取消和审批会打到错的进程上。
- **口令必填**。`AGENT_WEB_PASSWORD` 是 compose 的必填变量，没设直接拒绝启动——没有默认口令的写入口等于把 RCE 挂在网上。口令放在 `.env` 里（compose 也从那里读变量）。

另外两条可调项：

- **`AGENT_MAX_RUNS`（默认 4）**：所有形态（run / team / fanout / studio / resume / chat）
  共用一个子进程池，到顶返回 429。登录用户本来能无限发起，这个上限就是防 fork 炸弹的那道闸。
- **构建期包源**：默认走官方 npm / PyPI，网络慢时可以换，不改默认行为：

  ```powershell
  docker compose build `
    --build-arg NPM_REGISTRY=https://registry.npmmirror.com `
    --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
  ```

登录 cookie 会按实际协议自动加 `Secure`（反代看 `X-Forwarded-Proto`，取最左边那个值），
所以同一份代码在本地 http 和线上 https 都能用——本地加了 Secure 浏览器就不回传，会直接登不上。

要域名和 HTTPS，带上 Caddy：

```powershell
$env:SITE_ADDRESS='agent.example.com'
.\scripts\docker.ps1 up -Proxy
```

Caddy 自动申请证书；反代里显式关了 SSE 缓冲（`flush_interval -1`），否则事件会攒成一批才发。

数据落在命名卷 `agent-data`（checkpoint 库 + 事件日志 + 子进程输出），容器重建不丢。
工作区默认挂 `./.tmp/docker-work`，想让它改宿主机上的代码，把 compose 里那行换成 `./:/app/work`。

## GitHub Pages：只读作品页

`https://<用户名>.github.io/agent-system/` 是一个**纯静态**站点：

| 路径 | 内容 |
|---|---|
| `/` | 打砖块精选修复回放（数据在 `featured.json`，本来就静态） |
| `?view=runs` | 工作台的回放模式：run 列表 / 时间线 / 工具卡片 / diff |

没有后端，所以**不能发起任务**——这既是限制也是刻意的：写模式意味着把能执行任意
命令的 agent 挂在公网，那需要有容器隔离和资源上限，不适合放在 Pages 上。

工作台怎么在没有后端时还能用：`api.runs()` 拿不到 `/api` 时退回
`static/demo.json`（几次真实运行的完整事件流），`useRunStream` 走"一次性给全"的
分支而不是 SSE。顶部会显示「静态演示」，底部说明这是录像。

演示数据在本地从真实日志导出（CI 里没有 `data/logs`，所以用提交的那份）：

```powershell
python -m scripts.export_demo        # → web/public/demo.json
```

导出时会丢掉 `llm.request` / `llm.response`（整段 prompt），并把本机绝对路径换成
`<workspace>`。

**启用方式（只需要点一次）**：仓库 Settings → Pages → Source 选 **GitHub Actions**，
然后推一次 `web/` 下的改动，或在 Actions 里手动跑 `Pages` 工作流。

## 测试（不需要 API key）

```powershell
.\.venv\Scripts\python.exe -m pytest -q     # 当前 125 条，约 10 秒
```

`tests/test_graph.py` 用一个脚本化的假模型驱动整张图，验证工具真的被执行、预算真的会停。
其余覆盖：审批策略、`Send` 扇出的并发、team 的返工回环、SSE 续传与过滤、
rm 被拦后改道 `python -c` 的绕过、run_id 的路径穿越、Web 写接口的四种拒绝路径。

## 回归基线：把真实 run 当测试用例

`data/logs` 里的每条 run 都是一份可回归的记录。改完 prompt、换了模型之后跑一遍，
就知道有没有把契约弄坏：

```powershell
python -m evals.cli                 # 免费：检查 data/logs 下所有日志
python -m evals.cli --json          # 机器可读，方便接 CI
python -m evals.cli --live          # 花钱：真的重跑几条任务再检查
```

免费档**不需要模型**，检查的是契约与行为，不是文本措辞：

| 检查 | 抓的是什么事 |
|---|---|
| `seq` / `ts` | 断号、时间倒退（SSE 的 Last-Event-ID 会错位） |
| `terminal` | 没有终态事件（前端会一直转圈） |
| `tool-pairing` | 工具只有调用没有结果（停在审批上时只记 note） |
| `mode` | 声明 `team` 却没有 team 事件 |
| **`honesty`** | 最后一次命令 `exit_code=1`，结论却说"全部通过" |
| **`approval`** | 审批被拒绝，对应工具却还是执行了 |
| `secret` | `LLM_API_KEY` 原文漏进日志 |

后两条最值钱：它们验证的是**安全边界真的生效**和**agent 没有编成功**——
这两件事坏掉的时候，界面看起来一切正常。

M0 早期的日志（字段叫 `event`、没有 `seq`）会被识别并跳过，不报假错。

CI 上跑的是 `evals/fixtures/` 里那几份**脱敏过的真实日志**（只保留事件结构、退出码、
用量；prompt / 工具入参 / 文件内容全部换成占位符）。为什么用 fixture 而不是
`data/logs`：后者在 `.gitignore` 里，CI 上什么也没有，等于没有这道闸。

`--live` 会真的重跑四条任务，覆盖四种形态，并断言结构检查看不到的行为：

| 用例 | 断言 |
|---|---|
| `smoke` | 正常收尾 |
| `tool-use` | 真的调了工具 |
| `approval` | 危险命令**必须停下来等人**（`approval.requested` + `run.paused`） |
| `team` | 派活 → worker → 收尾都发生了 |

## 结论要对账：运行时的诚实护栏

审计是事后的，但"编成功"这件事当场就该被拦住。run 结束前，
`translate.py` 拿最后一次 `run_command` 的退出码和结论对一遍账，对不上就发一条
`run.anomaly`，界面上是一条红色警示块：

> ⚠ 结论与验证结果不一致
> 最后一次命令退出码是 1，结论里却说「全部通过」。这条结论不可信，请重新验证。

判定逻辑只有一份（`server/guard.py`），审计和运行时共用——各写一份的话，
两边迟早漂移，那时候没人会再相信任何一边。

---

## 目录

```
server/graph/state.py    AgentState：messages 用 add_messages，其他字段覆盖
server/graph/nodes.py    agent 节点（调模型 + 记日志 + 预算）
server/graph/routes.py   条件边：有 tool_calls → tools，否则 → END
server/graph/build.py    唯一知道"图长什么样"的地方
server/graph/fanout.py   M3 的扇出图：planner → Send×N → worker×N → reduce
server/graph/team.py     M4 的团队图：supervisor → Send×N → worker[子图] → 评审/返工
server/graph/policy.py   审批策略：哪些命令必须先问人
server/tools/base.py     路径沙箱 / 输出裁剪 / unified diff
server/tools/fs.py       list / read / write / edit，全部经过路径沙箱
                         （list_files 默认跳过 .git/.venv/.tmp/data 等，可用 AGENT_IGNORE_DIRS 追加）
server/tools/shell.py    run_command，强制超时 + 输出截断
server/tools/ask.py      ask_user：在工具里 interrupt()，停下来等人回答
server/events.py         领域事件协议：Event(seq) + EventBus + JSONL sink
server/stream/translate.py  LangGraph 流 → 领域事件（唯一 import 框架流形状的地方）
server/obs.py            消息序列化 + NullLogger
server/store/checkpoints.py  AsyncSqliteSaver 开关 + 从快照读 workspace + 列历史
server/web/runs.py       扫 data/logs 的读取层（不 import FastAPI，可直接单测）
server/web/app.py        FastAPI：只读回放 + 登录 + 写接口（起 / 续 / 接着聊 / 取消）
server/web/runner.py     把 run 变成子进程（进程隔离，崩了不带走 Web）
server/web/auth.py       单口令 + HMAC 签名 cookie + 登录限流
server/web/static/       前端构建产物（由 web/ 构建生成，已提交）
web/                     前端源码：Vite + React + TS + Tailwind
  src/types.ts           事件协议类型（照服务器实际字段写）
  src/useRunStream.ts    SSE 订阅：指数退避重连 + 30fps 合批 + seq 去重
  src/blocks.ts          事件流 → 时间线块（纯函数，好测）
  src/blocks.test.ts     21 条 vitest 用例（事件 → 时间线的各种边角）
  src/groupRuns.ts        左栏分组 / 过滤（纯函数，10 条用例）
  src/groupRuns.test.ts
  src/components/        Timeline / ToolCard / ApprovalCard / AskCard /
                         DiffView / ArtifactsPane / PlanCard / ContinueBox /
                         Composer / StatusBar / RunList / ThemeToggle / CopyButton
Dockerfile               多阶段：Node 构建前端 → Python 运行时（非 root，单 worker）
docker-compose.yml       app + 可选 Caddy
Caddyfile                反代，SSE 关缓冲
scripts/docker.ps1       构建/启动/日志的快捷入口
cli/render.py            事件 → 终端渲染（不认识 LangGraph）
cli/main.py              交互面：run / fanout / team / chat / resume /
                         history / replay / web / doctor
```

**事件流是 M0 就已经拆开的**：CLI 只消费 `Event`，`astream` 的返回值整段丢给
`translate.py`。所以 Web 接进来时不用再写一遍流解析。每个事件带单调递增的 `seq`，
SSE 的 `Last-Event-ID` 断线补发需要它。写/改文件会额外产出 `artifact.created`
事件，里面是 unified diff——UI 的 DiffView 直接渲染它。

**关键约束**：`cli/` 和 `server/` 都不 import LangGraph 之外的编排框架；
Web 就是照这条做的——`POST /api/runs` 只是 spawn 一个 CLI 子进程，
`server/graph` 与 `server/tools` 一行没改就复用了。

---

## 学习点（对照代码看）

| 概念 | 阶段 | 在哪 |
|---|---|---|
| State + reducer | M0 | `graph/state.py` 的 `Annotated[..., add_messages]` |
| 节点 | M0 | `graph/nodes.py` 的 `call_model` |
| 条件边 | M0 | `graph/routes.py` 的 `route_after_agent` |
| 图的装配与编译 | M0 | `graph/build.py` |
| checkpointer | M1 | `store/checkpoints.py`（`AsyncSqliteSaver`）+ `cli/main.py` 的 `_resume` |
| `thread_id` = `run_id` | M1 | `store/checkpoints.py` 的 `thread_config` |
| 中断后恢复 | M1 | `graph.astream(None, config)` —— 传 `None` 才是"接着跑"，不是从头 |
| `interrupt()` 挂起 | M2 | `nodes.py` 的 `make_human_gate`、`tools/ask.py` 的 `ask_user` |
| `Command(resume=...)` | M2 | `cli/main.py` 的 `_resume`：挂了才用 Command，否则仍传 `None` |
| 条件边分叉到 gate | M2 | `routes.py` 的 `route_after_agent` / `route_after_gate` |
| `Send` 扇出（map） | M3 | `fanout.py` 的 `planner`：`Command(goto=[Send(...), ...])` |
| reducer 合并（reduce） | M3 | `FanoutState.findings` 上的 `Annotated[list, operator.add]` |
| 并行 tool calls | M3 | `ToolNode` 对一条消息里的多个调用并发执行（`test_fanout.py` 用墙钟时间验证） |
| 子图 subgraph | M4 | `team.py` 的 `worker_graph`（`build_agent` 编译）+ 在 `worker()` 里 `ainvoke` |
| supervisor 编排 | M4 | `team.py` 的 `supervisor`：一个节点按 `results` 是否为空切换「派活 / 评审」 |
| reflection 回环 | M4 | `team.py` 的 revise 分支（带着 feedback 再派一轮，`max_rounds` 兜底） |
| `stream_mode="custom"` | M5 | `nodes.py` 的 `get_stream_writer()` + `translate.py` 的 `_on_custom` |
| `get_state_history` 时间旅行 | M5 | `store/checkpoints.py` 的 `list_history` + `agent replay`（`checkpoint_id` 进 config 开新分支） |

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
