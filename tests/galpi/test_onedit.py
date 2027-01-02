"""Host policy tests with the existing chat auth, in-memory credentials and a temporary store.

Only the static kit is stubbed. Browser tests separately exercise the pinned SDK and WASM.
"""
from io import BytesIO
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from tests.core.test_app import Recorder, send
from galpi.backend.store import digest
from galpi import create_app
from galpi.onedit.assets import Config
from galpi.onedit.transient import load
from galpi.onedit.policy import SCOPES, WIRE, fingerprint, ms


HOST = "https://chat.test"
FRAME = "https://editor.chat.test"
RELEASE = "b"*64
LOCAL = dict(documentId="local1", documentInstanceId="local1", workingCopyId="local1",
             mutationRevision=0, hostVersion="local")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    for key in ("CHATNEXT_PREVIEW_EXAMPLES","GALPI_ONEDIT_HOST_ORIGIN","GALPI_ONEDIT_EDITOR_ORIGIN"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("GALPI_ONEDIT_HOST_ORIGIN", HOST)
    monkeypatch.setenv("GALPI_ONEDIT_EDITOR_ORIGIN", FRAME)
    monkeypatch.setattr(Config,"assets",lambda self:(RELEASE,{"/ai/editor/": b"<html></html>"}))
    m=Recorder()
    app=create_app(tmp_path/"work",m)
    with TestClient(app, base_url=HOST,headers={"Origin":HOST}) as c:
        c.headers["Authorization"]="Bearer "+app.state.store.identity("one")
        c.other="Bearer "+app.state.store.identity("two")
        c.cid=c.post("/api/chats").json()["id"]
        c.chat="/api/chats/"+c.cid
        c.model=m
        yield c


def post(c,action,**data):
    return c.post("/api/onedit/"+action,json=data)


def session(c, *, forms=False, warm=False):
    if forms:
        # A form scan must stay local to the single process handling it.
        c.app.state.onedit.distributed=False
    res=post(c,"session",chat="" if warm else c.cid,preload=warm,release=RELEASE,**({"forms":True} if forms else {}))
    assert res.status_code==200 and res.headers['cache-control']=='no-store'
    grant=res.json()
    assert grant['release']==RELEASE
    bootstrap=c.post(FRAME+"/galpi-connect",headers={"Origin":FRAME},json={"ticket":grant['ticket']})
    assert bootstrap.status_code==204
    header=bootstrap.headers["set-cookie"]
    assert all(word in header for word in ("Secure","HttpOnly","Partitioned","SameSite=None"))
    cookie=header.partition(";")[0]
    def gate(method,**fields):
        obj={**WIRE,"origin":HOST,"sessionId":grant["sessionId"],
             "sessionProof":grant["sessionProof"],"method":method,**fields}
        return c.post(FRAME+"/api/onedit-ai/authorize",headers={"Origin":FRAME,"Cookie":cookie},
                      json=obj).json()["allowed"]
    return grant,cookie,gate


def start(c, *, forms=False):
    grant,cookie,gate=session(c,forms=forms)
    assert gate("connect",permissions=list(SCOPES)+(["form-fill-v1"] if forms else []))
    assert gate("getState",binding=LOCAL)
    return grant["sessionId"],gate


def create(c, *, forms=False):
    """Drive the same server-side lifecycle as a new signed editor connection."""
    question="책방 안내를 한글 문서로 써 줘."
    turn=send(c,c.chat,question,onedit={"mode":"compose"})
    reply=c.get(c.chat).json()["turns"][-1]["answer"]
    sid,check=start(c,forms=forms)
    d=post(c,"plan",kind="create",binding=LOCAL,sessionId=sid,turn=turn,hash=digest(reply.encode())).json()
    assert check("prepareDocument",binding=LOCAL)
    expires=ms()+55000
    candidate="prepared1"
    preview=dict(bytesHash=digest(b"test"),candidateId=candidate,expiresAt=expires,
                 replaceDirty=False,destination=d["destination"],layout={"pageCount":1},warnings=[])
    h=fingerprint([candidate,LOCAL,preview["bytesHash"],d["destination"],False,expires,preview["layout"],[]])
    req=dict(kind="create",binding=LOCAL,sessionId=sid,operationId=d["operationId"])
    assert post(c,"review",**req,preview=dict(preview,previewDigest="a"*64)).status_code==409
    r=post(c,"review",**req,preview=dict(preview,previewDigest=h)).json()
    args=dict(r,binding=LOCAL,sessionId=sid,confirmed=True)
    for bad in ({"confirmed":False},{"operationId":"other"},{"digest":"a"*64}):
        assert post(c,"approve",**(args|bad)).status_code==403
    assert post(c,"approve",**(args|{"binding":dict(LOCAL,mutationRevision=1)})).status_code==409
    a=post(c,"approve",**args).json()
    assert post(c,"approve",**args).status_code==403
    op=dict(id=d["operationId"],kind="commitPreparedDocument",phase="authorize-write")
    auth=dict(operation=op,binding=LOCAL,approval=a,destination=d["destination"])
    assert not check(op["kind"],**(auth|{"approval":dict(a,proof="forged")}))
    assert not check(op["kind"],**(auth|{"destination":dict(d["destination"],documentId="other")}))
    assert check(op["kind"],**auth) and not check(op["kind"],**auth)
    b=dict(d["destination"],documentInstanceId="current",mutationRevision=1)
    assert check("getState",binding=b)
    return sid,check,b


def fake_export(c,sid,b,ident="export1", *, padding=0):
    f=BytesIO()
    with ZipFile(f,"w") as z:
        z.writestr("Contents/section0.xml","<section><p><run><t>가상 자료</t></run></p></section>")
        if padding:
            z.writestr("BinData/asset.bin", b"x"*padding)
    body=f.getvalue()
    meta=dict(sessionId=sid,binding=b,sha256=digest(body),byteLength=len(body),
              exportId=ident,exportRevision=b["mutationRevision"])
    def save(**changes):
        return c.post("/api/onedit/save",content=body,headers={
            "content-type":"application/octet-stream","x-onedit-export":json.dumps(meta|changes)})
    return meta,body,save


def test_absent_in_normal_installation(tmp_path):
    app=create_app(tmp_path/"default",Recorder())
    assert not hasattr(app.state,"onedit")
    with TestClient(app,base_url=HOST) as c:
        c.headers["authorization"]="Bearer "+app.state.store.identity("local")
        assert "onedit" not in c.get("/api/me").json()
        chat=c.post("/api/chats").json()['id']
        r=c.post(f"/api/chats/{chat}/send",json=dict(approve=True,text="요약",onedit={"mode":"compose"}))
        assert r.status_code==403
    with app.state.store.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_file_links").fetchone()


def test_old_chat_build_cannot_start_editor(api):
    for client in ({},{"release":"c"*64}):
        r=post(api,"session",chat=api.cid,**client)
        assert r.status_code==409 and r.json()["detail"]=="editor_release_changed"
    editor=api.app.state.onedit
    assert editor.distributed and not editor.sessions
    with editor.store.db() as db:
        assert not db.execute("SELECT 1 FROM editor_transient").fetchone()
    session(api)


def test_exact_frame_trust(tmp_path,api):
    c=api
    for value in ("http://other.test",HOST,HOST+":444",FRAME+"/","https://*.chat.test"):
        with pytest.raises(ValueError):
            Config(HOST,value)
    assert c.get("https://unlisted.test/").status_code==403
    assert c.get(FRAME+"/api/me").status_code==404
    assert c.get(FRAME+"/ai/editor/").status_code==403
    assert c.get(FRAME+"/ai/editor/?file=abc").status_code==404
    assert c.post("/api/onedit/session",json={"chat":c.cid},headers={"Origin":FRAME}).status_code==403
    assert c.post("/api/onedit/session",json={"chat":c.cid},headers={"Authorization":""}).status_code==401
    assert c.post("/api/onedit/session",json={"chat":c.cid},headers={"Authorization":c.other}).status_code==403
    g,cookie,gate=session(c)
    assert c.post(FRAME+"/galpi-connect",headers={"Origin":FRAME},json={"ticket":g['ticket']}).status_code==403
    asset=c.get(FRAME+"/ai/editor/",headers={"Cookie":cookie})
    assert asset.status_code==200 and "frame-ancestors "+HOST in asset.headers["content-security-policy"]
    assert g['sessionProof'] not in asset.text
    for fail in (dict(origin=FRAME),dict(transportVersion=1),dict(sessionProof="other"),dict(permissions=["read"])):
        assert not gate("connect",**({"permissions":list(SCOPES)}|fail))
    assert gate("connect",permissions=list(SCOPES)) and not gate("connect",permissions=list(SCOPES))
    assert c.post("/api/onedit/close",json={"sessionId":g['sessionId']},headers={"Authorization":c.other}).status_code==403
    assert post(c,"close",sessionId=g['sessionId']).status_code==200
    assert not gate("getState",binding=LOCAL)
    assert c.get(FRAME+"/ai/editor/",headers={"Cookie":cookie}).status_code==403


def test_review_binding_scoped_replay_and_stale(api):
    c=api
    sid,gate,b=create(c)
    assert not gate("applyProposal",binding=b,operation={},approval={})
    assert not gate("getState",binding=dict(b,workingCopyId="foreign"))
    assert not gate("getState",binding=dict(b,documentId="foreign"))
    assert not gate("getState",binding=dict(b,mutationRevision=0))
    assert not gate("getState",binding=dict(b,mutationRevision=True))
    assert not gate("getOperation",binding=b,operation=dict(id="fake",kind="applyProposal",phase="read-receipt"))
    query=dict(kind="body",start=2,count=3)
    args=dict(binding=b,sessionId=sid,method="listTargets")
    assert post(c,"targets",**args,query=dict(query,count=9)).status_code==403
    cells=dict(query,kind="cell",includeCellInfo=True)
    assert post(c,"targets",**args,query=dict(query,includeCellInfo=True)).status_code==403
    assert post(c,"targets",**args,query=dict(cells,includeCellInfo="true")).status_code==403
    assert post(c,"targets",**args,query=cells).is_success
    assert not gate("listTargets",binding=b,targetRequest=dict(cells,includeCellInfo=False))
    assert gate("listTargets",binding=b,targetRequest=cells)
    assert post(c,"targets",**args,query=query).is_success
    assert not gate("listTargets",binding=b,targetRequest=dict(query,start=3))
    assert gate("listTargets",binding=b,targetRequest=query)
    assert not gate("listTargets",binding=b,targetRequest=query)
    assert gate("getState",binding=dict(b,mutationRevision=2))
    assert not gate("readSelection",binding=b)
    assert not gate("releaseExport",binding=b,exportId="old")
    assert not gate("unknown",binding=b)


def test_readonly_open_pins_scope_and_edition_without_a_version_base(api):
    sid,gate=start(api)
    _,raw,_=fake_export(api,sid,LOCAL)
    source=api.post("/api/files",headers={"x-filename":"form.hwpx"},content=raw).json()["id"]
    other=api.post("/api/files",headers={"x-filename":"form.hwpx","Authorization":api.other},content=raw).json()["id"]
    args=dict(kind="open",binding=LOCAL,sessionId=sid)
    assert post(api,"plan",**args,source=other,readonly=True).status_code==404
    editable=post(api,"plan",**args,source=source).json()
    editor=api.app.state.onedit
    with editor.store.db() as db:
        assert editable["file"]["scope"]=="edit" and load(editor,db,sid).draft["base"]==source
    plan=post(api,"plan",**args,source=source,readonly=True).json()
    with editor.store.db() as db:
        assert load(editor,db,sid).draft["base"] is None and plan["destination"]["hostVersion"]==source
    file=plan["file"]
    assert file["scope"]=="readonly" and file["sha256"]==digest(raw)
    op=plan["operationId"]
    expiry=plan["expiresAt"]
    preview=fingerprint(["onedit-host",2,"1.0","checked-open-v1",sid,op,LOCAL,file,expiry])
    review=post(api,"review",**args,operationId=op,preview=dict(previewDigest=preview,expiresAt=expiry)).json()
    approval=post(api,"approve",**review,binding=LOCAL,sessionId=sid,confirmed=True).json()
    auth=dict(binding=LOCAL,destination=plan["destination"],operation=dict(id=op,kind="openDocument",phase="authorize-write"))
    assert not gate("openDocument",**auth,open=dict(file=dict(file,scope="edit"),approval=approval))
    assert gate("openDocument",**auth,open=dict(file=file,approval=approval))


def test_save_requires_verified_bytes_and_one_receipt(api):
    c=api
    sid,gate,b=create(c)
    data,raw,save=fake_export(c,sid,b)
    assert save().status_code==403
    assert gate("exportDocument",binding=b)
    for bad in [dict(sha256='f'*64),dict(byteLength=1),dict(exportRevision=0)]:
        assert save(**bad).status_code==422
    r=save().json()
    retry=save()
    assert retry.status_code==409 and retry.json()["detail"]=="editor_save_pending"
    ref={k:data[k] for k in ('sessionId','binding','exportId','sha256')}
    assert post(c,"save-state",**(ref|dict(exportId="other"))).status_code==409
    restored=post(c,"save-state",**ref).json()
    assert restored["proof"]!=r["proof"] and restored["hostVersion"]==r["hostVersion"]
    receipt=dict(exportId=data["exportId"],binding=b,sha256=data['sha256'],
                 newVersion=r["hostVersion"],proof=restored['proof'])
    assert not gate("releaseExport",binding=b,exportId=data["exportId"])
    assert not gate("acknowledgeSaved",binding=b,receipt=dict(receipt,proof=r['proof']))
    assert not gate("acknowledgeSaved",binding=b,receipt=dict(receipt,sha256='a'*64))
    live=dict(b,mutationRevision=2)
    assert gate("getState",binding=live)
    assert gate("acknowledgeSaved",binding=live,receipt=receipt)
    assert not gate("acknowledgeSaved",binding=live,receipt=receipt)
    url="/api/files/"+r["hostVersion"]+"/download"
    assert c.get(url).content==raw and c.get(url,headers={"Authorization":c.other}).status_code==404
    assert post(c,"list",chat=c.cid).json()[0]["id"]==r["hostVersion"]
    assert c.get('/api/files').json()[0]['approved']==0
    assert c.delete('/api/files/'+r['hostVersion']).is_success
    assert not post(c,'list',chat=c.cid).json()
    assert not gate("getState",binding=dict(live,hostVersion=r["hostVersion"]))


@pytest.mark.parametrize("answer,topic,presented,expected",[
    ("| 구분 | 일정 |\n|---|---|\n| 제출 | 금요일 |","문서 검토",None,"문서 검토"),
    ("- 청소\n- 정비","청사 점검",None,"청사 점검"),
    ("확인했습니다.","010-1111-2222",None,"새 문서"),
    ("# 자료 검토\n\n내용","청사 점검",None,"자료 검토"),
    ("안내","안전관리","자료: 안내/검토?","자료 안내 검토"),
    ("안내","안전관리","홍길동 user@example.org","안전관리"),
    ("안내","안전관리","LPT1","안전관리"),
    ("안내","안전관리","가"*80,"가"*55),
])
def test_new_document_filename_is_separate_from_original_response(api,answer,topic,presented,expected):
    api.model.replies=[answer]
    turn=send(api,api.chat,topic)
    sid,_=start(api)
    data=dict(kind="create",binding=LOCAL,sessionId=sid,turn=turn,hash=digest(answer.encode()))
    if presented:
        data["presentation"]=dict(style="document-v1",title=presented)
    result=post(api,"plan",**data).json()
    assert result["name"]==expected+".hwpx"
    assert api.get(api.chat).json()["turns"][0]["answer"]==answer and len(api.model.inputs)==1


def test_named_create_preview_binds_suggested_file_name(api):
    sid,gate=start(api)
    plan=post(api,"plan",kind="create",blank=True,binding=LOCAL,sessionId=sid).json()
    assert gate("prepareDocument",binding=LOCAL)
    preview=dict(bytesHash=digest(b"test"),candidateId="prepared1",expiresAt=ms()+55000,
                 replaceDirty=False,destination=plan["destination"],layout={"pageCount":1},
                 warnings=[],fileName=plan["name"])
    parts=["prepared1",LOCAL,preview["bytesHash"],plan["destination"],False,preview["expiresAt"]]
    req=dict(kind="create",binding=LOCAL,sessionId=sid,operationId=plan["operationId"])
    def submit(name):
        signed=fingerprint(parts+[dict(fileName=name),preview["layout"],[]])
        return post(api,"review",**req,preview=dict(preview,previewDigest=signed,fileName=name))
    assert submit("다른 문서.hwpx").status_code==409
    assert submit(plan["name"]).is_success


def test_named_receipt_cannot_be_replayed_with_a_different_name(api):
    sid,gate,b=create(api)
    data,_,save=fake_export(api,sid,b)
    assert gate("exportDocument",binding=b)
    first=save(fileName="가상 점검결과 최종",namedReceipt=True).json()
    ref={k:data[k] for k in ('sessionId','binding','exportId','sha256')}
    restored=post(api,"save-state",**ref).json()
    assert restored["name"]==first["name"]=="가상 점검결과 최종.hwpx"
    receipt=dict(exportId=data['exportId'],binding=b,sha256=data['sha256'],
                 newVersion=first['hostVersion'],proof=restored['proof'])
    assert not gate("acknowledgeSaved",binding=b,receipt=receipt)
    assert not gate("acknowledgeSaved",binding=b,receipt=dict(receipt,fileName="다른 문서.hwpx"))
    assert gate("acknowledgeSaved",binding=b,receipt=dict(receipt,fileName=first["name"]))


def test_newer_edit_preserves_the_saved_revision_without_replaying_its_title(api):
    sid,gate,b=create(api)
    data,_,save=fake_export(api,sid,b)
    assert gate("exportDocument",binding=b)
    saved=save(fileName="원래 이름",namedReceipt=True).json()
    ref={k:data[k] for k in ('sessionId','binding','exportId','sha256')}
    assert post(api,"save-state",**ref,advanced=True).status_code==409
    moved=dict(b,mutationRevision=b['mutationRevision']+1)
    assert gate("getState",binding=moved)
    receipt=dict(exportId=data['exportId'],binding=b,sha256=data['sha256'],
                 newVersion=saved['hostVersion'],proof=saved['proof'])
    assert not gate("acknowledgeSaved",binding=moved,receipt=dict(receipt,fileName=saved["name"]))
    verified=post(api,"save-state",**ref,advanced=True).json()
    assert verified['proof']!=saved['proof']
    assert verified['hostVersion']==saved['hostVersion']
    assert not gate("acknowledgeSaved",binding=moved,receipt=receipt)
    assert gate("acknowledgeSaved",binding=moved,receipt=dict(receipt,proof=verified["proof"]))


def test_named_save_preserves_existing_versions_and_rejects_collisions(api):
    c=api
    sid,gate,b=create(c)
    data,raw,save=fake_export(c,sid,b)
    assert gate("exportDocument",binding=b)
    for name in (None, "", "../other", ".hwpx", "bad\nname", ".hwpx.hwpx", "보고.HWPX.hwpx", "보고.hwp .hwpx"):
        response=save(fileName=name)
        assert response.status_code==422
        assert response.json()["detail"]=="editor_filename"
    first=save(fileName="기존 문서").json()
    assert first["name"]=="기존 문서.hwpx"
    ref={k:data[k] for k in ('sessionId','binding','exportId','sha256')}
    restored=post(c,"save-state",**ref).json()
    assert restored["name"]==first["name"] and restored["hostVersion"]==first["hostVersion"]
    receipt=dict(exportId=data['exportId'],binding=b,sha256=data['sha256'],
                 newVersion=first['hostVersion'],proof=restored['proof'])
    assert gate("acknowledgeSaved",binding=b,receipt=receipt)
    live=dict(b,hostVersion=first["hostVersion"])
    assert gate("getState",binding=live) and gate("exportDocument",binding=live)
    _,second_raw,rename=fake_export(c,sid,live,"second",padding=1)
    assert second_raw != raw
    existing=c.post("/api/files",headers={"x-filename":"existing.hwpx"},content=raw).json()
    conflict=rename(fileName="existing.hwpx")
    assert conflict.status_code==409 and conflict.json()["detail"]=="editor_name_exists"
    second=rename(fileName="새 이름.hwpx").json()
    assert second["name"]=="새 이름.hwpx" and second["version"]==1
    assert c.get('/api/files/'+first['hostVersion']+'/download').content==raw
    assert c.get('/api/files/'+existing['id']+'/download').content==raw
    assert c.get('/api/files/'+second['hostVersion']+'/download').content==second_raw


def test_open_prior_edition_separates_display_from_save_as_name(api):
    sid,gate,b=create(api)
    data,_,save=fake_export(api,sid,b)
    assert gate("exportDocument",binding=b)
    name="민원상담 - abc1234.hwpx"
    first=save(fileName=name).json()
    receipt=dict(exportId=data["exportId"],binding=b,sha256=data["sha256"],
                 newVersion=first["hostVersion"],proof=first["proof"])
    assert gate("acknowledgeSaved",binding=b,receipt=receipt)
    live=dict(b,hostVersion=first["hostVersion"])
    assert gate("getState",binding=live) and gate("exportDocument",binding=live)
    _,_,update=fake_export(api,sid,live,"second",padding=1)
    second=update().json()
    reader,_=start(api)
    for edition,saved in enumerate((first,second),1):
        plan=post(api,"plan",kind="open",sessionId=reader,binding=LOCAL,source=saved["hostVersion"]).json()
        assert plan["file"]["fileName"]==name
        assert (plan["name"]==name)==(edition==2)
        assert plan["sourceEdition"]==edition


def test_save_blank_hwpx_but_reject_unreadable_export(api):
    c = api
    sid,gate,binding = create(c)
    assert gate("exportDocument",binding=binding)
    def save(section):
        out = BytesIO()
        with ZipFile(out,"w") as z:
            z.writestr("mimetype","application/hwp+zip")
            z.writestr("Contents/header.xml","<head/>")
            z.writestr("Contents/content.hpf","<package/>")
            z.writestr("Contents/section0.xml",section)
        data = out.getvalue()
        meta = dict(sessionId=sid,binding=binding,sha256=digest(data),byteLength=len(data),
                    exportId="blank",exportRevision=binding["mutationRevision"])
        return c.post("/api/onedit/save",content=data,headers={"content-type":"application/octet-stream",
                      "x-onedit-export":json.dumps(meta)}),data
    assert save("<sec/>")[0].status_code==422
    assert save("<sec><p>")[0].status_code==422
    response,raw = save("<sec><p><run><t/></run></p></sec>")
    assert response.is_success
    source = response.json()["hostVersion"]
    assert c.get("/api/files/"+source+"/download").content==raw
    assert c.get("/api/files").json()[0]["status"]=="empty"


def test_large_save_and_selected_text_do_not_publish_the_whole_file(api):
    c = api
    sid, gate, binding = create(c)
    assert gate("exportDocument",binding=binding)
    meta, body, save = fake_export(c,sid,binding,padding=17*1024*1024)
    saved = save().json()
    source = saved["hostVersion"]
    assert c.get(f"/api/files/{source}/download").content == body
    receipt = dict(binding=binding,exportId=meta["exportId"],sha256=meta["sha256"],
                   newVersion=source,proof=saved["proof"])
    assert gate("acknowledgeSaved",binding=binding,receipt=receipt)
    current = dict(binding,hostVersion=source)
    assert gate("captureSelection",binding=current) and gate("readSelection",binding=current)
    snap = dict(snapshotId="s1",targetId="t1",binding=current,selectionRevision=2,
                start=0,end=2,expiresAt=ms()+60000,sourceSha256=digest("가상".encode()),
                formatDigest=digest(b"test"))
    send(c,c.chat,"무슨 뜻인가요?",onedit=dict(sessionId=sid,mode="ask",binding=current,
                                             text="가상",snapshot=snap,transfer=True))
    current_input = str(c.model.inputs[-1][-1])
    assert "가상" in current_input and "가상 자료" not in current_input
    assert c.get("/api/files").json()[0]["pending"]
    send(c,c.chat,"저장본을 읽어 줘.",files=[source],use_attached=True,
         onedit=dict(sessionId=sid,mode="file",binding=current))
    assert "가상 자료" in str(c.model.inputs[-1][-1])
    assert c.get("/api/files").json()[0]["approved"] == 1


def test_optimistic_save_conflict_between_windows(api):
    c=api
    sid1,g1,b1=create(c)
    sid2,g2,b2=create(c)
    assert g1("exportDocument",binding=b1) and g2("exportDocument",binding=b2)
    _,raw,save1=fake_export(c,sid1,b1)
    _,_,save2=fake_export(c,sid2,b2)
    assert save1().is_success
    conflict=save2()
    assert conflict.status_code==409 and conflict.json()["detail"]=="editor_save_conflict"
    assert g2("releaseExport",binding=b2,exportId="export1")
    assert len(post(c,"list",chat=c.cid).json())==1
    assert len(c.get('/api/files').json())==1


def test_authorization_epoch_and_chat_deletion(api):
    c=api
    sid,gate,b=create(c)
    foreign=post(c,"session",chat=c.post("/api/chats",headers={"Authorization":c.other}).json()["id"])
    assert foreign.status_code==403
    editor=c.app.state.onedit
    with editor.store.db() as db:
        load(editor,db,sid).expires=0
    assert not gate("captureSelection",binding=b)
    sid,gate,b=create(c)
    src=c.post('/api/files',headers={"x-filename":"book.txt"},content=b'fixture').json()["id"]
    assert c.put('/api/files/'+src+'/permission',json={"enabled":False}).is_success
    assert not gate("getState",binding=b)
    assert post(c,'renew',sessionId=sid).status_code==403
    sid,gate,b=create(c)
    assert c.delete(c.chat).is_success
    assert not gate("getState",binding=b)


def test_selected_text_requires_approved_current_turn_and_valid_snapshot(api):
    c=api
    sid,gate,b=create(c)
    head=c.get(c.chat).json()['head']
    word="오전"
    snap=dict(snapshotId="s1",targetId="t1",binding=b,selectionRevision=2,start=0,end=len(word),
              expiresAt=ms()+60000,sourceSha256=digest(word.encode()),formatDigest=digest(b"format"))
    ref=dict(sessionId=sid,binding=b,mode="edit",snapshot=snap,text=word,transfer=True)
    def attempt(data,**kwargs):
        payload=dict(text="수정",onedit=data,approve=True,parent=head)
        return c.post(c.chat+"/send",json=payload|kwargs)
    assert attempt(ref).status_code==403
    assert gate("captureSelection",binding=b) and gate("readSelection",binding=b)
    for bad in [dict(transfer=False),dict(text="다른 내용"),dict(approval={}),
                dict(snapshot=dict(snap,expiresAt=ms()-1)),dict(adjacent={"before":"a"*121,"after":""})]:
        assert attempt(ref|bad).status_code in (403,409,422)
    for fields in (dict(web=True),dict(history=True),dict(approve=False),dict(correction=True)):
        assert attempt(ref,**fields).status_code==403
    assert len(c.model.inputs)==1
    tid=send(c,c.chat,"수정",onedit=ref)
    items=c.model.inputs[-1][-1]["content"]
    assert word in items[0]["text"] and "current_document" in items[0]["text"]
    assert items[-1]["text"]=="수정" and all(key not in str(items) for key in
           ("snapshotId","formatDigest","sessionId","sessionProof","targetId","workingCopyId"))
    assert word not in json.dumps(c.get(c.chat).json(),ensure_ascii=False)
    editor=c.app.state.onedit
    with editor.store.db() as db:
        assert load(editor,db,sid).edit["turn"]==tid

def test_preload_has_no_data_and_binds_once_to_an_owned_chat(api):
    c=api
    grant,_,gate=session(c,warm=True)
    sid=grant["sessionId"]
    assert gate("connect", permissions=list(SCOPES))
    assert gate("getState",binding=LOCAL)
    assert not gate("exportDocument",binding=LOCAL)
    assert not post(c,"plan",kind="create",blank=True,sessionId=sid,binding=LOCAL).is_success
    foreign=c.post("/api/chats",headers={"Authorization":c.other}).json()["id"]
    assert not post(c,"bind-chat",sessionId=sid,chat=foreign).is_success
    assert post(c,"bind-chat",sessionId=sid,chat=c.cid).is_success
    assert not post(c,"bind-chat",sessionId=sid,chat=c.cid).is_success
    assert not post(c,"plan",kind="create",blank=True,sessionId=sid,binding={**LOCAL,"mutationRevision":3}).is_success
    assert post(c,"plan",kind="create",blank=True,sessionId=sid,binding=LOCAL).json()["name"]=="새 문서.hwpx"
    assert not post(c,"plan",kind="create",blank=True,sessionId=sid,binding=LOCAL).is_success
    assert not gate("exportDocument",binding=LOCAL)
    assert gate("prepareDocument",binding=LOCAL)


def test_literal_replacement_is_one_exact_user_directed_change():
    from fastapi import HTTPException
    from galpi.onedit.working import literal_replacement

    q = "이번 안내문에서 36명만 40명으로 바꿔 주세요"
    line = "모집 정원 36명, 기존 정원 36명"
    assert literal_replacement(q, line, line.index("36")) == "모집 정원 40명, 기존 정원 36명"
    assert literal_replacement(q, line, line.rindex("36")) == "모집 정원 36명, 기존 정원 40명"
    for request, original, offset in [
        (q, "136명", 1), (q, "36명", -1), (q, "37명", 0),
        (q + " 2회만 4회로 변경", "36명", 0), ("36명을 40건으로 변경", "36명", 0),
        ("지난번 계획", "36명", 0),
    ]:
        with pytest.raises(HTTPException):
            literal_replacement(request, original, offset)


def test_reading_copy_requires_spoken_turn_and_approved_bytes(api):
    from io import BytesIO
    from zipfile import ZipFile
    from lxml import etree
    from galpi.writing import catalog

    method = next(i for i in catalog() if i.get("style") == "spoken")
    body = "주민 여러분, 반갑습니다.\n\n오늘 A & B의 **새 길**을 소개합니다.[S1]"
    api.model.replies = [body, body]
    ordinary = send(api,api.chat,"그대로 써 줘.")
    turn = send(api,api.chat,"말씀자료 작성",onedit=dict(mode="compose",
                writing=dict(key=method["key"], sha256=method["sha256"])))
    sid,gate = start(api)
    args = dict(kind="open",binding=LOCAL,sessionId=sid)
    request = dict(args,reading=True,turn=turn,title="개회사",hash=digest(body.encode()))
    assert post(api,"plan",**dict(request, turn=ordinary)).status_code==422
    assert post(api,"plan",**dict(request, hash="0"*64)).status_code==409
    opened = post(api,"plan",**request)
    assert opened.is_success, opened.text
    plan = opened.json()
    file, op, expiry = plan["file"], plan["operationId"], plan["expiresAt"]
    assert not plan.get("versionBase") and plan["reading"] and file["fileName"]=="개회사.hwpx"
    assert post(api,"reading-open",sessionId=sid,operationId="wrong").status_code==409
    raw = post(api,"reading-open",sessionId=sid,operationId=op).content
    assert digest(raw)==file["sha256"]
    with ZipFile(BytesIO(raw)) as z:
        header = etree.fromstring(z.read("Contents/header.xml"))
        section = etree.fromstring(z.read("Contents/section0.xml"))
        assert [t.text for t in section.iter("{*}t")] == ["주민 여러분, 반갑습니다.", "오늘 A & B의 새 길을 소개합니다."]
        for run in section.iter("{*}run"):
            ref = run.get("charPrIDRef")
            assert header.find(f".//{{*}}charPr[@id='{ref}']").get("height")=="1800"
    preview=fingerprint(["onedit-host",2,"1.0","checked-open-v1",sid,op,LOCAL,file,expiry])
    review=post(api,"review",**args,operationId=op,preview=dict(previewDigest=preview,expiresAt=expiry)).json()
    approval=post(api,"approve",**review,binding=LOCAL,sessionId=sid,confirmed=True).json()
    auth=dict(binding=LOCAL,destination=plan["destination"],operation=dict(id=op,kind="openDocument",phase="authorize-write"))
    assert not gate("openDocument",**auth,open=dict(file=dict(file,sha256="0"*64),approval=approval))
    for _ in range(2):
        assert gate("openDocument",**auth,open=dict(file=file,approval=approval))
    b=dict(plan["destination"],documentInstanceId="current",mutationRevision=1)
    assert gate("getState",binding=b)
    assert post(api,"reading-open",sessionId=sid,operationId=op).status_code==409


def test_question_cell_coordinates_are_scoped_to_ask(api):
    c = api
    sid, gate, binding = create(c)
    word = "제목\n\n내용"
    box = dict(row=1, column=1, rowSpan=2, columnSpan=1)
    cells = [box, dict(box, column=2, rowSpan=1), dict(box, row=2, column=2, rowSpan=1)]
    snap = dict(snapshotId="s1", targetId="t1", binding=binding, selectionRevision=2, start=0,
                end=len(word), expiresAt=ms()+60000, sourceSha256=digest(word.encode()),
                formatDigest=digest(b"format"), cellBlock=cells)
    ref = dict(sessionId=sid, binding=binding, mode="ask", snapshot=snap, text=word, transfer=True)
    head = c.get(c.chat).json()["head"]
    assert gate("captureSelection", binding=binding) and gate("readSelection", binding=binding)
    for mode, block in [("edit", cells), ("ask", cells[:2]), ("ask", cells[::-1]),
                        ("ask", [box, cells[1], dict(cells[2], column=1)]),
                        ("ask", [dict(box, row=True), *cells[1:]])]:
        payload = dict(text="질문", onedit=dict(ref, mode=mode, snapshot=dict(snap, cellBlock=block)),
                       approve=True, parent=head)
        assert c.post(c.chat+"/send", json=payload).status_code == 422
    send(c, c.chat, "질문", onedit=ref)
    data = c.model.inputs[-1][-1]["content"][0]["text"]
    assert "rowSpan" in data and "columnSpan" in data and "snapshotId" not in data
    from galpi.onedit.review import question_cells
    assert question_cells(cells, word) == [dict(item, text=value) for item, value in zip(cells, word.split("\n"))]


@pytest.mark.parametrize("distributed", [False, True])
def test_editor_close_retires_only_owned_session_even_when_expired(api, distributed):
    bridge = api.app.state.onedit
    bridge.distributed = distributed
    sid, _ = start(api)
    if distributed:
        with bridge.store.db() as db:
            row = db.execute("SELECT data FROM editor_transient WHERE sid=?", (sid,)).fetchone()
            data = json.loads(row[0])
            data["session"]["expires"] = 1
            db.execute("UPDATE editor_transient SET data=? WHERE sid=?", (json.dumps(data), sid))
    else:
        bridge.sessions[sid].expires = 1
    assert api.post("/api/onedit/close",json={"sessionId":sid},headers={"Authorization":api.other}).status_code == 403
    for _ in range(2):
        assert post(api,"close",sessionId=sid).json() == {"closed":True}
    assert sid not in bridge.sessions
    with bridge.store.db() as db:
        assert not db.execute("SELECT 1 FROM editor_transient WHERE sid=?", (sid,)).fetchone()
