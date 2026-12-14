import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api } from "./api";
import { buildTimeline } from "./blocks";
import { historyIndex } from "./history";
import { evidenceIndex } from "./evidence";
import type { Claim } from "./evidence";
import { EvidencePanel } from "./components/EvidencePanel";
import type { Block } from "./blocks";
import { filterRuns } from "./groupRuns";
import { ArtifactsPane } from "./components/ArtifactsPane";
import { Composer } from "./components/Composer";
import type { TaskDraft } from "./components/Composer";
import { TeamInvestigation } from "./components/TeamInvestigation";
import { ContextInspector } from "./components/ContextInspector";
import { BlindReview } from "./components/BlindReview";
import type { ReviewDraft } from "./components/BlindReview";
import { RunComparison } from "./components/RunComparison";
import { ContinueBox } from "./components/ContinueBox";
import { LoginForm } from "./components/LoginForm";
import { RunList } from "./components/RunList";
import { StatusBar } from "./components/StatusBar";
import { ThemeToggle } from "./components/ThemeToggle";
import { Timeline } from "./components/Timeline";
import type { RunMode, RunSummaryRow, Session } from "./types";
import { useRunStream } from "./useRunStream";

type Artifact = Extract<Block, { kind: "artifact" }>;
type RunView = "时间线" | "团队协作" | "上下文" | "运行对照";
const panels: Record<RunView, string> = {时间线:"timeline", 团队协作:"team", 上下文:"context", 运行对照:"compare"};

export default function App() {
  const [blind,setBlind] = useState<{draft?:ReviewDraft; initial?:string}|null>(()=>{
    const id=new URLSearchParams(location.search).get("blind");return id?{initial:id}:null;
  });
  const [session, setSession] = useState<Session | null>(null);
  const [runs, setRuns] = useState<RunSummaryRow[]>([]);
  const [current, setCurrent] = useState<RunSummaryRow | null>(null);
  const [nonce, setNonce] = useState(0);
  const [continuation, setContinuation] = useState<{ runId: string; after: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** 没有后端时退回录像数据（GitHub Pages 就靠这个） */
  const [demo, setDemo] = useState(false);
  // null = 跟随内容自动决定（有产物才显示），用户点过之后才变成显式开关
  const [artifactsOverride, setArtifactsOverride] = useState<boolean | null>(null);
  const [atBottom, setAtBottom] = useState(true);
  const [composerFocus, setComposerFocus] = useState(0);
  const [draft, setDraft] = useState<TaskDraft>();
  const composing = useRef(false);
  const [requested] = useState(() => new URLSearchParams(window.location.search));
  const [section, setSection] = useState<{ runId: string; view: RunView } | undefined>(() => {
    const runId = requested.get("run");
    const view = (Object.keys(panels) as RunView[]).find(key => panels[key] === requested.get("panel"));
    return runId && view ? {runId, view} : undefined;
  });
  const view = current && section?.runId === current.run_id && (section.view !== "团队协作" || current.mode === "team")
    ? section.view : "时间线";
  const openDraft = useCallback((next?: TaskDraft) => {
    composing.current = true;
    setCurrent(null);
    setDraft(next);
    setComposerFocus(value => value + 1);
    setSidebarOpen(false);
  }, []);
  /** 递增即让左栏展开当前选中项所在的组（新建 run 时用） */
  const [expandSignal, setExpandSignal] = useState(0);
  const [query, setQuery] = useState("");
  const [focusSearch, setFocusSearch] = useState(0);
  // lg:flex keeps the desktop list visible. Only the narrow-screen drawer needs state.
  const [sidebarOpen, setSidebarOpen] = useState(false);
  // 默认显示工具卡片；关掉就是"只看对话"模式，选择记在本地
  const [showTools, setShowTools] = useState<boolean>(() => {
    try {
      return localStorage.getItem("showTools") !== "0";
    } catch {
      return true;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem("showTools", showTools ? "1" : "0");
    } catch {
      /* 隐私模式忽略 */
    }
  }, [showTools]);
  const currentRef = useRef<RunSummaryRow | null>(null);
  currentRef.current = current;
  // 归档只影响这个浏览器：隐藏不看的 run，不删日志
  const [archived, setArchived] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem("archivedRuns");
      return raw ? (JSON.parse(raw) as string[]) : [];
    } catch {
      return [];
    }
  });
  const archivedRef = useRef(archived);
  archivedRef.current = archived;

  useEffect(() => {
    try {
      localStorage.setItem("archivedRuns", JSON.stringify(archived));
    } catch {
      /* 隐私模式忽略 */
    }
  }, [archived]);

  const archiveRun = useCallback((runId: string) => {
    setArchived((prev) => (prev.includes(runId) ? prev : [...prev, runId]));
  }, []);

  const unarchiveRun = useCallback((runId: string) => {
    setArchived((prev) => prev.filter((id) => id !== runId));
  }, []);
  const scrollRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (view !== "时间线" && scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [current?.run_id, view]);
  const stickToBottom = useRef(true);
  /** 刚创建、日志还没落盘的 run：先挂在列表上，等后端列出来再换成真行 */
  const pendingRef = useRef<RunSummaryRow[]>([]);

  const refreshRuns = useCallback(async () => {
    try {
      const payload = await api.runs();
      const listed = new Set(payload.runs.map((row) => row.run_id));
      // 后端已经列出来的就不再算 pending；超过 2 分钟还列不出来说明子进程没起来
      const now = Date.now();
      pendingRef.current = pendingRef.current.filter(
        (row) =>
          !listed.has(row.run_id) && now - Date.parse(row.updated_at ?? "") < 120_000,
      );
      const merged = [...pendingRef.current, ...payload.runs];
      setRuns(merged);

      // 首次加载选中最新一条（时间线不至于空着），但左栏分组保持收起；
      // 选中的那条消失时清空——注意要在合并后的列表里找，否则刚创建的 run
      // 会因为"日志还没写出来"被误判成已删除，界面直接空掉（真踩过）
      const selected = currentRef.current;
      if (!selected && merged[0] && !composing.current) {
        setCurrent(merged.find(row => row.run_id === requested.get("run")) ?? merged[0]);
      } else if (selected) {
        const row = merged.find((item) => item.run_id === selected.run_id);
        if (!row) {
          setCurrent(null);
        } else if (
          row.status !== selected.status ||
          row.events !== selected.events ||
          row.task !== selected.task || row.workspace !== selected.workspace ||
          row.updated_at !== selected.updated_at
        ) {
          setCurrent({ ...selected, ...row });
        }
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [requested]);

  useEffect(() => {
    if (!current && !composing.current) return;
    const url = new URL(window.location.href);
    if (current) {
      url.searchParams.set("run", current.run_id);
      url.searchParams.set("panel", panels[view]);
    } else {
      url.searchParams.delete("run");
      url.searchParams.delete("panel");
    }
    window.history.replaceState(null, "", url);
  }, [current?.run_id, view]);

  useEffect(() => {
    void (async () => {
      try {
        setSession(await api.session());
      } catch {
        setSession({ write_enabled: false, authenticated: false });
      }
      await refreshRuns();
      // runs 那次调用会决定是不是静态演示（没有 /api 时退回录像）
      setDemo(api.demoMode());
    })();
  }, [refreshRuns]);

  const follow = current?.status === "running" || current?.status === "waiting";

  const requiresLogin = Boolean(current?.has_workspace_files && !session?.authenticated);
  const stream = useRunStream(requiresLogin ? null : current?.run_id ?? null, {
    follow,
    nonce,
    after: continuation?.runId === current?.run_id ? continuation?.after : undefined,
    onTerminal: () => void refreshRuns(),
  });

  const events = useMemo(() => stream.events.filter(event => event.run_id === current?.run_id), [stream.events, current?.run_id]);
  const timeline = useMemo(() => buildTimeline(events), [events]);
  const history = useMemo(() => historyIndex(events), [events]);
  const evidence = useMemo(() => evidenceIndex(events), [events]);
  const [shownClaim,setShownClaim] = useState<{run:string;claim:Claim} | null>(null);
  function jumpToEvent(seq: number) {
    if (!current) return;
    const worker = events.some(event => event.seq === seq && event.type === "worker.tool.result");
    setSection({runId: current.run_id, view: worker ? "团队协作" : "时间线"});
    setShownClaim(null);
    setShowTools(true);
    requestAnimationFrame(() => {
      const card = document.getElementById((worker ? "team-event-" : "proof-event-") + seq);
      if (card) {
        for (let p: HTMLElement | null = card; p; p = p.parentElement) {
          if (p instanceof HTMLDetailsElement) p.open = true;
        }
        card.focus({preventScroll: true});
        card.scrollIntoView({block: "center"});
      }
    });
  }

  // 状态以**事件流**为准：列表里的 status 是刷新那一刻的快照，
  // run 刚暂停时它还是 running，审批按钮就会不出现（真踩过）
  const liveStatus = stream.phase ?? current?.status ?? null;
  const startingChat = !current && Boolean(session?.authenticated);

  const canAct = Boolean(session?.authenticated) && liveStatus === "waiting";

  // j/k 用它决定顺序：跟左栏显示的完全一致（已归档 + 搜索过滤后）
  const visibleRuns = useMemo(() => filterRuns(runs, archived, query), [runs, archived, query]);

  const moveSelection = useCallback(
    (delta: number) => {
      if (visibleRuns.length === 0) return;
      const index = visibleRuns.findIndex((row) => row.run_id === currentRef.current?.run_id);
      const next =
        index < 0
          ? delta > 0
            ? 0
            : visibleRuns.length - 1
          : Math.min(visibleRuns.length - 1, Math.max(0, index + delta));
      setCurrent(visibleRuns[next] ?? null);
    },
    [visibleRuns],
  );

  // 键盘：j/k 选 run、⌘K 搜、Esc 退出输入或清空选中
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target?.closest("dialog[open]")) return;
      const typing =
        !!target &&
        (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable);

      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setFocusSearch((value) => value + 1);
        return;
      }

      if (event.key === "Escape") {
        if (typing) {
          target?.blur();
          return;
        }
        openDraft();
        return;
      }

      if (typing || event.metaKey || event.ctrlKey || event.altKey) return;

      if (event.key === "j" || event.key === "k") {
        event.preventDefault();
        moveSelection(event.key === "j" ? 1 : -1);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [moveSelection, openDraft]);

  // 只有 run 模式有对话上下文；fanout / team 是任务型的，接着聊没意义
  const canContinue =
    Boolean(session?.authenticated) &&
    current?.mode === "run" &&
    (liveStatus === "finished" || liveStatus === "failed");

  const sendMessage = useCallback(async (text: string, ids?: string[]) => {
    const runId = currentRef.current?.run_id;
    if (!runId) return false;
    try {
      await api.send(runId, text, ids);
      setContinuation({runId, after: stream.events.at(-1)?.seq ?? 0});
      setCurrent((prev) => (prev?.run_id === runId ? { ...prev, status: "running" } : prev));
      setNonce((value) => value + 1);
      setError(null);
      return true;
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
      return false;
    }
  }, [stream.events]);

  const resume = useCallback(
    async (runId: string, body: Record<string, unknown>) => {
      try {
        await api.resume(runId, body);
        // 续跑是新的子进程，事件追加到同一个日志——重新订阅才看得到后续
        setContinuation({runId, after: stream.events.at(-1)?.seq ?? 0});
        setCurrent((prev) => (prev?.run_id === runId ? { ...prev, status: "running" } : prev));
        setNonce((value) => value + 1);
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    },
    [stream.events],
  );

  const create = useCallback(
    async (body: Parameters<typeof api.create>[0]) => {
      try {
        const created = await api.create(body);
        const placeholder: RunSummaryRow = {
          run_id: created.run_id,
          mode: created.mode,
          task: body.task,
          model: null,
          workspace: body.workspace,
          events: 0,
          status: "running",
          updated_at: new Date().toISOString(),
        };
        // 立刻同步 ref：紧接着的 refreshRuns 是异步的，别让它拿旧选中项把新的覆盖掉
        currentRef.current = placeholder;
        composing.current = false;
        setDraft(undefined);
        setCurrent(placeholder);
        // 新 run 的日志要等 CLI 起来才写出来，这期间后端列表里还没有它；
        // 先挂进 pending，否则 refreshRuns 会以为"选中的 run 没了"把界面清空
        pendingRef.current = [placeholder, ...pendingRef.current];
        setRuns((prev) => [
          placeholder,
          ...prev.filter((row) => row.run_id !== created.run_id),
        ]);
        setNonce((value) => value + 1);
        setExpandSignal((value) => value + 1);
        setError(null);
        void refreshRuns();
        return true;
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
        return false;
      }
    },
    [refreshRuns],
  );

  const cancel = useCallback(async () => {
    const runId = currentRef.current?.run_id;
    if (!runId) return;
    try {
      await api.cancel(runId);
      void refreshRuns();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    }
  }, [refreshRuns]);

  /** 失败后重跑：同一个任务和模式，新开一个 run */
  const retry = useCallback(() => {
    const run = currentRef.current;
    if (!run?.task) return;
    const mode: RunMode = run.mode === "fanout" || run.mode === "team" ? run.mode : "run";
    const firstTurnEnd = stream.events.find(e => e.type === "run.continued")?.seq ?? Infinity;
    const materials = stream.events.find(e => e.type === "chat.materials" && e.seq < firstTurnEnd);
    const ids = materials?.type === "chat.materials" ? materials.data.files.map(file => file.id) : undefined;
    void create({ task: run.task, workspace: run.workspace, mode, n: null, selected_files:evidence.files, attachment_ids:ids });
  }, [create,evidence.files,stream.events]);

  const artifacts = useMemo(
    () => timeline.blocks.filter((block): block is Artifact => block.kind === "artifact"),
    [timeline.blocks],
  );

  // 各轮运行时长之和（不含轮与轮之间的空闲）
  const elapsedMs = timeline.activeMs > 0 ? timeline.activeMs : null;

  // 没产物的 run 不该白占 340px——跟着内容走，除非用户手动点过
  const artifactsVisible = artifactsOverride ?? artifacts.length > 0;

  // 切 run 时：正在跑或等你审批的跟到底部（要操作的东西在最后），已结束的从头读
  useEffect(() => {
    stickToBottom.current = liveStatus === "running" || liveStatus === "waiting";
    setArtifactsOverride(null);
  }, [current?.run_id, liveStatus]);

  // 用户在底部附近时才自动滚动；他自己往上翻了就别抢
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const onScroll = () => {
      const nearBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 80;
      stickToBottom.current = nearBottom;
      setAtBottom(nearBottom);
    };
    element.addEventListener("scroll", onScroll, { passive: true });
    return () => element.removeEventListener("scroll", onScroll);
  }, [startingChat]);

  useEffect(() => {
    const element = scrollRef.current;
    if (element && view === "时间线" && stickToBottom.current) {
      element.scrollTop = element.scrollHeight;
      setAtBottom(true);
    }
  }, [timeline.blocks, view]);

  const badge = !session
    ? "…"
    : !session.write_enabled
      ? "只读"
      : session.authenticated
        ? "可发起"
        : "回放（可写）";
  const badgeClass =
    session?.write_enabled && session.authenticated
      ? "rounded-full border border-ok/30 bg-ok/10 px-2 py-0.5 text-[10.5px] tracking-wide text-ok"
      : "rounded-full border border-line bg-panel2 px-2 py-0.5 text-[10.5px] tracking-wide text-dim";

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-12 shrink-0 items-center gap-2 overflow-hidden border-b border-line px-3 sm:gap-3 sm:px-4">
        <button
          type="button"
          aria-label="切换列表"
          onClick={() => setSidebarOpen((value) => !value)}
          className="shrink-0 rounded-md border border-line px-2 py-0.5 text-[12px] text-dim transition-colors hover:text-text lg:hidden"
        >
          ☰
        </button>
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-md bg-gradient-to-br from-brand-from to-brand-to text-[11px] font-bold text-brand-ink shadow-[0_0_14px_color-mix(in_srgb,var(--color-accent)_35%,transparent)]">
          A
        </span>
        {/* 窄屏只留标志方块：整个标题挤在这里会把每一项都压成竖排 */}
        <a href="/" className="hidden whitespace-nowrap text-[13.5px] font-semibold tracking-tight sm:inline">
          Agent Studio
        </a>
        <span className={`${badgeClass} hidden whitespace-nowrap sm:inline-block`}>{badge}</span>
        {demo && (
          <span className="hidden shrink-0 whitespace-nowrap rounded-full border border-warn/40 bg-warn/10 px-2 py-0.5 text-[10.5px] text-warn sm:inline-block">
            静态演示
          </span>
        )}
        <span className="tnum hidden whitespace-nowrap text-[11.5px] text-dim/80 sm:inline">
          {runs.length} runs
        </span>

        <button
          type="button"
          aria-label="新对话" title="新对话（回到发起新任务）"
          onClick={() => openDraft()}
          className="shrink-0 whitespace-nowrap rounded-md border border-line px-2 py-0.5 text-[11.5px] text-dim transition-colors hover:border-dim/40 hover:text-text"
        >
          ＋<span className="hidden sm:inline"> 新对话</span>
        </button>

        <div className="ml-auto flex shrink-0 items-center gap-2 sm:gap-3">
          {error && (
            <span
              className="max-w-[100px] truncate text-[11.5px] text-err sm:max-w-[340px]"
              title={error}
            >
              {error}
            </span>
          )}
          <ThemeToggle />
          {session?.authenticated ? (
            <span className="hidden items-center gap-1.5 text-[11.5px] text-ok sm:flex">
              <span className="inline-block h-1.5 w-1.5 rounded-full bg-ok" />
              已登录
            </span>
          ) : session?.write_enabled ? (
            <LoginForm
              onLogin={async (password) => {
                await api.login(password);
                setSession(await api.session());
                void refreshRuns();
              }}
            />
          ) : null}
        </div>
      </header>
      {blind && session?.authenticated && <BlindReview {...blind} close={()=>setBlind(null)}/>}

      <div className="relative flex min-h-0 flex-1">
        {/* 窄屏是抽屉，lg 以上常驻；点条目后自动收起 */}
        <aside
          className={`${
            sidebarOpen ? "flex" : "hidden"
          } absolute inset-y-0 left-0 z-30 w-[282px] shrink-0 flex-col border-r border-line bg-panel shadow-xl lg:static lg:z-auto lg:flex lg:shadow-none`}
        >
          <RunList
            runs={runs}
            currentRun={current?.run_id ?? null}
            onSelect={(run) => {
              composing.current = false;
              setDraft(undefined);
              setCurrent(run);
              setSidebarOpen(false);
            }}
            archived={archived}
            onArchive={archiveRun}
            onUnarchive={unarchiveRun}
            expandSignal={expandSignal}
            query={query}
            onQueryChange={setQuery}
            focusSignal={focusSearch}
          />
        </aside>

        {sidebarOpen && (
          <button
            type="button"
            aria-label="关闭列表"
            onClick={() => setSidebarOpen(false)}
            className="absolute inset-0 z-20 bg-black/40 lg:hidden"
          />
        )}

        <main className="relative flex min-w-0 flex-1 flex-col">
          {/* 运行中的不确定进度条：给人的信号是"它还在动" */}
          {liveStatus === "running" && (
            <div className="h-[3px] shrink-0 overflow-hidden bg-line/20">
              <div className="sweeper h-full w-1/3 bg-gradient-to-r from-transparent via-accent to-transparent" />
            </div>
          )}
          {!startingChat && <StatusBar
            run={current}
            showRunId={view !== "团队协作"}
            status={liveStatus}
            budget={timeline.budget}
            connected={stream.connected}
            retries={stream.retries}
            ended={stream.ended}
            artifactCount={artifacts.length}
            artifactsOpen={artifactsVisible}
            elapsedMs={elapsedMs}
            showTools={showTools}
            onCancel={() => void cancel()}
            onToggleTools={() => {
              if (current) setSection({runId: current.run_id, view:"时间线"});
              setShowTools(value => view === "时间线" ? !value : true);
            }}
            onToggleArtifacts={() => {
              if (current) setSection({runId: current.run_id, view:"时间线"});
              setArtifactsOverride(view === "时间线" ? !artifactsVisible : true);
            }}
          />}
          {current && !requiresLogin && <nav className="work-nav" aria-label="运行视图">
            {(["时间线", ...(current.mode === "team" ? ["团队协作" as const] : []), "上下文", "运行对照"] as const).map(name =>
              <button type="button" key={name} aria-pressed={view === name}
                onClick={() => setSection({runId: current.run_id, view: name})}>{name}</button>)}
          </nav>}

          <div className="run-workspace">
          {!startingChat && <div className="relative flex min-h-0 min-w-0">
            <div ref={scrollRef} className="scroll-fade min-w-0 flex-1 overflow-y-auto">
              {current && !requiresLogin && view !== "时间线" ? (
                <div className="work-inspection" key={current.run_id + view}>
                  {view === "团队协作" && <TeamInvestigation events={events} task={current.task}
                    index={evidence} onEvidence={claim => setShownClaim({run: current.run_id, claim})}/>}
                  {view === "上下文" && <ContextInspector runId={current.run_id} events={events} history={history} jump={jumpToEvent}
                    authenticated={Boolean(session?.authenticated)} demo={demo}/>}
                  {view === "运行对照" && <RunComparison current={current} runs={runs} events={events}
                    authenticated={Boolean(session?.authenticated)} demo={demo}
                    actions={session?.authenticated && <>
                      {current.task && <button type="button" onClick={() => openDraft({task: current.task!, workspace: current.workspace ?? "",
                        files: evidence.files, mode: current.mode === "team" ? "run" : "team"})}>用同题新建对照</button>}
                      <button type="button" onClick={()=>setBlind({})}>同题盲评</button>
                    </>}/>}
                </div>
              ) : <>
              {current?.task && (
                <div className="mx-auto w-full max-w-[1120px] px-5 pt-4" tabIndex={-1} id={"proof-event-"+history.starts[0]}>
                  <div className="rounded-lg border border-line/60 bg-panel/40 px-3.5 py-2">
                    <div className="text-[10.5px] tracking-wider text-dim/70">任务</div>
                    <div className="mt-0.5 text-[12.5px] leading-relaxed text-text/90">
                      {current.task}
                    </div>
                    {evidence.files.length > 0 && (
                      <div className="work-chips">
                        {evidence.files.map(path => {
                          const read = evidence.reads.filter(r => r.kind !== "document" && r.path === path).at(-1);
                          const label = read?.kind === "source" ? "已读源码" : read ? "已读测试" : "已选择";
                          const change = artifacts.filter(item => item.path === path).at(-1);
                          return (
                            <span key={path} className="work-material"><button disabled={!read} onClick={() => read && setShownClaim({
                              run: current.run_id,
                              claim: {at: read.seq, text: path, reads: [read], targets: [], unmatched: []},
                            })}>
                              {path} · {label}
                            </button>{change && <button onClick={() => jumpToEvent(change.id)}>已修改 · 查看差异</button>}</span>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              )}
              {requiresLogin ? (
                <p className="px-5 py-4 text-sm text-dim">登录后可查看这次运行的工作区文件和结论依据。</p>
              ) : <Timeline
                key={current?.run_id} history={history} jump={jumpToEvent}
                evidence={evidence} onEvidence={claim=>current && setShownClaim({run:current.run_id,claim})}
                blocks={timeline.blocks}
                canAct={canAct}
                waiting={liveStatus === "waiting"}
                finished={liveStatus === "finished" || liveStatus === "failed"}
                showTools={showTools}
                hasRun={Boolean(current)}
                onSaveQuestion={session?.authenticated && current ? (original,seq)=>{
                  const follow=events.filter(e=>e.type==="run.continued" && e.seq<=seq).at(-1);
                  setBlind({draft:{original,prompt:follow?.type==="run.continued"?follow.data.text:current.task??"",workspace:current.workspace??"",files:evidence.files}});
                }:undefined}
                onRetry={retry}
                onDecide={(decision) => {
                  const runId = currentRef.current?.run_id;
                  if (runId) void resume(runId, { [decision]: true });
                }}
                onAnswer={(text) => {
                  const runId = currentRef.current?.run_id;
                  if (runId) void resume(runId, { answer: text });
                }}
              />}</>}
            </div>

            {shownClaim && current?.run_id===shownClaim.run && <EvidencePanel claim={shownClaim.claim} index={evidence}
              close={()=>setShownClaim(null)} jump={jumpToEvent}/>}
            {/* 长任务滚上去看历史后，给一条回到底部的捷径（结论在最后） */}
            {view === "时间线" && !atBottom && timeline.blocks.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  const element = scrollRef.current;
                  if (!element) return;
                  stickToBottom.current = true;
                  element.scrollTop = element.scrollHeight;
                  setAtBottom(true);
                }}
                className="absolute bottom-3 right-6 z-10 rounded-full border border-line bg-panel/95 px-3 py-1.5 text-[11.5px] text-dim shadow-lg backdrop-blur transition-colors hover:text-text"
              >
                ↓ 跳到结尾
              </button>
            )}
          </div>}

          {canContinue && current ? (
            <ContinueBox
              key={current.run_id}
              runId={current.run_id}
              workspace={current.studio_session ? undefined : current.workspace ?? ""}
              onSend={sendMessage}
              collapsible={view !== "时间线"}
            />
          ) : (
            <div className={startingChat ? "chat-start" : session?.authenticated ? "chat-dock" : undefined}
              hidden={!startingChat && (view === "团队协作" || Boolean(session?.authenticated)) && (liveStatus === "finished" || liveStatus === "failed")}>
              {startingChat && <h1>想一起解决什么问题？</h1>}
              <Composer
                key={composerFocus} draft={draft}
                disabled={!session?.authenticated}
                writeEnabled={Boolean(session?.write_enabled)}
                demo={demo}
                focusToken={composerFocus}
                onCreate={create}
              />
              {startingChat && runs.length === 0 && <button type="button"
                className="mt-3 text-sm text-dim hover:text-accent focus-visible:outline-accent"
                onClick={()=>setBlind({})}>从评测题开始</button>}
            </div>
          )}
          {!startingChat && view === "时间线" && artifactsVisible && (
            <div className="run-artifacts hidden xl:flex">
              <ArtifactsPane artifacts={artifacts} onClose={() => setArtifactsOverride(false)} />
            </div>
          )}
          </div>
        </main>
      </div>
    </div>
  );
}
