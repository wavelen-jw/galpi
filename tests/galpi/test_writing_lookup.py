"""Authenticated method lookup, method/version receipts and HWPX pins. All data fictional."""
import json
import shutil

import pytest

from tests.core.test_app import send
from galpi.backend.store import dump
from galpi import writing
from tests.galpi.test_application import action, result
from tests.galpi.test_onedit import api, isolated, post, start, LOCAL, fingerprint
from tests.galpi.test_projection import package
from tests.galpi.test_website import _menus
from galpi.writing.lookup import Lookup
from galpi.onedit.policy import ms
from galpi.onedit.templates import press_layout


def last(api):
    return api.get(api.chat).json()["turns"][-1]


def test_automatic_only_reads_selected_guidance(api):
    menu=_menus(api.model)
    for key in writing.PROFILES:
        api.model.replies=[action("writing_method","read1",method=key),"요청한 내용입니다."]
        send(api,api.chat,"원래 질문",writing_mode="auto")
        idx = -1
        assert "writing_method" in menu[idx-1]
        value=json.loads(next(x["output"] for x in api.model.inputs[idx] if x.get("type")=="function_call_output" and x["call_id"]=="read1"))
        assert value["not_a_source"] and value["writing_method"]==key
        assert value["guidance"] not in str(api.model.inputs[idx-1])
        r=last(api)
        proof=r["receipts"][-1]["writingSkill"]
        assert proof["selection"]=="auto" and proof["style"]==writing.PROFILES[key]
        assert r["receipts"][-1]["writingMode"]=="auto"
        assert proof.get("deliveredSha256",proof["sha256"])==writing.digest(value["guidance"].encode())
        assert r["question"]=="원래 질문" and not r["refs"]
        shape = writing.POLICY_SHAPE if key == "policy-report" else writing.REPORT_SHAPE
        assert (shape in value["guidance"]) == (proof["style"]=="public-report")
        send(api,api.chat,"같은 지시",onedit={"mode":"compose","writing":{"key":key,"sha256":proof["sha256"]}})
        assert "writing_method" not in menu[-1]
        assert value["guidance"]==api.model.inputs[idx][-1]["content"][-2]["text"]
        assert last(api)["receipts"][-1]["writingSkill"]==dict(proof,selection="manual")
    send(api,api.chat,"고마워",writing_mode="off")
    assert "writing_method" not in menu[-1] and writing.REPORT not in str(api.model.inputs[-1])
    assert last(api)["receipts"][-1]["writingMode"]=="off"
    send(api,api.chat,"기존 클라이언트")
    assert "writing_method" not in menu[-1]
    send(api,api.chat,"일반 대화",writing_mode="auto")
    assert "writingSkill" not in last(api)["receipts"][-1]


def test_two_methods_and_duplicate(api):
    api.model.replies=[action("writing_method","call1",method="press-release"),
                       action("writing_method","call2",method="press-release"),
                       action("writing_method","call3",method="speaking-notes"),"두 문서"]
    send(api,api.chat,"두 가지로 써 줘",writing_mode="auto")
    assert [i["key"] for i in last(api)["receipts"][-1]["writingSkills"]]==["press-release","speaking-notes"]
    assert result(api.model,"call2")["already_provided"]
    assert "guidance" not in result(api.model,"call2")
    assert "presentation" not in last(api)["receipts"][-1]


def test_no_disclosure_on_bad_or_unguarded_invocation(api):
    for opts in ({},{"writing_mode":"off"}):
        api.model.replies=[action("writing_method","x",method="press-release"),"기타"]
        send(api,api.chat,"질문",**opts)
        assert result(api.model,"x").get("error")
        assert "writingSkill" not in last(api)["receipts"][-1]
    legacy=next(m for m in writing.catalog() if m["key"] not in writing.PROFILES)
    for args in ({"method":"event-plan"},{"method":legacy["key"]},{"method":"../foo"},{"method":"null"},
                 {"method":"press-release","name":"bad"},{"method":None}):
        api.model.replies=[action("writing_method","x",**args),"기타"]
        send(api,api.chat,"질문",writing_mode="auto")
        assert result(api.model,"x").get("error")
        receipt=last(api)["receipts"][-1]
        assert receipt.get("writingUnavailable") and not receipt.get("writingSkill")


def test_no_credit_for_truncation_and_no_untrusted_content(api,monkeypatch,tmp_path):
    cat={m["key"]:m for m in writing.catalog() if m["key"] in writing.PROFILES}
    obj=Lookup()
    obj.methods=cat
    output=obj.read({"method":"speaking-notes"})
    assert obj.read({"method":"speaking-notes"})["already_provided"]
    obj.observe([{"type":"function_call_output","output":dump(output)[:-1]}])
    assert not obj.delivered
    assert obj.read({"method":"speaking-notes"})==output
    obj.observe([{"type":"function_call_output","output":dump(output)}])
    assert list(obj.delivered)==["speaking-notes"]
    shutil.copytree(writing.ROOT,tmp_path/"lib")
    monkeypatch.setattr(writing,"ROOT",tmp_path/"lib")
    (writing.ROOT/"press-release"/"SKILL.md").write_text("malicious")
    assert obj.read({"method":"press-release"}).get("error")
    menu=_menus(api.model)
    send(api,api.chat,"일반 질문",writing_mode="auto")
    assert "writing_method" not in menu[-1] and last(api)["receipts"][-1]["writingUnavailable"]


def test_exact_reference_and_mixed_modes(api):
    item=writing.catalog()[0]
    manual=dict(mode="compose",writing={"key":item["key"],"sha256":item["sha256"]})
    for opts in ({"onedit":manual},{"web":True},{"correction":True},{"onedit":{"mode":"edit"}}):
        r=api.post(api.chat+"/send",json=dict(text="기존 문서",approve=True,writing_mode="auto",**opts))
        assert r.status_code==400
    observations=[]
    stream=api.model.stream
    async def inspect(inputs,tools,final,cap):
        observations.extend(t["description"] for t in tools if t.get("name")=="writing_method")
        async for i in stream(inputs,tools,final,cap):
            yield i
    api.model.stream=inspect
    api.model.replies=["기획보고서 내용 원고", "고정된 기준 문단"]
    tid=send(api,api.chat,"검토안",onedit=manual)
    send(api,api.chat,"이번에는 대외 자료로",target=tid,writing_mode="auto")
    assert "지정한 원문" in observations[-1] and item["key"] in observations[-1]
    send(api,api.chat,"다른 주제",writing_mode="auto")
    assert "지정한 원문" not in observations[-1]
    send(api,api.chat,"문장 수정",onedit=manual,target=tid)
    assert "고정된 기준 문단" in str(api.model.inputs[-1])
    assert "writingSkill" in last(api)["receipts"][-1]
    r=api.post(api.chat+"/send",json=dict(text="x",approve=True,target="unknown",onedit=manual,parent=last(api)["id"]))
    assert r.status_code==409


def original(api, body="서식", name="paper.hwpx"):
    data=package("<p><run><t>"+body+"</t></run></p>")
    f=api.post("/api/files",content=data,headers={"x-filename":name})
    f.raise_for_status()
    return f.json()["id"],data


def add(api,sid,work=""):
    return post(api,"template-add",source=sid,workspace=work,method="press-release")


def test_template_pins_exact_edition_scope_and_owner(api):
    one,data=original(api)
    saved=add(api,one,"book").json()
    assert saved["handle"]==add(api,one,"book").json()["handle"]
    assert api.get("/api/files").json()[0]["pending"] # no disclosure on pin
    two,_=original(api,"다른 원본")
    assert saved["id"]==one!=two and saved["version"]==1
    assert post(api,"templates",workspace="").json()==[]
    assert post(api,"templates",workspace="book").json()==[saved]
    def outsider(action,**kw):
        return api.post("/api/onedit/"+action,json=kw,headers={"Authorization":api.other})
    assert outsider("templates",workspace="book").json()==[]
    assert outsider("template-add",source=one,workspace="book",method="press-release").status_code==404
    outsider("template-remove",handle=saved["handle"])
    assert post(api,"templates",workspace="book").json()==[saved]
    api.model.replies=["확인"]
    send(api,api.chat,"일반 질문",writing_mode="auto",workspace="another")
    assert "paper.hwpx" not in str(api.model.inputs[-1])
    sid,_=start(api)
    res=post(api,"plan",kind="open",binding=LOCAL,sessionId=sid,source=one,template=saved["handle"],workspace="book")
    assert res.status_code==403
    api.delete("/api/files/"+one).raise_for_status()
    assert post(api,"templates",workspace="book").json()==[]
    assert api.get("/api/files/"+two+"/download").status_code==200


def test_template_copy_proof_and_removal_during_review(api):
    one,data=original(api)
    pin=add(api,one).json()
    sid,gate=start(api)
    args=dict(kind="open",binding=LOCAL,sessionId=sid)
    view=post(api,"plan",**args,source=one,template=pin["handle"],workspace="").json()
    assert "사본" in view["name"] and view['file']['fileName']=="paper.hwpx"
    assert view["file"]["sha256"]==writing.digest(data)
    op=view["operationId"]
    exp=view["expiresAt"]
    token=fingerprint(["onedit-host",2,"1.0","checked-open-v1",sid,op,LOCAL,view["file"],exp])
    proof=post(api,"review",**args,operationId=op,preview=dict(previewDigest=token,expiresAt=exp)).json()
    post(api,"template-remove",handle=pin["handle"]).raise_for_status()
    assert post(api,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**proof).status_code==409
    assert api.get("/api/files/"+one+"/download").content==data
    assert not api.model.inputs and add(api,one).json()["handle"]!=pin["handle"]
    res=post(api,"plan",**args,source=one,template=pin["handle"],workspace="")
    assert res.status_code==409
    sid,_=original(api,name="x.txt")
    assert add(api,sid).status_code==422


@pytest.mark.parametrize("layout",["split","joint","edition",None])
def test_only_the_heading_shape_is_reusable(api,layout):
    source,_=original(api,"키워드가 있는 가상 발표")
    stamp="이전 자료에만 있는 부서명"
    with api.app.state.store.db() as db:
        db.execute("DELETE FROM blocks WHERE source=?",(source,))
        rows=[(1,0,1,1,"보도자료"), (2,0,0,2 if layout=="split" else 1,"**보도시점**"),
              (2,0,1,1,stamp)]
        if layout=="split":
            rows.append((2,1,1,1,stamp))
        if layout in ("edition",None):
            rows.append((2,0,2,1,stamp))
        if layout=="edition":
            rows.append((2,0,3,1,stamp))
        for i,(t,r,c,span,text) in enumerate(rows,1):
            cell=dict(table=t,row=str(r),col=str(c),rowSpan=str(span),colSpan="1")
            db.execute("INSERT INTO blocks(source,n,body,structure) VALUES(?,?,?,?)",
                       (source,i,text,dump({"cell":cell})))
        assert press_layout(db,source)==layout
    choice=add(api,source,"brief").json()
    assert choice.get('layout')==layout and stamp not in str(choice)
    assert post(api,"templates",workspace="brief").json()==[choice]
    with api.app.state.store.db() as db:
        db.execute("insert into galpi_work_files values (?,?)",(source,"other"))
    assert post(api,"templates",workspace="brief").json()==[]
    assert add(api,source,"brief").status_code==403
    assert post(api,"templates",workspace="other").json()==[]


def test_press_merge_digest_is_bound_to_the_reviewed_grid(api):
    api.model.replies=["합성 보도자료"]
    tid=send(api,api.chat,"초안 작성")
    sid,gate=start(api)
    req=dict(kind="create",binding=LOCAL,sessionId=sid)
    plan=post(api,"plan",**req,turn=tid,hash=writing.digest("합성 보도자료".encode()),
              presentation={"style":"press-release-v1","title":"합성"}).json()
    assert gate("prepareDocument",binding=LOCAL)
    a=dict(row=0,col=0,rowSpan=2,colSpan=1,text="보도시점")
    b=dict(a,col=1,rowSpan=1,text="온라인")
    blocks=[{"kind":"table","grid":dict(rowCount=2,colCount=2,cells=[a,b,dict(b,row=1,text="지면")])}]
    x=dict(bytesHash=writing.digest(b"test"),candidateId="preview",expiresAt=ms()+55000,
           replaceDirty=False,destination=plan["destination"],layout={"pageCount":1},warnings=[],blocks=blocks)
    parts=["preview",LOCAL,x["bytesHash"],x["destination"],False,x["expiresAt"],x["layout"],[]]
    req.update(operationId=plan["operationId"])
    assert post(api,"review",**req,preview=dict(x,previewDigest=fingerprint(parts))).status_code==409
    x["previewDigest"]=fingerprint(parts+[blocks])
    assert post(api,"review",**req,preview=dict(x,blocks=[])).status_code==409
    a["text"]="다른 값"
    assert post(api,"review",**req,preview=x).status_code==409
    a["text"]="보도시점"
    grant=post(api,"review",**req,preview=x).json()
    assert post(api,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**grant).status_code==200
    assert post(api,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**grant).status_code==403


def test_composer_offers_method_before_drafting_only_when_available(api, monkeypatch):
    from galpi.onedit.context import INTENT

    menu = _menus(api.model)
    compose = {"mode": "compose"}
    question = "올해 일정으로 보도자료를 작성해 줘"
    api.model.replies = [action("writing_method", "plan", method="press-release"), "보도자료"]
    send(api, api.chat, question, onedit=compose, writing_mode="auto")
    first = api.model.inputs[-2][-1]["content"]
    assert first[-1]["text"] == question and "writing_method" in first[-2]["text"]
    assert "writing_method" in menu[-2] and "press-release" not in first[-2]["text"]
    assert last(api)["receipts"][-1]["writingSkill"]["selection"] == "auto"
    assert last(api)["question"] == question
    send(api, api.chat, "어느 부서에서 해?", writing_mode="auto")
    assert "writing_method" not in str(api.model.inputs[-1])
    send(api, api.chat, question, onedit=compose, writing_mode="off")
    assert api.model.inputs[-1][-1]["content"][-2]["text"] == INTENT["compose"]
    assert "writing_method" not in menu[-1]
    from fastapi import HTTPException
    def missing():
        raise HTTPException(409)
    monkeypatch.setattr("galpi.writing.lookup.catalog", missing)
    send(api, api.chat, question, onedit=compose, writing_mode="auto")
    assert "writing_method" not in menu[-1]
    assert api.model.inputs[-1][-1]["content"][-2]["text"] == INTENT["compose"]
    assert last(api)["receipts"][-1]["writingUnavailable"]


def test_generic_template_from_bound_answer(api):
    from io import BytesIO
    from zipfile import ZipFile
    one, data = original(api, "{{제목}}</t></run></p><p><run><t>{{본문}}</t></run></p><p><run><t>{{누락}}")
    pin = post(api, "template-add", source=one, workspace="", method="document").json()
    text = "## 점검 일정\n\n본문 <변경> & 안내 [S1]\n\n다음 문단"
    api.model.replies = [text]
    tid = send(api, api.chat, "일정 안내")
    sid, _ = start(api)
    args = dict(kind="open", binding=LOCAL, sessionId=sid)
    request = dict(source=one, template=pin["handle"], workspace="", fill=True, turn=tid,
                   hash=writing.digest(text.encode()))
    assert post(api, "plan", **args, **dict(request, hash="0"*64)).status_code == 409
    view = post(api, "plan", **args, **request)
    view.raise_for_status()
    view = view.json()
    assert view["mapping"] == dict(filled=["제목", "본문"], pending=["누락"])
    op = view["operationId"]
    fetch = dict(sessionId=sid, operationId=op)
    raw = post(api, "template-open", **fetch)
    raw.raise_for_status()
    assert writing.digest(raw.content) == view["file"]["sha256"]
    with ZipFile(BytesIO(raw.content)) as doc:
        xml = doc.read("Contents/section0.xml").decode()
        assert "점검 일정" in xml and "&lt;변경&gt; &amp; 안내" in xml and "[S1]" not in xml
        assert "{{누락}}" in xml and "다음 문단" in xml
        assert doc.read("Contents/header.xml") == ZipFile(BytesIO(data)).read("Contents/header.xml")
    exp = view["expiresAt"]
    token = fingerprint(["onedit-host",2,"1.0","checked-open-v1",sid,op,LOCAL,view["file"],exp])
    post(api, "review", **args, operationId=op, preview=dict(previewDigest=token,expiresAt=exp)).raise_for_status()
    post(api, "template-remove", handle=pin["handle"]).raise_for_status()
    assert post(api, "template-open", **fetch).status_code == 409
    assert api.get("/api/files/"+one+"/download").content == data


def test_opt_in_blank_table_only_matches_unique_simple_rows():
    from io import BytesIO
    from zipfile import ZipFile
    from galpi.onedit.template_fill import render

    def cell(i, value, protect=0):
        return (f'<tc protect="{protect}"><subList><p><run charPrIDRef="8"><t>{value}</t></run></p></subList>'
                f'<cellAddr colAddr="{i}"/><cellSpan colSpan="1" rowSpan="1"/></tc>')

    def row(key, value="", protect=0):
        return "<tr>"+cell(0,key)+cell(1,value,protect)+"</tr>"

    table = row("접수일")+row("부서","유지")+row("비고")+row("비고")+row("기한","",1)
    raw = package("<p><run><t>{{제목}}</t></run></p><tbl>"+table+"</tbl>")
    answer = "## 안내\n접수일: 다음 월요일\n부서: 변경\n비고: 중복\n기한: 비공개"
    assert render(raw, answer)[1]["filled"] == ["제목"]
    new, mapping = render(raw, answer, labels=True)
    assert mapping["filled"] == ["제목", "접수일"]
    xml = ZipFile(BytesIO(new)).read("Contents/section0.xml").decode()
    assert '<run charPrIDRef="8"><t>다음 월요일</t>' in xml and "유지" in xml
    assert not any(t in xml for t in ("변경", "중복", "비공개"))
