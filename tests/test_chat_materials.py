import base64
from io import BytesIO
import json
from types import SimpleNamespace
from zipfile import ZipFile

from fastapi.testclient import TestClient
import httpx
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from cli import main
from server import chat_materials as materials
from server.events import EventBus, MemorySink
from server.graph.build import build_agent
from server.graph.state import initial_state
from server.studio import memory
from server.web.app import app
from server.web import runner
from tests.test_graph import ScriptedModel


def png():
    output = BytesIO()
    Image.new("RGB", (8, 5), "navy").save(output, format="PNG")
    return output.getvalue()


@pytest.mark.parametrize(("tool_chars", "compress"), [(215_000, False), (2_000_000, True)])
async def test_default_input_boundary(tmp_path, monkeypatch, tool_chars, compress):
    monkeypatch.delenv("AGENT_CONTEXT_WINDOW", raising=False)
    monkeypatch.delenv("AGENT_OUTPUT_RESERVE", raising=False)
    model = ScriptedModel([AIMessage(content="完成")])
    sink = MemorySink()
    graph = build_agent(model=model,tools=[],logger=EventBus("context",[sink]))
    state = initial_state(workspace=str(tmp_path),max_steps=4)
    state["messages"] = [HumanMessage("看输出"), AIMessage(content="",tool_calls=[{"id":"ls","name":"list_files","args":{}}]),
                         ToolMessage(content="a"*tool_chars,tool_call_id="ls",name="list_files"),
                         AIMessage("已读"),HumanMessage("下一步")]
    await graph.ainvoke(state)
    report = sink.of_type("context.selected")[0].data
    assert model.calls == 1 and report["estimate_before"] > 61440
    assert report["estimate_after"] <= report["limit"] == 520192
    assert bool(report["changes"]) is compress


def test_document_formats_and_lines(tmp_path):
    text = "每局规则\n重复击中同一砖块只记一次。"
    raw = BytesIO()
    with ZipFile(raw, "w") as doc:
        doc.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                     + "".join(f"<w:p><w:r><w:t>{s}</w:t></w:r></w:p>" for s in text.splitlines()) + "</w:document>")
    assert materials.extract_text("说明.docx", raw.getvalue()) == text
    writer = PdfWriter()
    page = writer.add_blank_page(width=100, height=100)
    font = DictionaryObject({NameObject("/Type"):NameObject("/Font"), NameObject("/Subtype"):NameObject("/Type1"),
                             NameObject("/BaseFont"):NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 40 Td (Brick scoring) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    pdf = BytesIO()
    writer.write(pdf)
    assert materials.extract_text("规则.pdf", pdf.getvalue()).strip() == "Brick scoring"
    path = tmp_path / "data.db"
    source = "X"*1000 + "\n\t击中砖块得 10 分。\n保留缩进。"
    doc = materials.upload(path, tmp_path, "规则.md", source.encode(), True)
    hits = materials.turn(path, tmp_path, "击中砖块", [])[2]["sources"]
    assert [(s["start"],s["end"],s["excerpt"]) for s in hits] == [(2,3,source.split("\n",1)[1])]
    assert materials.remove_document(path, tmp_path, doc["id"])
    assert not materials.turn(path, tmp_path, "击中砖块", [])[2]["sources"]


def completion(body, text):
    result = {"id":"fixture-reply","model":body["model"],"created":1}
    answer = {"role":"assistant","content":text}
    if body.get("stream"):
        chunk = dict(result, object="chat.completion.chunk", choices=[{"index":0,"delta":answer,"finish_reason":"stop"}])
        return httpx.Response(200,headers={"content-type":"text/event-stream"},
                              text="data: "+json.dumps(chunk)+"\n\ndata: [DONE]\n\n")
    return httpx.Response(200,json=dict(result,object="chat.completion",
                          choices=[{"index":0,"message":answer,"finish_reason":"stop"}]))


async def test_normal_chat_provider_payload_and_followups(tmp_path, monkeypatch):
    db = tmp_path / "state.db"
    workspace = tmp_path / "game"
    workspace.mkdir()
    logdir = tmp_path / "logs"
    monkeypatch.setattr(main, "LOG_DIR", logdir)
    monkeypatch.setenv("LLM_VISION_MODEL","fixture-vision")
    monkeypatch.delenv("AGENT_CONTEXT_WINDOW", raising=False)
    monkeypatch.delenv("AGENT_OUTPUT_RESERVE", raising=False)
    note = memory.save(db, materials.scope_key(workspace), "答复使用人民币。", None)
    doc = materials.upload(db, workspace, "手册.md", "重复得分最多一次。".encode(), True)
    image_bytes = png()
    files = [materials.upload(db, workspace, "分数.csv", b"score,count\n90,2"),
             materials.upload(db, workspace, "球场.png", image_bytes)]
    requests = []

    def provider(req):
        body = json.loads(req.content)
        requests.append(body)
        # LangGraph can select streaming automatically. Exercise the SDK's real wire format.
        return completion(body, "已核对。")

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        model = ChatOpenAI(model="fixture-text",api_key="fixture",base_url="http://fixture.invalid/v1",
                           http_async_client=client,max_retries=0)
        opts = dict(stream=False, db_path=db)
        first = await main._run("重复得分规则是什么？",workspace,8,model,attachment_ids=[f["id"] for f in files],**opts)
        await main._chat(first["run_id"],"继续检查重复得分。",model,**opts)
        fresh = await main._run("重复得分",workspace,8,model,**opts)
        assert memory.change(db,materials.scope_key(workspace),note,1,enabled=False)
        assert materials.remove_document(db,workspace,doc["id"])
        await main._chat(fresh["run_id"],"再看一次",model,**opts)
    assert len(requests) == 4
    for call in requests[:2]:
        assert call["model"] == "fixture-vision" and call["tools"]
        context = [m for m in call["messages"] if m.get("name") == "workspace_context"]
        assert len(context) == 1 and "人民币" in context[0]["content"] and "重复得分最多一次。" in context[0]["content"]
        attachment = next(m for m in call["messages"] if isinstance(m["content"], list))
        assert any("90,2" in b.get("text","") for b in attachment["content"])
        urls = [b["image_url"]["url"] for b in attachment["content"] if b["type"] == "image_url"]
        assert urls == ["data:image/png;base64," + base64.b64encode(image_bytes).decode()]
    assert requests[2]["model"] == "fixture-text"
    assert any("人民币" in str(m["content"]) for m in requests[2]["messages"])
    assert all(isinstance(m["content"],str) for m in requests[2]["messages"])
    assert not any(m.get("name") == "workspace_context" for m in requests[3]["messages"])
    for log in logdir.glob("*.jsonl"):
        raw = log.read_text(encoding="utf-8")
        assert "data:image/" not in raw and log.with_suffix(".private").exists()
        rows = list(map(json.loads, raw.splitlines()))
        assert all(row["data"]["limit"] == 520192 for row in rows if row["type"] == "context.selected")
        assert next(row for row in rows if row["type"] == "chat.materials")["data"]["sources"][0]["path"] == "手册.md"


@pytest.mark.parametrize("mode", ["team", "fanout"])
@pytest.mark.parametrize("with_image", [True, False])
async def test_parallel_uploads_at_each_provider_call(tmp_path, monkeypatch, mode, with_image):
    db = tmp_path/"state.db"
    logdir = tmp_path/"logs"
    monkeypatch.setattr(main, "LOG_DIR", logdir)
    monkeypatch.setenv("LLM_VISION_MODEL", "fixture-vision")
    doc = materials.upload(db, tmp_path, "记录.csv", b"score,count\n90,2")
    ids = [doc["id"]]
    if with_image:
        ids.append(materials.upload(db, tmp_path, "球场.png", png())["id"])
    stages = []
    assignments = [{"role":"计分","brief":"阅读 CSV"},{"role":"画面","brief":"检查内容"}]
    def provider(req):
        body = json.loads(req.content)
        assert body["model"] == ("fixture-vision" if with_image else "fixture-text")
        blocks = body["messages"][-1]["content"]
        assert any("90,2" in b.get("text","") for b in blocks)
        urls = [b["image_url"]["url"] for b in blocks if b["type"] == "image_url"]
        assert urls == (["data:image/png;base64,"+base64.b64encode(png()).decode()] if with_image else [])
        system = body["messages"][0]["content"]
        if "任务拆分器" in system or "supervisor，手下" in system:
            stage, answer = "plan", json.dumps({"subtasks":["核对计分","核对画面"], "assignments":assignments})
        elif "下面是 worker 的调研结果" in system:
            if "review" in stages:
                stage, answer = "review", '{"verdict":"accept","summary":"核对完毕"}'
            else:
                stage, answer = "review", json.dumps({"verdict":"revise","feedback":"复核", "assignments":assignments})
        elif "负责汇总" in system:
            stage, answer = "summary", "核对完毕"
        else:
            stage, answer = "worker", "已阅读附件"
            assert bool(body.get("tools")) == (mode == "team")
        stages.append(stage)
        return completion(body, answer)

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
        model = ChatOpenAI(model="fixture-text",api_key="fixture",base_url="http://fixture.invalid/v1",
                           http_async_client=client,max_retries=0)
        execute = main._team if mode == "team" else main._fanout
        report = await execute("检查附件",tmp_path,2,model,db_path=db,attachment_ids=ids)
    assert report["final"] == "核对完毕"
    assert stages == (["plan","worker","worker","review","worker","worker","review"] if mode == "team"
                      else ["plan","worker","worker","summary"])
    path = logdir/(report["run_id"]+".jsonl")
    assert path.with_suffix(".private").exists()
    raw = path.read_text(encoding="utf-8")
    assert "data:image/" not in raw
    rows = [json.loads(line) for line in raw.splitlines()]
    receipt = next(r for r in rows if r["type"] == "chat.materials")
    assert [f["id"] for f in receipt["data"]["files"]] == ids
    assert len([r for r in rows if r["type"] == "llm.request"]) == len(stages)


def test_workspace_api_access_and_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_DB_PATH", str(tmp_path/"state.db"))
    monkeypatch.setenv("AGENT_LOG_DIR",str(tmp_path))
    monkeypatch.setenv("AGENT_WORKSPACE_ROOT",str(tmp_path))
    monkeypatch.setenv("AGENT_WEB_PASSWORD","fixture")
    (tmp_path/"other").mkdir()
    client = TestClient(app)
    guest = TestClient(app)
    base = "/api/chat-materials"
    url = base+"/upload"
    assert guest.get(base).status_code == guest.post(url,params={"name":"note.txt"},content=b"x").status_code == 401
    assert client.post("/api/auth/login",json={"password":"fixture"}).status_code == 200
    def send(name, raw, library=False):
        return client.post(url,params={"name":name,"library":library},content=raw)
    f = send("notes.txt",b"private file").json()
    assert client.get(base).json()["documents"] == []
    assert send("image.png",b"invalid").status_code == send("image.png",png(),True).status_code == 422
    assert send("big.txt",b"x"*(materials.MAX_BYTES+1)).status_code == 413
    assert client.post("/api/runs",json={"task":"t","workspace":"other","attachment_ids":[f["id"]]}).status_code == 400
    calls = []
    def capture(**args):
        calls.append(args)
        return SimpleNamespace(pid=1)
    monkeypatch.setattr(runner, "start_run", capture)
    for mode in ("fanout", "team"):
        assert client.post("/api/runs", json={"task":"t","mode":mode,"attachment_ids":[f["id"]]}).is_success
        assert calls[-1]["mode"] == mode and calls[-1]["attachment_ids"] == [f["id"]]
        assert client.post("/api/runs", json={"task":"t","mode":mode,"workspace":"other",
                                             "attachment_ids":[f["id"]]}).status_code == 400
    doc = send("manual.md",b"scoring",True).json()
    assert client.get(base,params={"workspace":"other"}).json() == {"documents":[],"notes":[]}
    assert client.delete(base+"/documents/"+doc["id"],params={"workspace":"other"}).status_code == 404
    assert client.post(base+"/notes",json={"text":"保留满分规则","source_run":"missing"}).status_code == 409
    origin = tmp_path/"ordinary.jsonl"
    origin.write_text(json.dumps({"run_id":"ordinary","type":"run.started","seq":1,
                                "data":{"workspace":str(tmp_path),"task":"private title"}})+"\n",encoding="utf-8")
    origin.with_suffix(".private").touch()
    note = client.post(base+"/notes",json={"text":"保留满分规则","source_run":"ordinary"}).json()["id"]
    assert client.get(base,params={"workspace":"other"}).json()["notes"] == []
    assert client.patch(base+"/notes/"+note,json={"enabled":False,"revision":1}).is_success
    assert client.delete(base+"/notes/"+note,params={"revision":1}).status_code == 409
    assert client.delete(base+"/notes/"+note,params={"revision":2}).is_success
    assert client.get("/api/runs/ordinary").json()["task"] == "private title"
    assert guest.get("/api/runs").json()["runs"][0]["task"] is None
    assert guest.get("/api/runs/ordinary/events").status_code == guest.get("/api/runs/ordinary/history").status_code == 401
