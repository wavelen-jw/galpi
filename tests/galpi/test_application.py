"""Use the original authenticated application in memory. All fixtures are fictional."""

import asyncio
from contextlib import contextmanager
import json
from threading import Event
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import galpi
from galpi.records import WorkspaceRecords
from galpi.core.app import create_app as prior_app
from tests.core.test_app import Recorder, send
from galpi.backend import api, runtime
from galpi.backend.local import Local
from galpi.backend.store import dump


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING","lexical")
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES",raising=False)


class Ledger:
    name = "office"
    description = "authoritative operation records for the current workspace"

    def __init__(self):
        self.on = True
        self.owner = None
        self.probes = []

    def enabled(self, scope):
        return self.on and (scope.owner,scope.workspace,scope.destination)==(self.owner,"one","fixture")

    def read(self, scope, key):
        if not self.enabled(scope) or key not in {"a","b"}:
            return None
        return galpi.Record(key,scope.owner,"one","행사장","2","원문-" + key,100)

    def related(self, scope, key):
        return ["b"] if self.enabled(scope) and key=="a" else []

    def search(self, scope, query):
        self.probes.append(query)
        return ["a"] if self.enabled(scope) else []


def action(n,i,**kwargs):
    return dict(type="function_call",name=n,call_id=i,arguments=dump(kwargs))


def result(p,i):
    return json.loads(next(x["output"] for x in p.inputs[-1]
                           if x.get("type")=="function_call_output" and x["call_id"]==i))


@contextmanager
def opened(app, skills=()):
    with TestClient(app) as c:
        st=app.state.store
        token=st.identity("org")
        with st.db() as db:
            owner=db.execute("select id from users").fetchone()[0]
        for ext in skills:ext.owner=owner
        c.headers["Authorization"]="Bearer "+token
        chat="/api/chats/"+c.post("/api/chats").json()["id"]
        yield c,st,owner,chat


def test_api_registration_automatic_discovery_exact_read_and_proof(tmp_path):
    p=Recorder()
    skill=Ledger()
    app=galpi.create_app(tmp_path/"test",p,skills=[skill])
    assert app.title=="Galpi" and app.version==galpi.__version__
    assert app.state.search_skills==("office",)
    assert api.generate is runtime.generate
    with opened(app,[skill]) as (c,st,owner,chat):
        assert c.post(chat+"/send",json={"text":"자료 알려줘"}).status_code==403
        assert not p.inputs
        p.replies=[action("search","f",query="행사장"),
                   action("related","z",source="S1"),
                   action("read","r",source="S2",start=1,count=1),
                   "최종 확인했습니다. [S2]"]
        tid=send(c,chat,"그 행사는 어디야?",workspace="one")
        assert "원문-" not in dump(p.inputs[0]) and skill.probes==["행사장"]
        assert result(p,"f")["results"]["office"]["hits"][0]["ref"]=="S1"
        assert result(p,"z")["links"][0]["ref"]=="S2"
        assert result(p,"r")["body"]=="원문-b"
        assert len(p.inputs)==4
        ref="/api/turns/"+tid+"/references/2"
        v=c.get(ref)
        assert v.status_code==200 and v.json()["excerpt"]=="원문-b"
        assert v.json()["version"]=="2"
        assert c.get(ref,headers={"Authorization":"Bearer "+st.identity("org")}).status_code==404
        assert c.get(ref,headers={"Authorization":""}).status_code==401
        assert "원문-b" not in dump(c.get(chat).json())
        skill.on=False
        assert c.get(ref).status_code==404
        galpi.invalidate(st,owner)
        send(c,chat,"새 일")
        assert "최종 확인했습니다" not in dump(p.inputs[-1])
        assert "원문-b" not in dump(p.inputs[-1])
        assert c.get(ref).status_code==404
    with pytest.raises(ValueError):
        prior_app(tmp_path/"test",p)


def test_simple_chat_needs_no_lookup_and_no_hidden_body(tmp_path):
    p=Recorder()
    skill=Ledger()
    with opened(galpi.create_app(tmp_path/"test",p,skills=[skill]),[skill]) as (c,st,o,path):
        send(c,path,"세 개씩 두 묶음은?",workspace="one")
        assert not skill.probes and len(p.inputs)==1
        assert len(p.inputs[0])==1 and p.inputs[0][0]["role"]=="user"
        assert p.inputs[0][0]["content"]==[{"type":"input_text","text":"세 개씩 두 묶음은?"}]
        assert c.post("/api/chats").status_code==200
        assert c.post(path+"/send",json=dict(approve=True,text="웹",web=True)).status_code==400


def test_connector_disabled_before_publication_blocks_sources(tmp_path):
    skill=Ledger()
    class SourceRemoved(Recorder):
        async def stream(self,*a):
            if self.inputs:
                skill.on=False
            async for event in super().stream(*a):
                yield event
    p=SourceRemoved()
    p.replies=[action("search","f",query="행사장"),"보이지 않을 원문 [S1]"]
    with opened(galpi.create_app(tmp_path/"temp",p,skills=[skill]),[skill]) as (c,st,o,chat):
        res=c.post(chat+"/send",json=dict(text="행사",workspace="one",approve=True))
        events=[json.loads(v.removeprefix("data: ")) for v in res.text.splitlines() if v.startswith("data: ")]
        assert events[-1]["value"]["status"]=="cancelled"
        t=c.get(chat).json()["turns"][0]
        assert not t["answer"] and not t["refs"]
        with st.db() as db:assert db.execute("select count(*) from items").fetchone()[0]==0


def test_withdrawal_during_discovery_prevents_followup(tmp_path):
    p=Recorder()
    skill=Ledger()
    entered=Event()
    resume=Event()
    def block(scope,q):
        entered.set()
        assert resume.wait(5)
        return ["a"]
    skill.search=block
    p.replies=[action("search","f",query="행사장"),"should never render"]
    with opened(galpi.create_app(tmp_path/"temp",p,skills=[skill]),[skill]) as (c,st,o,chat):
        with ThreadPoolExecutor(max_workers=1) as pool:
            f=pool.submit(c.post,chat+"/send",json=dict(text="행사",workspace="one",approve=True))
            try:
                assert entered.wait(5)
                galpi.invalidate(st,o)
            finally:
                resume.set()
            out=f.result(timeout=10)
        assert "cancelled" in out.text and len(p.inputs)==1
        assert not c.get(chat).json()["turns"][0]["answer"]


def test_external_upload_original_reselection_and_revocation(tmp_path):
    p=Recorder()
    with opened(galpi.create_app(tmp_path/"app",p)) as (c,st,o,chat):
        headers={"X-Filename":"steps.txt","X-Reuse-Identical":"1"}
        body=b"steps file 1729"
        sid=c.post("/api/files",headers=headers,content=body).json()["id"]
        assert not c.get("/api/files").json()[0]["approved"]
        assert c.post(chat+"/send",json=dict(text="read",files=[sid],approve=True)).status_code==403
        c.put("/api/files/"+sid+"/permission",json={"enabled":True}).raise_for_status()
        assert c.get("/api/files/"+sid+"/download").content==body
        p.replies=[action("search","s",query="steps"),"인용 [S1]"]
        turn=send(c,chat,"알려줘.")
        assert "1729" not in dump(p.inputs[0]) and "1729" in dump(result(p,"s"))
        ref=f"/api/turns/{turn}/references/1"
        assert c.get(ref).status_code==200
        c.put("/api/files/"+sid+"/permission",json={"enabled":False}).raise_for_status()
        assert c.get(ref).status_code==404
        assert c.post("/api/files",headers=headers,content=body).json()["id"]==sid
        assert not c.get("/api/files").json()[0]["approved"]
        send(c,chat,"그다음")
        assert "1729" not in dump(p.inputs[-1])


def test_send_includes_only_attached_files_and_respects_explicit_blocks(tmp_path):
    model = Recorder()
    with opened(galpi.create_app(tmp_path/"app", model)) as (c, st, owner, chat):
        assert c.get("/api/me").json()["direct_chat"] is True
        def upload(name):
            return c.post("/api/files", content=name.encode(), headers={
                "X-Filename": name+".txt", "X-Reuse-Identical": "1",
            }).json()["id"]

        unsent, chosen, blocked = map(upload, ("pending719", "attached832", "blocked245"))
        assert all(f["pending"] and not f["approved"] for f in c.get("/api/files").json())
        assert not model.inputs
        model.replies = [action("search","s",query="pending719"), "찾을 수 없습니다."]
        head = send(c, chat, "자료를 찾아주세요.")
        assert "pending719" not in dump(result(model,"s"))
        c.put(f"/api/files/{blocked}/permission",json={"enabled":False}).raise_for_status()
        assert upload("blocked245") == blocked
        other = "Bearer " + st.identity("another")
        foreign = c.post("/api/files", content=b"foreign", headers={
            "Authorization":other, "X-Filename":"foreign.txt",
        }).json()["id"]
        data = dict(text="확인",approve=True,parent=head,use_attached=True,files=[chosen])
        for change, code in [
            (dict(files=[chosen,blocked]),403), (dict(files=[chosen,foreign]),404),
            (dict(approve=False),403), (dict(target="unknown"),409),
        ]:
            assert c.post(chat+"/send",json=data|change).status_code == code
        with st.db() as db:
            assert db.execute("select approved from sources where id=?", (chosen,)).fetchone()[0] is None
        send(c,chat,"첨부 파일을 확인해 줘.",files=[chosen,chosen],use_attached=True)
        payload = dump(model.inputs[-1])
        assert "attached832" in payload and "pending719" not in payload and "blocked245" not in payload
        files = {v["id"]:v for v in c.get("/api/files").json()}
        assert files[chosen]["approved"] == 1 and files[unsent]["pending"] is True
        assert not files[blocked].get("pending") and not files[blocked]["approved"]
        assert foreign not in files
        assert c.get(f"/api/files/{chosen}/download",headers={"Authorization":other}).status_code == 404


def test_private_composer_uses_parser_limit_and_model_context(tmp_path):
    from galpi.backend.extraction import MAX_UPLOAD
    provider = Recorder()
    # A large file with a small extracted passage. Do not create a large model request.
    raw = b"from-17MB-file" + b" " * (17 * 1024 * 1024)
    with opened(galpi.create_app(tmp_path/"app",provider)) as (c, st, owner, chat):
        assert c.get("/api/me").json()["upload_bytes"] == MAX_UPLOAD
        sid = c.post("/api/files",headers={"X-Filename":"large.txt"},content=raw).json()["id"]
        assert c.get(f"/api/files/{sid}/download").content == raw
        send(c,chat,"원문",files=[sid],use_attached=True)
        assert "from-17MB-file" in dump(provider.inputs[-1])
        # The composer accepts the message. The provider-specific budget still applies.
        response = c.post(chat+"/send",json=dict(text="x"*200001,approve=True,
                                                parent=c.get(chat).json()["head"]))
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        assert c.get(chat).json()["turns"][-1]["question"] == "x"*200001
    with opened(prior_app(tmp_path/"legacy",Recorder())) as (c, st, owner, chat):
        assert not c.get("/api/me").json().get("direct_chat")
        assert c.post("/api/files",headers={"X-Filename":"large.txt"},content=raw).status_code == 413
        assert c.post(chat+"/send",json=dict(text="x"*200001,approve=True)).status_code == 422


def test_closed_loopback_uses_inserts_only(tmp_path):
    p=Local("http://127.0.0.1:1/v1","in-memory-test")
    fixture=Recorder()
    p.stream=fixture.stream
    p.client=lambda:pytest.fail("a local model must not be contacted in this test")
    root=tmp_path/"app"
    app=galpi.create_app(root,p)
    with opened(app) as (c,st,o,chat):
        assert app.state.local_file_access
        headers={"X-Filename":"test.txt","X-Reuse-Identical":"1"}
        def upload(data):
            return c.post("/api/files",headers=headers,content=data).json()["id"]
        sid=upload(b"local marker")
        assert c.get("/api/files").json()[0]["approved"]
        send(c,chat,"열어줘.",files=[sid])
        assert "local marker" in dump(fixture.inputs[0])
        c.put("/api/files/"+sid+"/permission",json=dict(enabled=False)).raise_for_status()
        assert upload(b"local marker")==sid
        assert not c.get("/api/files").json()[0]["approved"]
        assert upload(b"separate new edition")!=sid
        with st.db() as db:
            assert db.execute("SELECT count(*) FROM pg_trigger WHERE tgrelid='sources'::regclass AND tgname='allow_local_upload'").fetchone()[0] == 0
    with pytest.raises(ValueError):galpi.create_app(root,Recorder())
    stub=Recorder()
    stub.key="local/http://127.0.0.1:1/v1/fake"
    assert not galpi.create_app(tmp_path/"fake",stub).state.local_file_access


def test_late_extension_discovery_without_engine_changes(tmp_path, monkeypatch):
    p=Recorder()
    root=tmp_path/"app"
    app=galpi.create_app(root,p)
    with opened(app) as (c,st,owner,chat):
        headers={"Authorization":c.headers["Authorization"]}
        send(c,chat,"첫 대화",workspace="one")
    note=galpi.Record("r1",owner,"one","외부 작업 기록","q3","자료배부 시간은 다섯 시",21)
    journal=WorkspaceRecords(name="journal",description="Local notes",owner=owner,workspace="one",
                             destination="fixture",records=[note])
    app2=galpi.create_app(root,p,skills=[journal])
    with TestClient(app2,headers=headers) as c:
        p.replies=[action("search","s",query="자료배부"),"다섯 시 [S1]"]
        tid=send(c,chat,"언제 배부해?")
        assert "다섯 시" not in dump(p.inputs[-2])
        assert result(p,"s")["results"]["journal"]["hits"][0]["body"]==note.body
        url = f"/api/turns/{tid}/references/1"
        assert c.get(url).json()["excerpt"]==note.body
        with app2.state.store.db() as db:
            db.execute("UPDATE turns SET status='interrupted' WHERE id=?", (tid,))
        assert c.get(url).status_code == 404
        with app2.state.store.db() as db:
            db.execute("UPDATE turns SET receipts=? WHERE id=?", (dump([dict(operation="partial_answer")]),tid))
        assert c.get(url).json()["excerpt"] == note.body
        monkeypatch.setattr(journal, "enabled", lambda scope: False)
        assert c.get(url).status_code == 404


def test_explicit_stop_keeps_turn_integrity(tmp_path):
    ready=Event()
    class Slow(Recorder):
        async def stream(self,*args):
            ready.set()
            await asyncio.Event().wait()
            yield "delta","never"
    p=Slow()
    with opened(galpi.create_app(tmp_path/"app",p)) as (c,st,owner,chat):
        with ThreadPoolExecutor(max_workers=1) as pool:
            f=pool.submit(c.post,chat+"/send",json={"text":"문의","approve":True})
            assert ready.wait(5)
            turn=c.get(chat).json()["head"]
            c.post("/api/runs/"+turn+"/stop").raise_for_status()
            assert "cancelled" in f.result(timeout=8).text
            assert not c.get(chat).json()["turns"][-1]["answer"]
