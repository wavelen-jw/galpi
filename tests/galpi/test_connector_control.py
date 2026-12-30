"""Closed administration with mock routes and disposable users only."""
import json
import os
from pathlib import Path

import httpx
import pytest

from galpi.connectors import Registry
from galpi.clovanote_source import routes
from tests.galpi.test_clovanote_connector import (notes_lab, browsers, settings, site, AUDIENCE,
                                                   connect, stages, say, _thread)
from tests.galpi.test_connector_admin import FIRST, PAGE, post
from tests.galpi.test_connector_use import user

URL = "https://archive.internal/records"
NOTES = routes(AUDIENCE)["list"]


@pytest.fixture
def lab(notes_lab, tmp_path):
    member, portal, model = notes_lab
    c = member()
    path = tmp_path / "connectors.json"
    config = json.loads(path.read_text())
    config["connectors"] = []
    config["routes"].append(dict(endpoint=URL, ip="10.246.144.12"))
    config["admin_profiles"] = [
        dict(ref="meeting", org=portal.issuer, kind="clovanote", endpoint=NOTES, oauth="records"),
        dict(ref="archive", org=portal.issuer, kind="get", endpoint=URL, auth="bearer", secret_file="private.token"),
        dict(ref="other", org="another institution", kind="get", endpoint=URL)]
    path.write_text(json.dumps(config))
    calls = []
    def handler(req):
        calls.append((req.method,req.url.path))
        if req.url.host == "archive.internal":
            assert req.headers["Authorization"] == "Bearer "+FIRST
            if portal.status == 503:
                return httpx.Response(503, text=FIRST)
            return httpx.Response(200,json=[dict(title="기록물",body="공개 목록")])
        if req.method == "OPTIONS":
            assert not req.headers.get("authorization") and "cookie" not in req.headers
            return httpx.Response(204 if portal.status==200 else portal.status)
        return portal.notes(req)

    def restart():
        reg = c.web.connectors = Registry(c.web)
        reg.provider.transport = lambda url: httpx.MockTransport(portal.handle)
        reg.transport = lambda url: httpx.MockTransport(handler)
        return reg
    restart()
    def draft(ref="meeting"):
        return dict(name="시범 노트" if ref=="meeting" else "기관 기록",org=portal.issuer,profile=ref,
                    endpoint=NOTES if ref=="meeting" else URL,models=["luna"],users=[],search_tool="",
                    search_param="" if ref=="meeting" else "q",workspaceId="org-A" if ref=="meeting" else "")
    return c,member,portal,model,calls,restart,draft


def apply(c, config, old=None):
    proof = post(c,"office.test",old,config=config,query="시험")
    assert proof["ok"],proof
    return post(c,"office.apply",old,config=config,proof=proof["proof"])


def test_member_consent_required(lab):
    c, member, portal, model, calls, restart, draft = lab
    assert len(post(c,"office.list")["profiles"]) == 2
    active = apply(c,draft())
    assert not portal.calls and calls == [("OPTIONS",httpx.URL(NOTES).path)]
    assert not post(c,"office.list")["items"][0]["verified"]
    user(c,"search",active,query="",status=403)
    assert not portal.calls
    item=connect(c)
    chosen=stages(c,item)[2]
    assert post(c,"office.list")["items"][0]["verified"]
    say(c,_thread(c),"luna","회의 내용",connectors=[chosen["token"]])
    assert "김진행" in str(model.inputs)
    paused = post(c,"office.pause",active)
    assert not user(c,"list")["items"]
    assert not post(c,"office.list")["items"][0]["verified"]
    new = apply(c,draft(),paused)
    user(c,"search",new,query="",status=403)
    assert not user(c,"list",tokens=[chosen["token"]])["valid"]


def test_proof_and_failure(lab):
    c, member, portal, model, calls, restart, draft = lab
    raw = draft("archive")
    proof=post(c,"office.test",config=raw,query="시험")["proof"]
    post(c,"office.apply",config=dict(raw,name="변조"),proof=proof,status=409)
    active=post(c,"office.apply",config=raw,proof=proof)
    post(c,"office.apply",config=raw,proof=proof,status=409)
    assert user(c,"search",active,query="책")["records"][0]["body"]=="공개 목록"
    old=post(c,"office.list")["items"]
    portal.status=503
    assert not post(c,"office.test",active,config=dict(raw,name="수정"),query="시험")["ok"]
    assert post(c,"office.list")["items"]==old
    portal.status=200
    assert restart().configuration.admin_profiles
    assert user(c,"search",active,query="책")["records"]
    updated=apply(c,dict(raw,name="변경"),active)
    post(c,"office.pause",active,status=409)
    post(c,"enable",updated,status=403)
    post(c,"save",config=dict(raw,**updated),status=403)
    with c.web.db() as db:
        for table in ("galpi_connectors","galpi_connector_results","galpi_market_events"):
            rows=str(db.execute("SELECT * FROM "+table).fetchall())
            assert FIRST not in rows and "private.token" not in rows
    events=post(c,"office.list")["audit"]
    assert {"기관 연결 시험 실패","기관 연결 적용","기관 연결 적용 거부"} <= {e["action"] for e in events}


def test_boundaries(lab):
    c, member, portal, model, calls, restart, draft = lab
    b=member("other")
    post(b,"office.list",status=403)
    post(b,"office.test",config=draft(),status=403)
    uid=b.headers["X-Galpi-Workspace"]
    c.web.connectors.organizations[uid]="another institution"
    for patch in [dict(org="another institution"),dict(users=[uid]),dict(profile="other"),
                  dict(endpoint="https://other.internal"),dict(endpoint=URL)]:
        post(c,"office.test",config=dict(draft(),**patch),status=403)
    post(c,"office.test",config=dict(draft(),secret=FIRST),status=400)
    post(c,"office.test",config=dict(draft(),workspaceId="../other"),status=400)
    post(c,"save",config=dict(kind="get",name="우회",endpoint=URL,models=["luna"],audience="all"),status=403)
    assert not calls and not portal.calls
    portal.status=503
    assert not post(c,"office.test",config=draft())["ok"]
    assert not portal.calls
    portal.status=200
    active=apply(c,draft())
    assert not user(b,"list")["items"]
    user(b,"search",active,query="",status=403)


@pytest.mark.skipif(not os.getenv("OFFICE_CHROME"),reason="requires local Chromium")
def test_office_browser(lab,tmp_path):
    office_browser(lab, tmp_path)


def office_browser(lab, tmp_path, exercise=None):
    from playwright.sync_api import sync_playwright,expect
    from tests.galpi.test_website import HOST
    client, member, portal, model, calls, restart, draft = lab
    evidence = Path(os.environ["OFFICE_SHOTS"]) if os.getenv("OFFICE_SHOTS") else tmp_path
    issues=[]
    def serve(route):
        r=route.request
        if not r.url.startswith(HOST+"/"):
            issues.append("external")
            return route.abort()
        if "PRIVATE KEY" in (r.post_data or ""):
            issues.append("private key upload")
            return route.abort()
        client.cookies.clear()
        headers={k:v for k,v in r.all_headers().items() if k not in ("host","content-length","accept-encoding")}
        res=client.request(r.method,r.url,headers=headers,content=r.post_data_buffer,follow_redirects=False)
        rh={k:v for k,v in res.headers.items() if k not in ("transfer-encoding","content-length","content-encoding")}
        if "set-cookie" in rh:
            rh["set-cookie"]="\n".join(res.headers.get_list("set-cookie"))
        if FIRST in res.text or "private.token" in res.text:
            issues.append("credential")
        route.fulfill(status=res.status_code,headers=rh,body=res.content)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=os.environ["OFFICE_CHROME"],headless=True,
            args=["--disable-dev-shm-usage","--disable-background-networking"])
        context=browser.new_context(viewport={"width":1340,"height":1040},service_workers="block")
        context.add_cookies([dict(url=HOST,name=k,value=v,secure=True) for k,v in client.cookies.items()])
        context.route("**/*",serve)
        page=context.new_page()
        page.on("pageerror",lambda e:issues.append(e.message[:90]))
        page.on("dialog", lambda d:d.accept())
        page.set_default_timeout(5000)
        expect.set_options(timeout=5000)
        def ui(key):
            return page.locator("#office-"+key)
        def shot(key):
            page.screenshot(path=evidence/(key+".png"),full_page=True)
        try:
            page.goto(HOST+PAGE)
            expect(ui("org")).to_have_value(portal.issuer)
            if exercise:
                exercise(page, ui, shot)
                assert not issues,issues
                return
            for kind, name in [("clovanote","회의 녹취록"),("get","기관 기록물")]:
                if kind=="get":
                    ui("new").click()
                    ui("kind").select_option(kind)
                ui("name").fill(name)
                if kind=="clovanote":
                    ui("work").fill("org-A")
                ui("models").locator('input[value="luna"]').check()
                portal.status=503
                ui("test").click()
                expect(ui("report")).to_contain_text("실패")
                expect(ui("apply")).to_be_disabled()
                shot(kind+"-failed")
                portal.status=200
                ui("test").click()
                expect(ui("apply")).to_be_enabled()
                shot(kind+"-tested")
                ui("name").fill(name+" 수정")
                expect(ui("apply")).to_be_disabled()
                ui("name").fill(name)
                ui("test").click()
                ui("apply").click()
                expect(ui("title")).to_contain_text(name+" · 1판")
                if kind=="clovanote":
                    assert not portal.calls
                    expect(ui("verified")).to_contain_text("조회 대기")
                    account=member()
                    item=connect(account)
                    user(account,"search",item,query="")
                    page.reload()
                    expect(ui("verified")).to_contain_text("조회 성공")
                shot(kind+"-active")
                ui("name").fill(name+" 변경")
                portal.status=503
                ui("test").click()
                expect(ui("report")).to_contain_text("실패")
                expect(ui("state")).to_have_text("활성")
                shot(kind+"-retained")
                portal.status=200
                ui("test").click()
                ui("apply").click()
                expect(ui("title")).to_contain_text("변경 · 2판")
                ui("pause").click()
                expect(ui("state")).to_have_text("중지")
                ui("test").click()
                ui("apply").click()
                expect(ui("title")).to_contain_text("4판")
            page.set_viewport_size({"width":390,"height":840})
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            shot("mobile")
            assert not issues,issues
        except Exception:
            shot("debug")
            print(issues,page.locator("#notice").inner_text())
            raise
        finally:
            browser.close()


def test_approved_mcp_search_and_expired_proof(lab, tmp_path, monkeypatch):
    from galpi import connector_control
    c, _, portal, _, _, restart, draft = lab
    path = tmp_path / "connectors.json"
    config = json.loads(path.read_text())
    url = "https://catalog.internal/mcp"
    config["routes"].append(dict(endpoint=url, ip="10.246.144.13"))
    config["admin_profiles"].append(dict(ref="catalog", org=portal.issuer,
                                          kind="mcp", endpoint=url, tools=["catalog_search"]))
    path.write_text(json.dumps(config))
    reg = restart()
    seen = []

    def remote(req):
        assert str(req.url) == url
        rpc = json.loads(req.content)
        if rpc["method"] == "notifications/initialized":
            return httpx.Response(202)
        if rpc["method"] == "initialize":
            result = dict(protocolVersion="2025-03-26", capabilities={})
        else:
            assert rpc["method"] == "tools/call"
            assert rpc["params"]["name"] == "catalog_search"
            seen.append(rpc["params"]["arguments"])
            result = dict(content=[dict(type="text", text="내부 합성 자료")])
        return httpx.Response(200, json=dict(jsonrpc="2.0", id=rpc["id"], result=result))

    reg.transport = lambda address: httpx.MockTransport(remote)
    raw = dict(draft("archive"), profile="catalog", endpoint=url,
               search_tool="catalog_search", search_param="phrase")
    post(c, "office.test", config=dict(raw, search_tool="unknown"), query="시험", status=400)
    assert not seen
    trial = post(c, "office.test", config=raw, query="시험")
    assert trial["ok"] and "내부 합성 자료" not in str(trial)
    with monkeypatch.context() as patch:
        patch.setattr(connector_control, "now", lambda: trial["expires"] + 1)
        post(c, "office.apply", config=raw, proof=trial["proof"], status=409)
    assert not post(c, "office.list")["items"]
    active = apply(c, raw)
    assert user(c, "search", active, query="행사")["records"][0]["body"] == "내부 합성 자료"
    assert seen == [{"phrase": word} for word in ("시험", "시험", "행사")]


def test_trial_invalidated_after_rotation_and_expiry(lab, tmp_path):
    c, _, portal, _, _, restart, draft = lab
    raw = draft("archive")
    trial = post(c, "office.test", config=raw, query="기관")
    with c.web.db() as db:
        db.execute("UPDATE galpi_connector_results SET expires=0 WHERE token=?", (trial["proof"],))
    post(c, "office.apply", config=raw, proof=trial["proof"], status=409)
    proof = post(c, "office.test", config=raw, query="기관")["proof"]
    portal.status = 503
    assert not post(c, "office.test", config=raw, query="기관")["ok"]
    post(c, "office.apply", config=raw, proof=proof, status=409)
    portal.status = 200
    test = post(c, "office.test", config=raw, query="기관")
    (tmp_path / "private.token").write_text("rotated-synthetic-value\n")
    restart()
    post(c, "office.apply", config=raw, proof=test["proof"], status=409)
    assert not post(c, "office.list")["items"]


def test_latest_trial_wins_when_first_reply_arrives_last(lab, monkeypatch):
    from galpi import connector_control
    c, *_, draft = lab
    raw = draft("archive")
    trial = connector_control._trial
    latest = {}

    def delayed(reg, item, query, stages):
        if query == "먼저":
            latest.update(post(c, "office.test", config=raw, query="나중"))
        return trial(reg, item, query, stages)

    monkeypatch.setattr(connector_control, "_trial", delayed)
    post(c, "office.test", config=raw, query="먼저", status=409)
    assert latest["ok"] and latest["audit"]
    reordered = dict(reversed(list(raw.items())))
    active = post(c, "office.apply", config=reordered, proof=latest["proof"])
    assert active["enabled"]
