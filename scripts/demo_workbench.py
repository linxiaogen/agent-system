"""Record a local run/team comparison using a scripted model and the real repository tools.

Run from a development checkout with `python -m scripts.demo_workbench`.
"""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

import cli.main as cli
from server.obs import new_run_id


ROOT = Path(__file__).resolve().parents[1]
SOURCE = "server/studio/dispatch.py"
TEST = "tests/test_studio_dispatch.py"
NODE = TEST + "::test_dispatch_from_checkpoint[deny]"
TASK = "用户拒绝派单后，修复 worker 还会启动吗？本次副本里的 game.js 会变吗？先阅读所选文件，分别说明依据。"
SOURCE_CLAIM = "拒绝分支直接结束，修复 worker 不会启动。"
TEST_CLAIM = "拒绝用例断言模型调用为零，副本 game.js 的字节保持原样。"


def file_span(path, first, last):
    lines = (ROOT / path).read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines, 1) if first in line)
    end = next(i for i, line in enumerate(lines[start - 1 :], start) if last in line)
    return {"path": path, "start_line": start, "end_line": end}


def call(name, args):
    return {"id": uuid4().hex, "name": name, "args": args}


def json_reply(**data):
    return AIMessage(json.dumps(data, ensure_ascii=False))


class DispatchDemoModel:
    model_name = "派单审批示例 · 脚本模型"

    def __init__(self):
        self.source = file_span(SOURCE, 'if status == "denied"', 'goto="worker"')
        self.test = file_span(
            TEST,
            "        assert model.calls == 0 and path.read_bytes() == original",
            '"worker.tool.call" not in kinds',
        )

    def bind_tools(self, tools, **kwargs):
        return self

    async def ainvoke(self, messages, **kwargs):
        system = str(messages[0].content)
        human = str(
            next(m.content for m in reversed(messages) if isinstance(m, HumanMessage))
        )
        results = [m for m in messages if isinstance(m, ToolMessage)]
        is_worker = "调研 worker" in system
        if "把任务拆成" in system:
            return json_reply(
                assignments=[
                    {"role": "控制流", "brief": "核对拒绝分支的下一节点"},
                    {"role": "测试覆盖", "brief": "查看参数化测试如何标识拒绝场景"},
                ]
            )
        if "你是 supervisor" in system:
            if "第2轮" not in human:
                return json_reply(
                    verdict="revise",
                    feedback="已找到 deny 参数，还需要核对副本字节未变的断言。",
                    assignments=[
                        {"role": "测试覆盖", "brief": "补读拒绝分支的字节断言"}
                    ],
                )
            findings = [
                line.removeprefix("结论：")
                for line in human.splitlines()
                if line.startswith(("结论：" + SOURCE_CLAIM, "结论：" + TEST_CLAIM))
            ]
            return json_reply(
                verdict="accept",
                feedback="控制流和字节断言均有对应原文。",
                summary="\n".join(findings),
            )

        if human.startswith("请实际运行"):
            execution = next((m for m in results if m.name == "run_test"), None)
            if not execution:
                return AIMessage("", tool_calls=[call("run_test", {"node_id": NODE})])
            status = (execution.artifact or {}).get("evidence", {}).get("status")
            labels = {
                "passed": "通过",
                "failed": "失败",
                "skipped": "跳过",
                "not_collected": "未收集到",
                "error": "执行错误",
            }
            return AIMessage(
                f"拒绝用例本次实测结果为「{labels.get(status, '缺少执行记录')}」。【用例:{NODE}】"
            )

        if not results:
            spans = [self.source, self.test]
            if is_worker:
                if human.startswith("查看参数化"):
                    spans = [
                        file_span(
                            TEST,
                            '@pytest.mark.parametrize("approve"',
                            "async def test_dispatch_from_checkpoint",
                        )
                    ]
                else:
                    spans = [self.test if human.startswith("补读") else self.source]
            return AIMessage("", tool_calls=[call("read_file", args) for args in spans])
        conclusions = []
        for result in results:
            proof = (result.artifact or {}).get("evidence")
            if not proof:
                raise ValueError("示例依赖本次 read_file 返回的源码凭据")
            claim = SOURCE_CLAIM if proof["path"] == SOURCE else TEST_CLAIM
            if "pytest.mark.parametrize" in proof["excerpt"]:
                claim = "该测试分别收集 approve 和 deny 两个参数用例。"
            conclusions.append(
                f"{claim}【读取:{proof['id']}:{proof['start']}-{proof['end']}】【用例:{NODE}】"
            )
        return AIMessage("\n".join(conclusions))


async def main():
    files = [SOURCE, TEST]
    single, team = new_run_id(), new_run_id()
    model = DispatchDemoModel()
    await cli._run(
        TASK, ROOT, 10, model, run_id=single, selected_files=files, stream=False
    )
    await cli._chat(single, "请实际运行 " + NODE, model, stream=False)
    await cli._team(TASK, ROOT, 2, model, run_id=team, selected_files=files)
    print(f"工作台示例已录制。单 Agent {single}，Team {team}。")


if __name__ == "__main__":
    asyncio.run(main())
