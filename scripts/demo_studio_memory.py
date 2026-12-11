"""Record the inputs of two fresh Studio sessions using an offline model."""
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from langchain_core.messages import AIMessage

from cli import main as cli
from server.studio import case, memory


class InputRecorder:
    def __init__(self):
        self.notes = []

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        for msg in messages:
            if msg.name == "project_memory":
                self.notes = json.loads(msg.content.split("\n", 1)[1])
        return AIMessage(content="脚本模型已收到本次输入。")


async def record(directory: Path):
    db = directory / "state.db"
    result = []
    with patch.dict(os.environ, AGENT_WORKSPACE_ROOT=str(directory)), patch.object(cli, "LOG_DIR", directory):
        for n, project in enumerate(["打砖块", "打砖块", "独立试玩"], start=1):
            run = f"memory-demo-{n}"
            model = InputRecorder()
            await cli._run(case.TASK, case.prepare(run), 2, model, db_path=db, run_id=run, project=project, stream=False)
            if n == 1:
                memory.save(db, project, "新玩法要支持触屏", run)
            else:
                result.append({"run": run, "project": project,
                               "received": [{"text": r["约定"], "source_run": r["记忆来源"].get("会话编号")}
                                            for r in model.notes]})
    return result


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        data = asyncio.run(record(Path(tmp)))
    path = Path(__file__).resolve().parents[1] / "web/src/studio/memory-demo.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
