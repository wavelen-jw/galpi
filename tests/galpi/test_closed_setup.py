"""Closed installation and operator flows using only disposable PG and a loopback fixture."""
import json
import os
from pathlib import Path
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from starlette.exceptions import HTTPException

import pytest
from fastapi.testclient import TestClient

from galpi import closed_dashboard as wizard, closed_models, standalone
from scripts.galpi_eval_store import provision
from galpi.onedit.assets import Config
from tests.galpi.test_accounts import register, SECOND, REGISTER
from tests.galpi.test_website import HOST, FRAME, STAMP, _thread
from tests.core.test_app import send

URL = wizard.URL


@pytest.fixture
def lab(tmp_path,monkeypatch):
    from galpi.closed_env import _CONFLICTS
    for key in (*_CONFLICTS, "GALPI_WEB_SEARCH_URL", "GALPI_CONNECTORS_FILE","GALPI_CLOSED_MODELS_FILE",
                "GALPI_INSTITUTION_FILE", "GALPI_OPS_ADMINS", "GALPI_ACCOUNT_DELIVERY"):
        monkeypatch.delenv(key,raising=False)
    for name, value in dict(GALPI_CONNECTORS_MODE="closed",GALPI_CLOSED_MODE="1",GALPI_OPS="1",
                            GALPI_ONEDIT_HOST_ORIGIN=HOST,GALPI_ONEDIT_EDITOR_ORIGIN=FRAME,
                            CHATNEXT_EMBEDDING="lexical",GALPI_HOME=str(tmp_path/"data")).items():
        monkeypatch.setenv(name,value)
    for key in ("CHATNEXT_PREVIEW_EXAMPLES","CHATNEXT_PREVIEW_ARCHIVE","CHATNEXT_ARCHIVE_ACCESS_FILE",
                "CHATNEXT_DATA","GALPI_PREVIEW_DIR","GALPI_WORK_DATA"):
        monkeypatch.setenv(key,"")
    if dist := os.getenv("GALPI_CLOSED_TEST_DIST"):
        monkeypatch.chdir(Path(dist).parent)
    else:
        monkeypatch.chdir(tmp_path)
        (tmp_path/"dist").mkdir()
        (tmp_path/"dist/index.html").write_text("login")
        monkeypatch.setattr(Config,"assets",lambda self:(STAMP,{"/ai/editor/":b"editor"}))
    codes = standalone.initialize()
    provision(tmp_path/"data"/"work")
    provision(tmp_path/"data"/"preview", private=True)
    def create():
        site = standalone.create_site()
        client = TestClient(site,base_url=HOST,headers={"Origin":HOST})
        client.web,client.invite = site,codes["invite"]
        return client
    return create


@pytest.fixture
def gate(lab,tmp_path,monkeypatch):
    requests = []
    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body)
            assert self.path == "/v1/chat/completions"
            if body["model"] == "broken":
                self.send_error(503,"SENSITIVE-UPSTREAM")
                return
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.end_headers()
            for finish,delta in [(None, {"role":"assistant","content":"OK"}),("stop",{})]:
                chunk = dict(id="synthetic",object="chat.completion.chunk",created=1000,model=body["model"],
                             choices=[dict(index=0,delta=delta,finish_reason=finish)])
                self.wfile.write(("data: "+json.dumps(chunk)+"\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        def log_message(self,*args): pass
    gate = ThreadingHTTPServer(("127.0.0.1",0),Gateway)
    profile = tmp_path/"models.json"
    profile.write_text(json.dumps([dict(id="internal_"+str(i),name=title,model=model,protocol="chat",
                                  url=f"http://127.0.0.1:{gate.server_port}/v1",revision="v1")
                                  for i,(title,model) in enumerate([("기관 문서 AI","approved"),("시험 후보","broken")],1)]))
    monkeypatch.setenv("GALPI_CLOSED_MODELS_FILE",str(profile))
    t = threading.Thread(target=gate.serve_forever,daemon=True)
    t.start()
    try:
        yield requests
    finally:
        gate.shutdown()
        gate.server_close()
        t.join()


def operator(lab, monkeypatch):
    client=lab()
    register(client)
    monkeypatch.setenv("GALPI_OPS_ADMINS",client.headers["X-Galpi-Workspace"])
    return client


def fields(client,step,action="confirm",slot=""):
    data=wizard.snapshot(client.web)
    fields=dict(revision=data["revision"], install=data["install"], step=str(step), action=action, slot=slot)
    if action=="confirm":
        fields.update({f"check{i}":"yes" for i,_ in enumerate(wizard.CHECKS[step])})
    return fields


def apply(client,*args,expected=200):
    r=client.post(URL,data=fields(client,*args))
    assert r.status_code==expected, (r.status_code,r.text[-340:])
    return r


def test_no_keys_closed_setup(lab,monkeypatch):
    c=lab()
    assert c.get(URL).status_code==403
    register(c)
    assert c.get(URL).status_code==403
    monkeypatch.setenv("GALPI_OPS_ADMINS",c.headers["X-Galpi-Workspace"])
    assert "폐쇄망 설정 마법사" in c.get("/work/ops").text
    assert c.get("/work/session").json()["models"]==["offline"]
    assert c.get(URL).status_code==200
    assert "이전" in c.get(URL+"?download=manual").text
    form=fields(c,1)
    assert c.post(URL,data=form,headers={"origin":FRAME}).status_code==403
    assert c.post(URL,data={**form,"address":"https://public.invalid"}).status_code==400
    apply(c,5,expected=409)
    apply(c,1)
    assert c.post(URL,data=form).status_code==409
    apply(c,2,"pause")
    other=lab()
    assert other.post(REGISTER,json=dict(email=SECOND,name="시험",code=c.invite)).json()["detail"]=="registration_paused"
    assert c.get("/work/session").json()["workspace"]
    apply(c,2,"resume")
    register(other,SECOND)
    assert other.get(URL+"?download=report").status_code==403
    apply(c,2)
    assert "등록된 내부 모델이 없습니다" in c.get(URL).text
    for step in (3,4,5): apply(c,step)
    assert "5 / 5단계 완료" in c.get(URL).text
    assert "[확인] 개통 확인" in c.get(URL+"?download=report").text
    path=_thread(c,"/work/offline/api")
    assert c.get(path).is_success
    for target in (path+"/send","/work/offline/api/chats/new/once/send","/work/offline/api/plugins/run",
                   "/work/offline/api/skill-studio/run"):
        assert c.post(target,json={}).status_code==403
    reopened=lab()
    reopened.cookies.update(c.cookies)
    assert "5 / 5단계 완료" in reopened.get(URL).text


def test_loopback_activation_and_revocation(lab,gate,monkeypatch):
    c=operator(lab,monkeypatch)
    old=lab()
    register(old,SECOND)
    with c.web.db() as db:
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                   ("work.models."+old.headers["X-Galpi-Workspace"],"solar"))
    assert c.get("/work/session").json()["models"]==["offline"]
    one,two="internal_1","internal_2"
    apply(c,3,"enable",one,expected=409)
    apply(c,3,"probe",one)
    assert len(gate)==1 and gate[0]["messages"][-1]["content"]=="Reply with OK"
    assert c.get("/work/session").json()["models"]==["offline"]
    apply(c,3,"enable",one)
    assert c.get("/work/session").json()["models"]==[one]
    assert old.get("/work/session").json()["models"]==["offline"]
    assert old.post("/work/internal_1/api/chats/new/send",json={}).status_code==403
    assert old.get("/work/internal_1/api/me").json()["commonModels"]==["offline"]
    failure=apply(c,3,"probe",two,expected=422)
    assert "SENSITIVE-UPSTREAM" not in failure.text and "기존 운영 방식은 유지" in failure.text
    apply(c,3,"enable",two,expected=409)
    reopened=lab()
    reopened.cookies.update(c.cookies)
    assert reopened.get("/work/session").json()["models"]==[one]
    path=_thread(c,"/work/internal_1/api")
    send(c,path,"응답 시험",model=one)
    assert any("응답 시험" in str(m) for m in gate[-1]["messages"])
    apply(c,3,"disable")
    assert reopened.get("/work/session").json()["models"]==["offline"]
    assert c.get(path.replace(one,"offline")).is_success
    assert not c.post(path+"/send",json={}).is_success
    with pytest.raises(HTTPException,match="model_unavailable"):
        reopened.web.models.allowed[one].check()


@pytest.mark.parametrize("url",["http://example.invalid/v1","http://127.0.0.1:99/v1?secret=x",
                                "http://alice@127.0.0.1:1234/v1","https://127.0.0.1:9999/v1"])
def test_reject_non_gateway(lab,tmp_path,monkeypatch,url):
    profile=tmp_path/"unsafe.json"
    profile.write_text(json.dumps([dict(id="internal_1",name="내부",model="safe",protocol="chat",url=url,revision="1")]))
    monkeypatch.setenv("GALPI_CLOSED_MODELS_FILE",str(profile))
    with pytest.raises(ValueError,match="invalid_GALPI_CLOSED_MODELS_FILE"):
        closed_models.bindings()


def test_restored_settings_require_a_fresh_probe(lab,gate,monkeypatch,tmp_path):
    from tests.galpi.test_pg_backup import restored_store
    c=operator(lab,monkeypatch)
    apply(c,1)
    apply(c,2,"pause")
    apply(c,3,"probe","internal_1")
    apply(c,3,"enable","internal_1")
    apply(c,3,"probe","internal_1")
    with restored_store(tmp_path/"data"/"work",tmp_path,monkeypatch) as store, store.db() as db:
        data=closed_models.state(db)
        assert not data["done"] and not data["active"] and not data["tests"]
        assert data["history"] and not data["signup"]


def test_probe_is_short_lived_and_personal(lab,gate,monkeypatch):
    first=operator(lab,monkeypatch)
    second=lab()
    register(second,SECOND)
    operators=[c.headers["X-Galpi-Workspace"] for c in (first,second)]
    monkeypatch.setenv("GALPI_OPS_ADMINS",",".join(operators))
    apply(first,3,"probe","internal_1")
    apply(second,3,"enable","internal_1",expected=409)
    record=wizard.snapshot(first.web)["tests"]["internal_1"]
    from types import SimpleNamespace
    monkeypatch.setattr(wizard,"time",SimpleNamespace(time=lambda:record["time"]+600))
    apply(first,3,"enable","internal_1",expected=409)
    assert not wizard.snapshot(first.web)["active"]
    assert len(gate)==1


@pytest.mark.skipif(not os.getenv("GALPI_CLOSED_TEST_DIST"), reason="local Vite build required")
def test_operator_chrome(lab,gate,monkeypatch,tmp_path):
    from io import BytesIO
    from zipfile import ZipFile
    from xml.etree import ElementTree
    from playwright.sync_api import sync_playwright, expect

    c=operator(lab,monkeypatch)
    evidence=Path(os.getenv("GALPI_CLOSED_EVIDENCE",str(tmp_path)))
    issues,external,attempts=[],[],[]
    saved_text=[]
    def serve(route):
        request=route.request
        url=urlsplit(request.url)
        if url.netloc not in (urlsplit(HOST).netloc,urlsplit(FRAME).netloc):
            external.append(url.netloc)
            route.abort()
            return
        if url.path.endswith("/send"):
            attempts.append(url.path)
        headers={k:v for k,v in request.all_headers().items()
                 if k not in ("host","content-length","accept-encoding")}
        c.cookies.clear()
        res=c.request(request.method,request.url,headers=headers,content=request.post_data_buffer,follow_redirects=False)
        if url.path.endswith("/onedit/save") and res.status_code == 200:
            with ZipFile(BytesIO(request.post_data_buffer)) as hwpx:
                section=ElementTree.fromstring(hwpx.read("Contents/section0.xml"))
                saved_text.append("".join(section.itertext()))
        response_headers={k:v for k,v in res.headers.items() if k not in
                          ("content-length","transfer-encoding","content-encoding")}
        if "set-cookie" in response_headers:
            response_headers["set-cookie"]="\n".join(res.headers.get_list("set-cookie"))
        route.fulfill(status=res.status_code,headers=response_headers,body=res.content)

    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ["CHROME_BIN"],headless=True,
                                   args=["--disable-background-networking","--disable-dev-shm-usage"])
        ctx=browser.new_context(viewport={"width":1360,"height":900})
        ctx.add_cookies([dict(name=k,value=v,url=HOST,secure=True,httpOnly=True,sameSite="Strict")
                         for k,v in c.cookies.items()])
        ctx.route("**/*",serve)
        page=ctx.new_page()
        page.set_default_timeout(8500)
        page.on("pageerror",lambda error:issues.append(str(error)[:90]))
        def photo(filename):
            page.screenshot(path=evidence/(filename+".png"),full_page=True)
        def click(text):
            page.get_by_role("button",name=text,exact=True).click()
        def confirm():
            n=int(page.locator("progress").get_attribute("value"))
            for box in page.get_by_role("checkbox").all():
                box.check()
            page.locator(".confirm button").click()
            expect(page.locator("progress")).to_have_attribute("value",str(n+1))
        try:
            page.goto(HOST+"/")
            expect(page.get_by_placeholder("질문을 미리 작성할 수 있습니다")).to_be_visible()
            page.get_by_placeholder("질문을 미리 작성할 수 있습니다").fill("임시 질문")
            page.keyboard.press("Enter")
            page.wait_for_timeout(300)
            assert not attempts and not gate
            photo("documents")
            click("온편집 열기")
            pane=page.locator(".onedit-pane")
            frame=page.frame_locator('iframe[title="온편집"]')
            def type_document(text):
                first=frame.locator("#pages .page").first
                expect(first).to_be_visible(timeout=22000)
                first.click(position={"x":150,"y":150})
                page.keyboard.type(text,delay=45)
            type_document("CLOSED-A")
            save=pane.get_by_role("button",name="저장",exact=True)
            expect(save).to_be_enabled(timeout=12000)
            save.click()
            dialog=page.get_by_role("dialog",name="문서 저장",exact=True)
            dialog.get_by_label("파일명").fill("망 전환 점검")
            dialog.get_by_role("button",name="저장",exact=True).click()
            expect(pane.locator(".save-summary")).to_contain_text("v1 저장됨",timeout=22000)
            photo("document-saved")
            assert len(saved_text)==1 and "CLOSED-A" in saved_text[0]
            page.goto(HOST+"/work/ops")
            page.get_by_role("link",name="폐쇄망 설정 마법사").click()
            expect(page.locator("progress")).to_have_attribute("value","0")
            photo("wizard-install")
            confirm()
            click("신규 가입 일시 중지")
            click("기존 가입 조건으로 재개")
            expect(page.get_by_role("button",name="신규 가입 일시 중지")).to_be_visible()
            confirm()
            page.goto(HOST+URL)
            expect(page.locator("progress")).to_have_attribute("value","2")
            page.locator("form.probe button").first.click()
            expect(page.get_by_text("시험 통과",exact=True)).to_be_visible()
            photo("wizard-ai")
            click("이 모델 적용")
            expect(page.get_by_role("button",name="AI 사용 중지 · 문서 전용으로 전환")).to_be_visible()
            page.locator("form.probe button").last.click()
            expect(page.get_by_role("alert")).to_contain_text("기존 운영 방식은 유지")
            photo("wizard-failure")
            page.set_viewport_size({"width":390,"height":840})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            photo("wizard-mobile")
            page.set_viewport_size({"width":1360,"height":900})
            confirm()
            confirm()
            confirm()
            expect(page.locator("progress")).to_have_attribute("value","5")
            photo("wizard-done")
            with page.expect_download() as result:
                page.get_by_role("link",name="점검 결과 내려받기").click()
            assert "[확인] 개통 확인" in result.value.path().read_text()
            page.goto(HOST+"/")
            expect(page.get_by_text("기관 문서 AI",exact=True).first).to_be_visible()
            photo("internal")
            # AI is turned off in a second tab while the first is editing a new document.
            click("온편집 열기")
            type_document("CLOSED-B")
            expect(save).to_be_enabled(timeout=12000)
            other=ctx.new_page()
            other.goto(HOST+URL+"?step=3")
            other.get_by_role("button",name="AI 사용 중지 · 문서 전용으로 전환").click()
            expect(other.locator("progress")).to_have_attribute("value","2")
            other.close()
            page.bring_to_front()
            save.click()
            dialog.get_by_label("파일명").fill("전환 중 작성 문서")
            dialog.get_by_role("button",name="저장",exact=True).click()
            expect(pane.locator(".save-summary")).to_contain_text("v1 저장됨",timeout=22000)
            photo("switch-during-save")
            assert len(saved_text)==2 and "CLOSED-B" in saved_text[1]
            assert not external and not issues and len(gate)==2
        except Exception:
            photo("unexpected")
            raise
        finally:
            browser.close()


def test_intranet_otp_and_access_policy(lab,gate,monkeypatch):
    from tests.galpi.test_email_login import verify,BASE,EMAIL
    from galpi.account_mail import MailDelivery
    from types import SimpleNamespace
    sent={}
    monkeypatch.setenv("GALPI_ACCOUNT_DELIVERY","smtp-otp")
    monkeypatch.setenv("GALPI_SMTP_HOST","smtp.issuer.internal")
    monkeypatch.setenv("GALPI_SMTP_FROM","auth@issuer.internal")
    monkeypatch.setattr(MailDelivery,"notify",lambda self,email,code=None:sent.update({email:code}))
    a,b=lab(),lab()
    args=verify(a,EMAIL,SimpleNamespace(sent=sent))
    assert a.post(BASE+"complete",json=dict(args,name="가상",code=a.invite,remember=True)).is_success
    uid=a.get("/work/session").json()["workspace"]
    monkeypatch.setenv("GALPI_OPS_ADMINS",uid)
    assert a.get("/work/session").json()["manageAccounts"]
    a.headers["X-Galpi-Workspace"]=uid
    def manage(action,**kw):
        return a.post(BASE+"manage",json=dict(action=action,**kw))
    with a.web.db() as db:
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)", ("work.models."+uid,"solar"))
    assert manage("members").json()["members"][0]["models"]==[]
    assert manage("models",id=uid,models=["internal_1","internal_2"]).is_success
    assert manage("members").json()["members"][0]["models"]==["internal_1","internal_2"]
    assert a.get("/work/session").json()["models"]==["offline"]
    apply(a,3,"probe","internal_1")
    apply(a,3,"enable","internal_1")
    assert a.get("/work/session").json()["models"]==["internal_1"]
    assert manage("members").json()["members"][0]["models"]==["internal_1","internal_2"]
    assert manage("models",id=uid,models=[]).is_success
    assert a.get("/work/session").json()["models"]==["offline"]
    with a.web.db() as db:
        assert db.execute("SELECT value FROM settings WHERE name=?",("work.models."+uid,)).fetchone()[0]=="solar"
    pending=verify(b,SECOND,SimpleNamespace(sent=sent))
    apply(a,2,"pause")
    unknown="missing@issuer.internal"
    assert b.post(BASE+"send-code",json=dict(email=unknown)).is_success
    assert unknown not in sent
    assert b.post(BASE+"complete",json=dict(pending,name="가상",code=b.invite)).json()["detail"]=="registration_paused"
    assert a.get("/work/session").json()["workspace"]==uid
    monkeypatch.setenv("GALPI_ACCOUNT_DELIVERY","screen")
    with pytest.raises(ValueError,match="email_login"):
        lab()
