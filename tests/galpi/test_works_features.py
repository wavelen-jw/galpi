"""Only synthetic data, pinned connection and in-process WORKS mock."""
import base64
import json
import os
from datetime import date
from types import SimpleNamespace

import jwt
import pytest
from galpi import collection, works_auth as auth, works_features as api
from tests.galpi.test_works_government import (
    government, lab, notes_lab, browsers, site, settings, post, office_browser, MAIL, LINK, JOBS)
from tests.galpi.test_website import FRAME, LUNA, _thread
from tests.galpi.test_account_continuity import say
from tests.galpi.test_application import action
from tests.galpi.test_collection_dispatch import create

PATH=JOBS.removesuffix("/collections")+"/works"


@pytest.fixture
def tools(government,monkeypatch):
    g=government
    import socket
    def block(*args,**kwargs):
        raise AssertionError("network disabled")
    monkeypatch.setattr(socket,"create_connection",block)
    monkeypatch.setattr(socket,"getaddrinfo",block)
    from galpi import works_government as gov
    g.sent=[]
    g.sample=g.post_file=b"abc"
    g.storage=[]
    g.location="https://files.example.test/approved/file"
    g.expire="2099-01-01T00:00:00+09:00"
    g.event=dict(eventId="meeting",summary="회의",visibility="PRIVATE",organizer={"email":"member@example.test"},
                 start=dict(dateTime="2027-01-01T10:00:00",timeZone="Asia/Seoul"),
                 end=dict(dateTime="2027-01-01T11:00:00",timeZone="Asia/Seoul"))
    class FileServer(gov.Pinned):
        def request(self,method,path,body,headers):
            g.storage.append((self,method,path,body,headers))
            self.status=201 if method=="POST" else 200
        def getresponse(self):
            return self
        def read(self,size):
            return g.post_file if "approved" in g.storage[-1][2] else b"abc"
    monkeypatch.setattr(gov,"Pinned",FileServer)
    g.bad_file=False
    row=g.config["profiles"][0]
    row["members"]={}
    row["tools"]=dict(features=list(api.LABELS),domain_id=42,email_domains=["example.test","example.org"],
        on_ids={g.uid:"staff"},service_app=dict(client_id="general",secret_file="app.token",
        service_account="app@example.test",private_key_file="sign.pem"),probe_message=7,probe_attachment=2,
        probe_post={"공지":9},readers={"business_contact":[g.uid],"posts":[g.uid],"post_files":[g.uid]},bot_id="83",channels={"관리":"12"},boards={"공지":"11"},executives={"국장":"exec@example.test"})
    row["tools"].update(storage=dict(host="files.example.test",ips=["10.77.22.14"],prefix="/approved/"),
                        bigfile=dict(host="large.example.test",ips=["10.77.22.15"],prefix="/"),
                        probe_big_message=7,probe_big_name="large.txt",probe_event="meeting",probe_post_file={"공지":"F1"})
    for op in ("post_download","post_upload","bot_file","event_update","event_delete"):
        row["tools"]["readers"][op]=[g.uid]
    g.path.write_text(json.dumps(g.config))
    g.draft.update(features=list(api.LABELS),permissions=["mail.read","mail"])
    link=SimpleNamespace(panel={"origin":FRAME,"phase":3},store=g.c.web.work.state.store)
    monkeypatch.setattr(g.c.web,"team_link",link)
    monkeypatch.setattr(g.c.web.work.state,"team_link",link)
    monkeypatch.setattr(collection,"today",lambda:date(2026,12,28))
    def mock(p,url,*,form=None,token=None,payload=None,mail=None,params=None,**kw):
        g.requests.append(url)
        if form:
            claims=jwt.decode(form["assertion"],options={"verify_signature":False})
            if claims["iss"]=="general":
                assert "delegated_user" not in claims
            else:
                assert claims["delegated_user"]=="member@example.test"
            return dict(token_type="Bearer",access_token="mock",expires_in=3600,scope=form["scope"])
        assert token=="mock"
        if url.endswith("external-key-to-email"):
            assert payload==dict(keyType="onid",keyValues=["staff"])
            return dict(results=[dict(externalKey="staff",email="member@example.test")])
        if kw.get("method"):
            g.sent.append((kw["method"],payload))
            return {}
        if kw.get("location"):
            assert url.endswith("/posts/9/attachments/F1")
            return dict(location=g.location)
        if payload and url.endswith("/attachments"):
            g.sent.append((url,payload))
            return dict(uploadUrl=g.location,fileId="file-1")
        if payload or mail:
            g.sent.append((url,payload or mail))
            return {}
        if url.endswith("/bots"):
            return dict(bots=[dict(botId=83)])
        if url.endswith("/posts"):
            return dict(posts=[dict(boardId=11,postId=9,title="공고")],responseMetaData=dict(nextCursor="next"))
        if url.endswith("/posts/9"):
            return dict(boardId=11,postId=9,title="공고",body="<p>공고 내용</p>")
        if url.endswith("/posts/9/attachments"):
            return dict(attachments=[dict(attachmentId="F1",fileName="test.txt",fileSize=len(g.post_file))])
        if url.endswith("/permission"):
            return dict(visibility="PRIVATE")
        if url.endswith("/orgunits/search"):
            return dict(orgUnits=[dict(orgUnitName="기획팀",email="team@example.test")])
        if url.endswith("/users/search"):
            assert params["domainId"]==42
            return dict(users=[dict(email="bad@else.test"),dict(email="a@example.test",domainId=7),
                        dict(email="friend@example.test",userName=dict(lastName="김",firstName="갈피"),
                        telephone="02-000-0000",cellPhone="private-number",
                        organizations=[dict(domainId=42,levelName="사무관",
                                            orgUnits=[dict(orgUnitName="기획팀",positionName="팀장")])])])
        if url.endswith("/calendar/events/meeting"):
            return dict(eventComponents=[g.event])
        if url.endswith("/calendar/events") and "member%40" in url:
            return dict(events=[dict(eventComponents=[g.event])])
        if url.endswith("/calendar/events"):
            return dict(events=[dict(eventComponents=[dict(summary="비밀",visibility="PRIVATE")])])
        assert "/member%40example.test/mail/" in url
        if url.endswith("/mailfolders"):
            return dict(mailFolders=[dict(folderId=i,folderType="S") for i in (0,1)])
        if url.endswith("/unread-count"):
            return dict(count=1)
        if url.endswith("/search"):
            assert params["previewMode"]=="attachment"
            return {"mails":[{"mailId":7,"subject":"<mark>검색</mark>","from":{"email":"a@example.test"},
                "receivedTime":"12:00","body":"공개 금지"}]}
        if url.endswith("/children"):
            assert params["isUnread"]=="true"
            return {"mails":[{"mailId":7,"subject":"결과","from":{"email":"b@example.org"},"receivedTime":"12:10"}]}
        if url.endswith("/7"):
            return dict(mail={"mailId":7,"subject":"결과","body":"<p>시험 원문</p>","from":{"email":"friend@example.test"}},
                        attachments=[dict(attachmentId=2,filename="sample.txt",size=len(g.sample)),
                        dict(attachmentId=-1,filename="large.txt",size=3,bigFileExpireTime=g.expire,bigFileFid="secret-file&rl=1")])
        if url.endswith("/attachments/2"):
            return dict(filename="sample.txt",data=base64.b64encode(g.sample).decode() if not g.bad_file else "YQ==")
        raise AssertionError(url)
    monkeypatch.setattr(auth,"request",mock)
    return g


def activate(g):
    result=post(g.c,"works.test",consent=True,**g.draft)
    assert result["ok"],result["results"]
    assert len(result["results"])==len(g.draft["features"]) and not g.sent
    post(g.c,"works.apply",proof=result["proof"],**g.draft)
    assert g.c.post(LINK+"?consent=true&send=true").is_success
    return g.c.get(MAIL).json()["works"]["generation"]


def test_features(tools):
    g=tools
    assert not post(g.c,"works.test",**g.draft)["ok"]
    generation=activate(g)
    assert not g.other.get(PATH).json()["features"]
    def run(feature,data,status=200,**kw):
        r=g.c.post(PATH,json=dict(feature=feature,data=data,generation=generation,consent=True,**kw))
        assert r.status_code==status,r.text
        return r.json()
    assert run("organization",dict(query="기획"))["rows"][0]["name"]=="기획팀"
    assert len(run("directory",dict(query="김"))["rows"])==1
    assert "비밀" not in str(run("executive",dict(day="2027-01-01",executive="국장")))
    assert run("inbox",{})["rows"][0]["id"]=="7"
    assert "시험 원문" in run("body",dict(id=7))["body"]
    assert run("download",dict(id=7,attachment=2))["data"]=="YWJj"
    run("download",dict(id=7,attachment=9),422)
    run("body",dict(id="../10"),422)
    for op,extra in [("event",dict(start="2027-01-01T12:00",end="2027-01-01T13:00")),
                     ("board",dict(board="공지")),("bot",dict(channel="관리")),
                     ("send",dict(to="a@example.org",file=dict(name="test.txt",data="YWJj")))]:
        data=dict(title="회의",body="확인",**extra)
        before=len(g.sent)
        proof=run(op,data,phase="preview")["proof"]
        run(op,dict(data,body="변경"),409,phase="confirm",proof=proof)
        assert len(g.sent)==before
        run(op,data,phase="confirm",proof=proof)
        run(op,data,409,phase="confirm",proof=proof)
        assert len(g.sent)==before+1
    assert g.sent[-1][1]["attachments"][0]["data"]=="YWJj"
    g.bad_file=True
    result=post(g.c,"works.test",consent=True,**dict(g.draft,revision=1))
    assert [r["name"] for r in result["results"] if not r["ok"]]==["download","sync"]
    assert run("inbox",{})["rows"]
    post(g.c,"works.pause",revision=1)
    assert not g.c.get(PATH).json()["features"]


def test_remind(tools):
    g=tools
    generation=activate(g)
    path=JOBS+"/"+create(g.c)["id"]+"/dispatch"
    rows=g.c.get(path+"?mode=bot").json()["rows"]
    row=next(r for r in rows if not r["reason"])
    r=g.c.post(path,json=dict(mode="bot",keys=[row["key"]],generation=generation))
    assert r.json()[row["key"]]=="accepted",r.text
    assert len(g.sent)==1 and g.sent[0][1]["content"]["link"]==row["link"]


@pytest.mark.parametrize("panel",[True,False])
def test_handoff(tools,site,monkeypatch,panel):
    g=tools
    activate(g)
    if not panel:
        monkeypatch.setattr(g.c.web.work.state.team_link,"panel",None)
    path=_thread(g.c,LUNA)
    draft=dict(feature="send",target="a@example.org",title="회의",body="안내",day="",start="",end="")
    site.models[0].replies=[action("prepare_works","work",**draft),"발송 전 확인해 주세요."]
    say(g.c,path,"luna","a@example.org로 회의 안내 메일 보내줘")
    last=g.c.get(path).json()["turns"][-1]
    assert not g.sent and last["receipts"][-1]["worksPlan"]==draft


@pytest.mark.skipif(not os.getenv("OFFICE_CHROME"),reason="requires local Chromium")
def test_feature_browser(tools,lab,tmp_path):
    from playwright.sync_api import expect
    def exercise(page,ui,shot):
        page.locator("#works-tab").click()
        page.locator("#works-users input").check()
        page.locator('#works-permissions input[value="mail"]').check()
        for box in page.locator("#works-features input").all():
            box.check()
        page.locator("#works-consent").check()
        page.locator("#works-test").click()
        expect(page.locator("#works-apply")).to_be_enabled()
        shot("features")
        page.locator("#works-apply").click()
        expect(page.locator("#works-status")).to_contain_text("사용 중")
        tools.bad_file=True
        tools.expire="2000-01-01T00:00:00Z"
        tools.location="https://else.example.test/approved/file"
        page.locator("#works-consent").check()
        page.locator("#works-test").click()
        expect(page.locator("#works-report")).to_contain_text("실패")
        expect(page.locator("#works-apply")).to_be_disabled()
        shot("partial")
    office_browser(lab,tmp_path,exercise)


@pytest.mark.skipif(not os.getenv("OFFICE_CHROME"),reason="requires local Chromium")
def test_desk(tools,lab,tmp_path):
    from playwright.sync_api import expect
    g=tools
    import subprocess
    from pathlib import Path
    from tests.galpi.test_website import HOST
    root=Path(__file__).resolve().parents[2]
    tool=next((p/"node_modules/.bin/esbuild" for p in (root,*root.parents)
               if (p/"node_modules/.bin/esbuild").is_file()),None)
    assert tool is not None
    sdk=root/".onedit/current/sdk/dist/index.js"
    subprocess.run([str(tool),"--bundle","--loader=tsx","--loader:.md=text","--format=esm","--jsx=automatic",
        "--alias:onedit-ai-host-sdk="+str(sdk),"--alias:onedit-live-sdk="+str(sdk),
        '--define:process.env.NODE_ENV="production"',
        '--define:import.meta.env={"BASE_URL":"/work/","PROD":true}',
        "--outfile="+str(tmp_path/"desk.js")],cwd=root,check=True,text=True,input="""import {createRoot} from 'react-dom/client';
import {WorksDesk,useWorksMenu} from './web/WorksDesk';
const client=window.client;
function Demo(){
 const menu=useWorksMenu(client);
 return menu&&<WorksDesk client={client} menu={menu} draft={{feature:"inbox"}} docs={[]} close={()=>{}} insert={()=>{}}/>;
}
createRoot(document.getElementById("app")).render(<Demo/>)
""")
    activate(g)
    def exercise(page,ui,shot):
        cfg=json.dumps(dict(apiRoot=LUNA,headers={"X-Galpi-Workspace":g.uid}))
        page.route(HOST+"/member-demo",lambda r:r.fulfill(content_type="text/html",body='<style>body{font:16px sans-serif}dialog{width:540px}button{border:none}</style><link rel="stylesheet" href="/desk.css"><meta charset="utf-8"><div id="notice"></div><div id="app"></div><script>window.client='+cfg+'</script><script type="module" src="/desk.js"></script>'))
        page.route(HOST+"/desk.js",lambda r:r.fulfill(content_type="text/javascript",body=tmp_path.joinpath('desk.js').read_text()))
        page.route(HOST+"/desk.css",lambda r:r.fulfill(content_type="text/css",body=tmp_path.joinpath("desk.css").read_text()))
        page.goto(HOST+"/member-demo")
        def click(text):
            page.get_by_role("button",name=text,exact=True).click()
        click("본인 권한으로 조회")
        click("본문 열기")
        expect(page.locator("pre")).to_contain_text("시험 원문")
        click("sample.txt 내용 분석")
        expect(page.get_by_text("[line 1] abc",exact=False)).to_be_visible()
        shot("inbox")
        with page.expect_download() as download:
            page.get_by_role("button",name="sample.txt 내려받기").click()
        assert download.value.path().read_bytes()==b"abc"
        page.locator(".works-desk select").first.select_option("send")
        page.get_by_label("구성원 이름 또는 주소").fill("김")
        click("받는 사람 검색")
        click("받는 사람 추가")
        page.get_by_label("제목",exact=True).fill("회의 결과")
        page.locator("textarea").fill("첨부 문서 확인 바랍니다.")
        page.locator('input[type=file]').set_input_files(dict(name="test.txt",mimeType="text/plain",buffer=b"abc"))
        click("실행 전 확인")
        expect(page.get_by_role("button",name="확인하고 발송")).to_be_visible()
        assert not g.sent
        expect(page.locator("article:visible")).to_contain_text("friend@example.test")
        expect(page.locator("article:visible")).to_contain_text("test.txt")
        shot("send")
        click("확인하고 발송")
        expect(page.locator('[role=status]')).to_contain_text("접수")
        assert len(g.sent)==1 and g.sent[0][1]["to"]=="friend@example.test"
        page.get_by_label("업무",exact=True).select_option("mail_search")
        page.get_by_label("메일 검색어").fill("회의")
        click("본인 권한으로 조회")
        expect(page.locator("article")).to_contain_text("검색")
        click("본문 열기")
        expect(page.locator("pre")).to_contain_text("시험 원문")
        page.get_by_label("업무",exact=True).select_option("posts")
        page.locator(".works-desk select").nth(1).select_option("공지")
        click("본인 권한으로 조회")
        click("본문 열기")
        expect(page.locator("pre")).to_have_text("공고 내용")
        click("첨부 목록 확인")
        expect(page.get_by_text("test.txt (3 B)",exact=True)).to_be_visible()
        click("test.txt 내용 분석")
        expect(page.get_by_text("[line 1] abc",exact=False)).to_be_visible()
        shot("posts")
        with page.expect_download() as download:
            click("test.txt 내려받기")
        assert download.value.path().read_bytes()==b"abc"
        click("게시글 파일 추가")
        page.locator('input[type=file]').set_input_files(dict(name="test.txt",mimeType="text/plain",buffer=b"abc"))
        click("실행 전 확인")
        click("확인하고 첨부")
        expect(page.locator('[role=status]')).to_contain_text("첨부")
        assert len(g.sent)==2
        page.get_by_label("업무",exact=True).select_option("calendar")
        click("본인 권한으로 조회")
        click("일정 삭제")
        click("실행 전 확인")
        expect(page.get_by_text("기존 일정 · 회의")).to_be_visible()
        shot("delete")
        click("확인하고 삭제")
        expect(page.locator('[role=status]')).to_contain_text("삭제")
        assert g.sent[-1][0]=="DELETE"
        page.get_by_label("업무",exact=True).select_option("inbox")
        click("본인 권한으로 조회")
        click("본문 열기")
        with page.expect_download() as download:
            click("large.txt 내려받기 (기한부)")
        assert download.value.path().read_bytes()==b"abc"
        click("원문 기반 답장")
        page.locator("textarea").fill("확인했습니다.")
        click("실행 전 확인")
        expect(page.locator("article:visible")).to_contain_text("시험 원문")
        shot("reply")
        assert len(g.sent)==3
    office_browser(lab,tmp_path,exercise)


def test_selective_activation_and_revoke(tools):
    g=tools
    g.draft["features"]=["mapping","inbox","send","board"]
    generation=activate(g)
    status=g.c.get(MAIL).json()["works"]
    assert status["connected"] and not status["sync"] and not status["dispatch"]
    assert set(g.c.get(PATH).json()["features"])=={"inbox","send","board"}
    def run(op,**kw):
        return g.c.post(PATH,json=dict(feature=op,generation=generation,
            data=dict(id=7,title="안내",body="초안",board="공지",to="friend@example.test"),**kw))
    before=len(g.requests)
    assert run("body",consent=True).status_code==403
    assert run("inbox",consent=False).status_code==403
    assert len(g.requests)==before
    proof=run("send",consent=True,phase="preview").json()["proof"]
    assert g.c.post(MAIL+"/works/disconnect").is_success
    assert run("send",phase="confirm",proof=proof,consent=True).status_code!=200
    board=run("board",phase="preview",consent=True).json()["proof"]
    post(g.c,"works.pause",revision=1)
    assert run("board",phase="confirm",proof=board,consent=True).status_code!=200
    assert not g.sent


def test_bad_mapping_is_not_applied(tools,monkeypatch):
    g=tools
    base=auth.request
    def invalid(p,url,**kwargs):
        if url.endswith("external-key-to-email"):
            return dict(results=[dict(externalKey="staff",email="x@outside.test")])
        return base(p,url,**kwargs)
    monkeypatch.setattr(auth,"request",invalid)
    result=post(g.c,"works.test",consent=True,**g.draft)
    assert not result["ok"] and not result["proof"]
    assert not post(g.c,"works.list")["enabled"]
    assert not g.sent and "outside.test" not in str(result)


def test_extended(tools):
    g=tools
    generation=activate(g)
    def run(op,data,status=200,**kw):
        r=g.c.post(PATH,json=dict(feature=op,data=data,generation=generation,consent=True,**kw))
        assert r.status_code==status,r.text
        return r.json()
    assert all(record[1]=="GET" for record in g.storage)
    g.storage.clear()
    detail=run("body",dict(id=7))
    assert "secret-file" not in str(detail)
    key=next(f["id"] for f in detail["files"] if f.get("timed"))
    assert run("big_download",dict(id=7,attachment=key))["data"]=="YWJj"
    assert "Authorization" not in g.storage[-1][-1] and "%26rl%3D1" in g.storage[-1][2]
    g.expire="2000-01-01T00:00:00Z"
    run("big_download",dict(id=7,attachment=key),422)
    g.expire="invalid"
    assert len(run("body",dict(id=7))["files"])==1
    post_file=dict(board="공지",id="9",attachment="F1")
    assert run("post_download",post_file)["data"]=="YWJj"
    assert g.storage[-1][-1]["Authorization"]=="Bearer mock"
    good=g.location
    for invalid in ["https://else.example.test/approved/file","https://files.example.test/approved/%2e%2e/other",
                    "http://files.example.test/approved/file","https://files.example.test/not-allowed/file"]:
        g.location=invalid
        run("post_download",post_file,422)
    assert len(g.storage)==2
    g.location=good
    file=dict(name="공고.txt",data="YWJj")
    for op,data in [("reply",dict(id=7,body="확인")),("forward",dict(id=7,to="test@example.test")),
                    ("post_upload",dict(id=9,board="공지",file=file)),
                    ("bot_file",dict(channel="관리",file=file)),
                    ("event_update",dict(id="meeting",title="변경",start="2027-01-01T13:00",end="2027-01-01T14:00")),
                    ("event_delete",dict(id="meeting"))]:
        g.sent.clear()
        g.storage.clear()
        proof=run(op,data,phase="preview")["proof"]
        assert not g.sent and not g.storage
        if op=="event_delete":
            g.event["summary"]="변경됨"
            run(op,data,409,phase="confirm",proof=proof)
            g.event["summary"]="회의"
        if "file" in data:
            run(op,dict(data,file=dict(file,data="ZGVm")),409,phase="confirm",proof=proof)
        assert not g.sent
        run(op,data,phase="confirm",proof=proof)
        run(op,data,409,phase="confirm",proof=proof)
        assert len(g.sent)==(2 if op=="bot_file" else 1)
        if "file" in data:
            assert len(g.storage)==1 and b'FileData' in g.storage[0][3] and b'abc' in g.storage[0][3]
        if op=="bot_file":
            assert g.sent[-1][1]["content"]==dict(type="file",fileId="file-1")
        if op=="event_update":
            assert "organizer" not in g.sent[0][1]["eventComponents"][0]
        if op.startswith("event"):
            assert g.sent[0][0]==("PUT" if op=="event_update" else "DELETE")
        if op in ("reply","forward"):
            assert "시험 원문" in g.sent[0][1]["body"]
    run("reply",dict(id=7,body="ok",to="foreign@example.test"),422,phase="preview")
    g.sent.clear()
    g.storage.clear()
    g.location="https://else.example.test/approved/file"
    upload=dict(channel="관리",file=file)
    proof=run("bot_file",upload,phase="preview")["proof"]
    assert run("bot_file",upload,phase="confirm",proof=proof)["state"]=="결과 확인 필요"
    assert not g.storage and len(g.sent)==1 and g.sent[0][0].endswith("/attachments")
    run("bot_file",upload,409,phase="confirm",proof=proof)
    g.event["organizer"]["email"]="other@example.test"
    run("event_delete",dict(id="meeting"),422,phase="preview")
    g.event["organizer"]["email"]="member@example.test"
    g.event["recurrence"]=["RRULE:FREQ=DAILY"]
    run("event_delete",dict(id="meeting"),422,phase="preview")
    del g.event["recurrence"]
    g.event["attendees"]=[{"email":"other@example.test"}]
    run("event_delete",dict(id="meeting"),422,phase="preview")


def test_transport_verbs(monkeypatch):
    from galpi import works_government as gov
    config=object.__new__(gov.Government)
    calls=[]
    class Wire:
        def request(self,*args):
            calls.append(args)
        def getresponse(self):
            return self
        def read(self,n):
            return b'{"fileId":"f"}'
        def getheader(self,k):
            assert k=="Location"
            return "https://files.example.test/approved/file"
        def close(self):
            pass
    w=Wire()
    monkeypatch.setattr(gov,"connection",lambda *_:w)
    def request(status,**options):
        w.status=status
        return auth.request(config,"https://api.example.test/test",token="mock",**options)
    assert request(201,payload={},expect_json=True,statuses=(201,))=={"fileId":"f"}
    assert request(302,location=True)["location"].endswith("/approved/file")
    with pytest.raises(auth.Interrupted):
        request(307,location=True)
    request(200,method="PUT",payload={"id":"meeting"})
    request(204,method="DELETE",params={"sendNotification":"false"},statuses=(204,))
    assert [row[0] for row in calls]==["POST","GET","GET","PUT","DELETE"]
    assert calls[-1][1]=="/test?sendNotification=false"


def test_bot_rechecks_room_after_token(tools,monkeypatch):
    g=tools
    generation=activate(g)
    path=JOBS+"/"+create(g.c)["id"]+"/dispatch"
    row=next(r for r in g.c.get(path+"?mode=bot").json()["rows"] if not r["reason"])
    token=api.token
    issued=False
    def issue(*args,**kwargs):
        nonlocal issued
        value=token(*args,**kwargs)
        issued=True
        return value
    changed=collection.changed
    async def observe(panel,current,submitted,watch=False):
        if issued:
            return True,""
        return await changed(panel,current,submitted,watch)
    monkeypatch.setattr(api,"token",issue)
    monkeypatch.setattr(collection,"changed",observe)
    result=g.c.post(path,json=dict(mode="bot",keys=[row["key"]],generation=generation))
    assert issued and result.json()[row["key"]]=="skipped" and not g.sent


@pytest.mark.skipif(not os.getenv("OFFICE_CHROME"),reason="requires local Chromium")
def test_metrics_browser(tools,lab,tmp_path):
    from playwright.sync_api import expect
    g=tools
    generation=activate(g)
    for attachment,status in [("2",200),("999",422)]:
        reply=g.c.post(PATH,json=dict(feature="download",generation=generation,consent=True,
                        analyze=True,data=dict(id="7",attachment=attachment)))
        assert reply.status_code==status
    def exercise(page,ui,shot):
        page.locator("#connector-metrics summary").click()
        rows=page.locator("#metric-rows")
        expect(rows).to_contain_text("50.0%")
        expect(rows).to_contain_text("ms")
        expect(rows).not_to_contain_text("sample.txt")
        shot("metrics")
    office_browser(lab,tmp_path,exercise)
