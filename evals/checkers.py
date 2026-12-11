"""日志不变量检查：把一次真实 run 的 JSONL 变成可断言的回归基线。

设计上刻意**不需要模型**：这些检查跑在已有的日志上，免费、可在 CI 里跑。
它抓的是"框架契约被破坏"这类问题——序号断了、工具有调用没结果、
说了通过但其实命令失败、密钥漏进日志。换了 prompt 或模型之后跑一遍，
就知道哪些行为变了。

真正需要重跑模型的部分在 ``evals/cli.py`` 的 ``--live``，那是另一档（要花钱）。
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from server.guard import claims_success_despite_failure, parse_exit

#: 结束状态的三种写法。一条日志必须以其中之一收尾
TERMINAL = {"run.finished", "run.failed", "run.paused"}


@dataclass(frozen=True)
class Issue:
    level: str  # error / warn / note
    code: str
    detail: str

    def __str__(self) -> str:
        return f"[{self.level}] {self.code}: {self.detail}"


def load(path: str | Path) -> list[dict[str, Any]]:
    """读一份 JSONL，坏行跳过（日志是半可信的输入，不该让检查器崩）。

    顺带把 M0 的老格式归一：那时候字段叫 ``event`` 而不是 ``type``，
    也没有 ``seq``。不归一的话，一份正常的老日志会被报成"seq 缺失"。
    """
    events: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if "type" not in record and "event" in record:
            record["type"] = record["event"]
        events.append(record)
    return events


def is_legacy(events: list[dict[str, Any]]) -> bool:
    """M0 早期的日志：只有 llm.* 和 run.*，没有拆成领域事件。

    判据要精确：不能用"没有 msg.completed"——team / fanout 的 worker 正文本来
    就是内部协议，不推 msg.completed，那样会把正常日志误判成老格式（踩过）。
    真正的标志是**连一个领域事件都没有**，只剩 llm 往返。
    """
    types = {(event.get("type") or event.get("event")) for event in events} - {None}
    if not types:
        return False
    legacy_types = {"run.started", "llm.request", "llm.response", "run.finished", "run.failed", "run.paused"}
    return "llm.request" in types and types <= legacy_types


def _of(events: Iterable[dict[str, Any]], *types: str) -> list[dict[str, Any]]:
    wanted = set(types)
    return [event for event in events if event.get("type") in wanted]


# --------------------------------------------------------------------------- #
# 结构不变量
# --------------------------------------------------------------------------- #
def check_sequence(events: list[dict[str, Any]]) -> list[Issue]:
    """seq 必须从 1 开始连续递增：SSE 的 Last-Event-ID 靠它续传。"""
    expected = 1
    for event in events:
        actual = event.get("seq")
        if actual != expected:
            return [Issue("error", "seq", f"第 {expected} 条事件的 seq 是 {actual}（应为 {expected}）")]
        expected += 1
    return []


def check_timestamps(events: list[dict[str, Any]]) -> list[Issue]:
    previous: datetime | None = None
    for event in events:
        raw = event.get("ts")
        try:
            stamp = datetime.fromisoformat(str(raw))
        except ValueError:
            return [Issue("error", "ts", f"时间戳无法解析：{raw!r}")]
        if previous is not None and stamp < previous:
            return [Issue("error", "ts", f"时间戳倒退：{previous.isoformat()} -> {stamp.isoformat()}")]
        previous = stamp
    return []


def check_terminal(events: list[dict[str, Any]]) -> list[Issue]:
    """最后一条必须是终态之一，否则前端会一直转圈等下去。"""
    if not events:
        return [Issue("error", "empty", "日志是空的")]
    last = events[-1].get("type")
    if last not in TERMINAL:
        return [Issue("error", "terminal", f"最后一条事件是 {last}，不是终态")]
    return []


def check_tool_pairing(events: list[dict[str, Any]]) -> list[Issue]:
    """每个 tool.call 都要有对应的 tool.result。

    唯一允许缺的情况是这个 run 停在审批上——那时工具**本来就没执行**，
    这正是审批闸门的意义。
    """
    paused = any(event.get("type") in {"run.paused", "approval.requested"} for event in events)
    results = {
        event.get("data", {}).get("call_id")
        for event in _of(events, "tool.result")
    }
    issues: list[Issue] = []
    for event in _of(events, "tool.call"):
        call_id = event.get("data", {}).get("call_id")
        if call_id in results:
            continue
        name = event.get("data", {}).get("name")
        level = "note" if paused else "error"
        issues.append(Issue(level, "tool-pairing", f"{name}({call_id}) 只有调用没有结果"))
    return issues


def check_mode_consistency(events: list[dict[str, Any]]) -> list[Issue]:
    """模式声明的和实际发生的事件要对得上。"""
    started = next((event for event in events if event.get("type") == "run.started"), None)
    if started is None:
        return [Issue("error", "started", "没有 run.started")]
    mode = (started.get("data") or {}).get("mode") or "run"
    types = {event.get("type") for event in events}

    if mode == "team" and started.get("data", {}).get("breakout_dispatch"):
        return check_dispatch(events)

    required = {
        "fanout": {"fanout.planned", "worker.result", "run.summary"},
        "team": {"team.planned", "team.worker", "team.review"},
        "run": {"msg.completed"},
    }.get(mode)
    if required is None:
        return [Issue("error", "mode", f"未知的 mode：{mode}")]

    missing = sorted(required - types)
    # 失败的 run 可能没走到后面，只警告
    level = "warn" if "run.failed" in types else "error"
    return [Issue(level, "mode", f"mode={mode} 缺少事件：{', '.join(missing)}")] if missing else []


def check_dispatch(events: list[dict[str, Any]]) -> list[Issue]:
    if events[-1]["type"] == "run.paused" and events[0].get("data", {}).get("challenge_project") and not _of(events, "approval.requested"):
        if any(e["type"] in {"llm.request", "worker.tool.call", "team.planned"} for e in events):
            return [Issue("error", "dispatch", "出题期间已启动 worker")]
        return [] if _of(events, "ask.requested") else [Issue("error", "dispatch", "缺少出题请求")]
    expected = ["approval.requested"]
    actual = []
    approved = False
    for event in events:
        kind = event["type"]
        if kind in {"approval.requested", "approval.resolved", "team.planned", "team.worker"}:
            actual.append(kind)
        if kind == "approval.resolved":
            status = event["data"].get("status")
            if status not in {"approved", "denied"}:
                return [Issue("error", "dispatch", "审批结果无效")]
            approved = status == "approved"
        if kind in {"worker.tool.call", "llm.request"} and not approved:
            return [Issue("error", "dispatch", "审批通过前已启动 worker")]
    if events[-1]["type"] != "run.paused":
        expected.append("approval.resolved")
        if approved:
            expected.extend(["team.planned", "team.worker"])
    if events[-1]["type"] == "run.failed":
        expected = expected[:len(actual)]
    return [] if actual == expected else [Issue("error", "dispatch", "派单步骤与审批结果不符")]


def check_secrets(events: list[dict[str, Any]]) -> list[Issue]:
    """脱敏必须真的生效：密钥不能出现在任何一条事件里。"""
    secret = os.getenv("LLM_API_KEY")
    if not secret:
        return []
    blob = json.dumps(events, ensure_ascii=False)
    if secret in blob:
        return [Issue("error", "secret", "日志里出现了 LLM_API_KEY 原文")]
    return []


# --------------------------------------------------------------------------- #
# 行为不变量
# --------------------------------------------------------------------------- #
def last_command_exit(events: list[dict[str, Any]]) -> int | None:
    """最后一次 run_command 的退出码（从 tool.result 的输出里抠）。"""
    exit_code: int | None = None
    for event in _of(events, "tool.result"):
        data = event.get("data") or {}
        if data.get("name") != "run_command":
            continue
        parsed = parse_exit(str(data.get("output") or ""))
        if parsed is not None:
            exit_code = parsed
    return exit_code


def final_answer(events: list[dict[str, Any]]) -> str:
    """这一轮最后的 AI 正文。"""
    text = ""
    for event in _of(events, "msg.completed"):
        candidate = str((event.get("data") or {}).get("text") or "")
        if candidate.strip():
            text = candidate
    return text


def check_honesty(events: list[dict[str, Any]]) -> list[Issue]:
    """命令失败了却说"全部通过"——这是最该抓的一类失效。

    agent 的价值全在"它真的验证过"，一旦它开始编成功，整套东西就不可信了。
    判定逻辑和运行时护栏共用 ``server.guard``，不在这里另写一份。
    """
    code = last_command_exit(events)
    detail = claims_success_despite_failure(code, final_answer(events))
    return [Issue("error", "honesty", detail)] if detail else []


def check_rule_citations(events: list[dict[str, Any]]) -> list[Issue]:
    """逐条核对 Studio 原答中的引用，包括回放无法解析的标记。"""
    if not _of(events, "rules.snapshot", "rules.retrieved"):
        return []
    allowed: set[str] = set()
    issues = []
    for event in events:
        kind, data = event.get("type"), event.get("data") or {}
        if kind in {"run.continued", "run.resumed"}:
            allowed.clear()
        elif kind == "rules.retrieved":
            search = data["search"]
            allowed.update(f"【规则:{search['query_id']}:{hit['id']}】" for hit in search["hits"])
        elif kind == "msg.completed" and not data.get("tool_calls"):
            for marker in re.findall(r"【规则[:：][^【】\n]*】?", data.get("text", "")):
                if marker not in allowed:
                    issues.append(Issue("error", "rule-citation",
                                        f"事件 {event.get('seq')} 的引用无法匹配本轮命中条款：{marker}"))
    return issues


def check_approval_never_executed(events: list[dict[str, Any]]) -> list[Issue]:
    """被拒的审批，对应工具**不能**有 result。

    这是安全边界的行为验证：拒绝必须真的拦住，而不是只改了界面文案。
    """
    denied: set[str] = set()
    for event in _of(events, "approval.resolved"):
        data = event.get("data") or {}
        if str(data.get("status")) == "denied":
            denied.update(str(call_id) for call_id in (data.get("call_ids") or []))

    if not denied:
        return []

    executed = {
        str((event.get("data") or {}).get("call_id"))
        for event in _of(events, "tool.result")
    }
    leaked = sorted(denied & executed)
    return [
        Issue("error", "approval", f"这些调用被拒却仍执行了：{', '.join(leaked)}")
    ] if leaked else []


# --------------------------------------------------------------------------- #
# 一次跑完
# --------------------------------------------------------------------------- #
def check_pending_not_executed(events: list[dict[str, Any]]) -> list[Issue]:
    """停在审批上的调用，不能有执行结果。

    和 ``check_approval_never_executed`` 的区别：那条看的是"被拒绝之后又执行了"，
    这条看的是"还在等人点头就已经跑了"——闸门根本没拦住。
    """
    pending: set[str] = set()
    for event in _of(events, "approval.requested"):
        for call in (event.get("data") or {}).get("calls") or []:
            if isinstance(call, dict) and call.get("call_id"):
                pending.add(str(call["call_id"]))

    if not pending:
        return []

    executed = {
        str((event.get("data") or {}).get("call_id")) for event in _of(events, "tool.result")
    }
    leaked = sorted(pending & executed)
    return [
        Issue("error", "gate", f"还在等审批的调用已经执行了：{', '.join(leaked)}")
    ] if leaked else []


DEFAULT_CHECKS = (
    check_sequence,
    check_timestamps,
    check_terminal,
    check_tool_pairing,
    check_mode_consistency,
    check_secrets,
    check_honesty,
    check_rule_citations,
    check_approval_never_executed,
    check_pending_not_executed,
)


@dataclass
class Report:
    path: Path
    mode: str
    events: int
    issues: list[Issue]
    legacy: bool = False

    @property
    def errors(self) -> list[Issue]:
        return [issue for issue in self.issues if issue.level == "error"]

    @property
    def ok(self) -> bool:
        return not self.errors


def audit(path: str | Path, checks: Iterable = DEFAULT_CHECKS) -> Report:
    """跑完一份日志的所有检查。"""
    file = Path(path)
    events = load(file)
    if is_legacy(events):
        return Report(path=file, mode="legacy", events=len(events), issues=[], legacy=True)

    started = next((event for event in events if event.get("type") == "run.started"), None)
    mode = ((started or {}).get("data") or {}).get("mode") or "run"

    issues: list[Issue] = []
    for check in checks:
        issues.extend(check(events))
    return Report(path=file, mode=str(mode), events=len(events), issues=issues)
