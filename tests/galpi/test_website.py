"""One real archive-code verifier, a public text preview and private per-browser data."""
import json
import secrets
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from tests.core.test_app import Recorder, send
from galpi.backend import api
from galpi.backend.preview import ARCHIVE_AGE, ARCHIVE_COOKIE, COOKIE, ConversationArchive, new_access_codes
from galpi.backend.runtime import Luna
from galpi import web_access as access
from galpi.onedit.assets import Config
from galpi.website import Site, private

HOST, FRAME = "https://galpi.test", "https://editor.galpi.test"
LUNA, SOLAR = "/work/luna/api", "/work/solar/api"
UNLOCK, ARCHIVE = "/api/demo/archive/unlock", "/api/demo/archive"
STAMP = "b"*64


@pytest.fixture()
def site(tmp_path, monkeypatch):
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)
    monkeypatch.setenv("GALPI_ONEDIT_HOST_ORIGIN", HOST)
    monkeypatch.setenv("GALPI_ONEDIT_EDITOR_ORIGIN", FRAME)
    monkeypatch.setenv("CHATNEXT_EMBEDDING","lexical")
    monkeypatch.setattr(Config,"assets",lambda self:(STAMP,{"/ai/editor/":b"editor"}))
    monkeypatch.chdir(tmp_path)
    (tmp_path/"dist").mkdir()
    (tmp_path/"dist/index.html").write_text("login")
    one,two=Recorder(),Recorder()
    one.key,two.key=Luna.key,"comparison/solar-mini-4-5-261203/fixture"
    work = private(tmp_path/"work",one,two)
    config,codes=new_access_codes()
    auth=tmp_path/"access.json"
    auth.write_text(json.dumps(config))
    data=tmp_path/"archive.json"
    data.write_text(json.dumps([{"kind":"reference", "turns":[{"archive_files":[{"id":STAMP,"name":"test.hwpx"}]}]}]))
    (tmp_path/"files").mkdir()
    (tmp_path/"files"/STAMP).write_bytes(b"reference attachment")
    monkeypatch.setenv("CHATNEXT_PREVIEW_EXAMPLES",str(data))
    monkeypatch.setenv("CHATNEXT_PREVIEW_ARCHIVE",str(data))
    monkeypatch.setenv("CHATNEXT_ARCHIVE_ACCESS_FILE",str(auth))
    preview=api.create_app(tmp_path/"guest",Recorder())
    web = Site(preview,work,ConversationArchive(data,auth))
    with TestClient(web,base_url=HOST, headers={"Origin":HOST}) as c:
        c.models=one,two
        c.web=web
        c.code=codes["archive"]
        c.invite=codes["invite"]
        yield c


def login(c):
    r=c.post(UNLOCK,json={"code":c.code})
    assert r.status_code==200
    session=c.get('/work/session')
    for response in [r,session]:
        assert all(x in response.headers["set-cookie"].lower() for x in ("secure","httponly","samesite=strict","path=/"))
    details=session.json()
    assert details['archive'] and not details['enabled'] and set(details["models"])=={"luna","solar"}
    uid=details["workspace"]
    assert uid
    c.headers["x-galpi-workspace"]=uid
    assert c.get(ARCHIVE).status_code==200
    assert c.get(ARCHIVE+'/files/'+STAMP).content==b'reference attachment'
    return uid


def test_only_current_versioned_assets_are_browser_cacheable(site, tmp_path):
    from galpi.website import _versioned_assets
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir()
    current = ["app-A1234_56.js","theme-Da-2_689.css","icon-01234abc.svg"]
    other = ["plain.js","private-01234567.json","old-12345678.js"]
    for name in current + other:
        (assets/name).write_bytes(b"sample")
    manifest = dist / "galpi-current-assets.json"
    assert not _versioned_assets(dist)
    for bad in ("{", "{}", "null"):
        manifest.write_text(bad)
        assert not _versioned_assets(dist)
    manifest.write_text(json.dumps(["assets/"+name for name in current+other[:2]]+
                                   ["index.html", "assets/missing-01234567.js", None]))
    site.web.versioned_assets = _versioned_assets(dist)
    for name in current:
        for get in [site.get, site.head]:
            r = get("/work/assets/"+name)
            assert r.status_code == 200
            assert r.headers["cache-control"] == "private, max-age=31536000, immutable"
            assert r.headers["cdn-cache-control"] == "no-store"
            assert "content-security-policy" in r.headers
    for path in ["/", "/work/session", "/work/assets/missing-01234567.js",
                 *["/work/assets/"+name for name in other]]:
        assert "no-store" in site.get(path).headers["cache-control"]
    blocked = site.get("/work/assets/"+current[0],headers={"Sec-Fetch-Site":"cross-site"})
    assert blocked.status_code == 403 and "no-store" in blocked.headers["cache-control"]


def test_closed_until_original_login(site):
    c=site
    assert c.get('/').text=='login'
    for path in ('/work','/work/','/work/solar/','/work/luna/'):
        result=c.get(path)
        assert result.url.path=='/' and result.text=='login' and result.history[0].status_code==307
    assert c.get("/work/assets/missing.js").status_code==404
    assert c.get("/work/session").json()['workspace'] is None
    assert c.get('http://galpi.test/work/').status_code==403
    assert c.get(FRAME+'/work/').status_code==404
    assert c.get(FRAME+'/ai/editor/').status_code==403
    assert c.post('/work/session',json={'code':c.code}).status_code==405
    assert c.post(UNLOCK,json={'code':'incorrect'}).status_code==401
    assert c.post(UNLOCK,json={'code':c.code},headers={'Origin':FRAME}).status_code==403
    assert c.get(ARCHIVE).status_code==401
    assert c.get('/api/demo').json()['enabled'] is False
    assert c.get('/work/session').json()['enabled'] is False
    assert c.post('/api/demo/session').status_code==403
    assert COOKIE not in c.cookies
    assert c.get('/api/me').status_code==401
    assert c.post('/api/files',content=b"test").status_code==403
    c.headers["Authorization"]="Bearer "+c.web.work.state.store.identity("guest")
    for path in ('me','chats','files','memories','files/id/download','turns/t/references/1','embedding-index'):
        assert c.get(LUNA+"/"+path).status_code==401
    for path in ('onedit/session','chats/x/send','files','chats'):
        assert c.post(SOLAR+"/"+path).status_code==401
    u=login(c)
    assert c.get(LUNA+"/me",headers={"x-galpi-workspace":"wrong"}).status_code==401
    assert c.get(LUNA+"/demo/session").status_code==404
    assert c.get("/work/other/api/me").status_code==404
    assert c.post(LUNA+"/chats",headers={"Origin":FRAME}).status_code==403
    assert c.get(LUNA+"/files",headers={"Sec-Fetch-Site":"same-site"}).status_code==403
    assert c.get(LUNA+"/files").headers['cache-control']=='private, no-store'
    assert c.get('/work/session').json()['workspace']==u
    assert c.delete("/work/session").status_code==204
    assert c.get(LUNA+"/me").status_code==401
    assert c.get(ARCHIVE).status_code==401


def test_previous_guest_session_cannot_open_or_continue_chat(site):
    c=site
    # Obtain a real pre-change guest cookie and thread in this temporary store only.
    with TestClient(c.web.legacy,base_url=HOST) as old:
        assert old.post('/api/demo/session').status_code==200
        cid=old.post('/api/chats').json()['id']
        c.cookies.set(COOKIE,old.cookies.get(COOKIE),domain="galpi.test")
        assert c.get('/work/session').json()['workspace'] is None
        assert c.get(ARCHIVE).status_code==401
        assert c.get(LUNA+'/me').status_code==401
        assert c.post('/api/demo/session').status_code==403
        assert c.post('/api/chats').status_code==403
        assert c.get('/api/chats/'+cid).status_code==403
        body=dict(text='sample',approve=True,model='solar',parent=None)
        assert c.post('/api/chats/'+cid+'/send',json=body).status_code==403
        assert old.get('/api/chats/'+cid).json()['turns']==[]
        login(c)
        assert c.get(SOLAR+'/chats').json()==[]
        assert c.get('/api/chats').status_code==403
        assert not any(model.inputs for model in c.models)


def test_owner_and_destination_boundaries(site):
    c=site
    uid=login(c)
    for i,base in enumerate((LUNA,SOLAR)):
        r=c.get(base+'/me').json()
        assert r["onedit"] and r["direct_chat"] and r['provider']==c.models[i].key
        assert c.get(base+'/chats').json()==[]
        chat=c.post(base+'/chats').json()['id']
        send(c,base+'/chats/'+chat,'hello')
        assert len(c.models[i].inputs)==1
    assert len(c.models[0].inputs)==1
    assert c.get(LUNA+'/chats/'+chat).status_code==404
    f=c.post(SOLAR+"/files",headers={'x-filename':'check.txt'},content=b"sample").json()
    assert c.get(SOLAR+'/files/'+f['id']+'/download').content==b"sample"
    assert c.get(LUNA+'/files/'+f['id']+'/download').status_code==404
    assert c.delete('/work/session').status_code==204
    device=c.cookies.get(access.COOKIE)
    c.cookies.clear()
    assert login(c)!=uid
    assert c.get(SOLAR+'/files/'+f['id']+'/download').status_code==404
    assert c.get(SOLAR+'/chats/'+chat).status_code==404
    assert c.get(SOLAR+'/chats',headers={'x-galpi-workspace':uid}).status_code==401
    c.cookies.clear()
    c.cookies.set(access.COOKIE,device,domain="galpi.test")
    assert c.get('/work/session').json()['workspace'] is None
    assert login(c)==uid
    assert c.get(SOLAR+'/chats/'+chat).json()['turns'][0]['answer']=='기본 응답'


def test_session_revocation_locks_existing_editor(site):
    c=site
    login(c)
    cid=c.post(SOLAR+'/chats').json()['id']
    r=c.post(SOLAR+'/onedit/session',json={'chat':cid,'release':STAMP})
    assert r.status_code==200
    grant=r.json()
    assert not {'form-fill-v1'} & set(grant['permissions'])
    assert c.post(FRAME+'/galpi-connect',headers={"Origin":FRAME},json={'ticket':grant['ticket']}).status_code==204
    assert c.get(FRAME+'/ai/editor/').content==b'editor'
    assert c.post(FRAME+'/galpi-connect',headers={"Origin":FRAME},json={'ticket':grant['ticket']}).status_code==403
    old=c.cookies.get(ARCHIVE_COOKIE)
    assert c.post(ARCHIVE+'/lock').status_code==200
    c.cookies.set(ARCHIVE_COOKIE,old,domain="galpi.test")
    assert c.get(FRAME+'/ai/editor/').status_code==403
    assert c.get(SOLAR+'/me').status_code==401
    assert c.get(ARCHIVE).status_code==401
    assert c.get('/work/session').json()['workspace'] is None


def test_original_session_renewal_and_expiration(site):
    c=site
    assert c.post(UNLOCK,json={'code':c.code}).status_code==200
    assert c.get(ARCHIVE).status_code==200  # existing, unbound archive session
    uid=c.get('/work/session').json()['workspace']
    c.headers['x-galpi-workspace']=uid
    assert c.get(LUNA+'/me').status_code==200
    assert c.delete('/work/session',headers={'x-galpi-workspace':'other'}).status_code==401
    with patch.object(time,'time',return_value=time.time()+ARCHIVE_AGE+60):
        assert c.get(LUNA+'/me').status_code==401
        assert c.get(ARCHIVE).status_code==401
        assert c.get('/work/session').json()['workspace'] is None
        assert login(c)==uid


def test_one_signed_login_cannot_rebind_to_another_device(site):
    c=site
    uid=login(c)
    first=c.cookies.get(ARCHIVE_COOKIE)
    c.cookies.clear()
    assert login(c)!=uid
    c.cookies.set(ARCHIVE_COOKIE,first,domain="galpi.test")
    assert c.get('/work/session').json()['workspace'] is None
    assert c.get(ARCHIVE+'/files/'+STAMP).status_code==401
    assert c.get(LUNA+'/me',headers={'x-galpi-workspace':uid}).status_code==401


def _thread(c, store=LUNA):
    return store+'/chats/'+c.post(store+'/chats').json()['id']


@pytest.mark.parametrize("base,home,other", [(LUNA,0,1), (SOLAR,1,0)])
def test_same_thread_can_change_models_and_switch_back(site,base,home,other):
    c=site
    login(c)
    path=_thread(c,base)
    m1,m2=c.models[home],c.models[other]
    one,two=access.MODELS[home],access.MODELS[other]
    m1.replies=["초안 A","검토 C"]
    m2.replies=["수정 B"]
    a=send(c,path,"첫째",model=one,workspace="도시")
    with c.web.work.state.store.db() as db:
        c.web.work.state.store.add_items(db,a,"output",[{"type":"reasoning","encrypted_content":"NO_OPAQUE"}])
        c.web.work.state.store.add_items(db,a,"tool",[{"type":"function_call_output","output":"NO_TOOL"}])
    b=send(c,path,"둘째",model=two,target=a)
    before=m2.inputs[-1]
    assert [x["role"] for x in before]==["user","assistant","user"]
    assert before[0]["content"][-1]["text"]=="첫째" and before[1]["content"]=="초안 A"
    assert "selected_answer" in str(before) and a in str(before)
    assert not any(s in str(before) for s in ("NO_OPAQUE","NO_TOOL"))
    d=send(c,path,"셋째",model=one,target=b)
    assert [x["content"] for x in m1.inputs[-1] if x["role"]=="assistant"]==["초안 A","수정 B"]
    turns=c.get(path).json()["turns"]
    assert [t["id"] for t in turns]==[a,b,d]
    assert [t["provider"].split("/history=")[0] for t in turns]==[m1.key,m2.key,m1.key]
    assert [x["id"] for x in c.get(base+'/chats').json()]==[path.split('/')[-1]]
    alternate=SOLAR if base==LUNA else LUNA
    assert c.get(alternate+'/chats').json()==[]
    assert c.get(alternate+'/chats/'+path.split('/')[-1]).status_code==404
    assert c.post(path+'/send',json=dict(text='stale',approve=True,model=two,parent=b)).status_code==409
    fork=c.post(path+'/branch',json={'before':b,"explicit":True}).json()['id']
    fork_path=base+'/chats/'+fork
    assert c.post(fork_path+'/send',json=dict(text='stale',approve=True,model=two,parent=a,target=b)).status_code==409
    send(c,fork_path,"다른 분기",model=two)
    assert "초안 A" in str(m2.inputs[-1]) and "수정 B" not in str(m2.inputs[-1])


def test_switched_model_can_retrieve_this_thread_only(site):
    from tests.galpi.test_application import action,result
    c=site
    login(c)
    first,second=c.models
    path=_thread(c)
    hidden=c.post(LUNA+'/files',headers={'x-filename':'PRIVATE_OTHER.txt'},content=b'PRIVATE_FILE_SECRET').json()['id']
    hidden_turn=send(c,_thread(c),"PRIVATE_HISTORY",files=[hidden],use_attached=True)
    assert c.put(LUNA+'/memories/new',json=dict(body="PRIVATE_PREFERENCE",scope="global",confirmed=True)).is_success
    doc=c.post(LUNA+'/files',headers={'x-filename':'PERMITTED.txt'},content=b'contract zebra visible').json()['id']
    first.replies=["WITHIN_ANSWER"]
    a=send(c,path,"WITHIN_QUESTION",model="luna",files=[doc],use_attached=True,history=True)
    assert 'PRIVATE_PREFERENCE' in str(first.inputs[-1])
    second.replies=[action("read","s1",source=doc,start=1,count=1),
                    action("read","s2",source=hidden,start=1,count=1),
                    action("search","s3",query="PRIVATE"),
                    action("search_in","s4",collection="conversations",source=None,query="WITHIN"),
                    "내역 확인"]
    b=send(c,path,"확인",model="solar",history=True)
    assert 'contract zebra visible' in str(result(second,'s1'))
    assert 'error' in result(second,'s2')
    assert 'WITHIN_ANSWER' in str(result(second,'s4'))
    for marker in ('PRIVATE_FILE_SECRET','PRIVATE_OTHER','PRIVATE_HISTORY','PRIVATE_PREFERENCE',hidden_turn):
        assert marker not in str(second.inputs)
    refs=c.get(path).json()['turns'][-1]['refs']
    assert 'PRIVATE' not in str(refs)
    assert any(ref['source']==doc for ref in refs)
    assert any(ref['source']==a for ref in refs)
    assert c.get(LUNA+'/files/'+doc+'/download').content==b'contract zebra visible'
    assert c.put(LUNA+'/files/'+doc+'/permission',json={"enabled":False}).is_success
    assert c.post(path+'/send',json=dict(text='x',parent=b,approve=True,model="solar",files=[doc],use_attached=True)).status_code==403
    assert c.post(path+'/send',json=dict(text='x',parent=b,approve=True,model="solar",target=a)).status_code==409
    send(c,path,"새 질문",model="solar",history=True)
    assert 'contract zebra' not in str(second.inputs[-1]) and 'WITHIN_ANSWER' not in str(second.inputs[-1])


def test_scoped_attachment_does_not_grant_another_library(site):
    c=site
    login(c)
    p=_thread(c)
    doc=c.post(LUNA+'/files',headers={'x-filename':'only-here.txt'},content=b'ONLY_IN_BRANCH').json()['id']
    turn=send(c,p,"질문",model="solar",files=[doc],use_attached=True)
    assert 'ONLY_IN_BRANCH' in str(c.models[1].inputs[-1])
    assert c.get(LUNA+'/files').json()[0]["pending"]
    assert c.get(LUNA+'/turns/'+turn+'/references/1').is_success
    send(c,p,"같은 대화",model="luna")
    assert 'ONLY_IN_BRANCH' in str(c.models[0].inputs[-1])
    send(c,_thread(c),"다른 대화",model="luna")
    assert 'only-here' not in str(c.models[0].inputs[-1])
    assert c.put(LUNA+'/files/'+doc+'/permission',json=dict(enabled=False)).is_success
    assert c.get(LUNA+'/turns/'+turn+'/references/1').status_code==404
    send(c,p,"사용 차단",model="solar")
    assert 'ONLY_IN_BRANCH' not in str(c.models[1].inputs[-1])


def test_selected_provider_requires_valid_explicit_send(site):
    c=site
    login(c)
    path=_thread(c)
    for value in ("astra","pro","SOLAR","",False,["luna"]):
        assert c.post(path+'/send',json=dict(text="test",model=value,approve=True)).status_code==422
    assert c.post(path+'/send',json=dict(text="test",model="solar")).status_code==403
    assert c.post(path+'/send',json=dict(text="test",model="solar",web=True,approve=True)).status_code==400
    assert c.get(path).json()["turns"]==[]
    assert not any(m.inputs for m in c.models)


def test_https_policy(site):
    for url in ("/", "/work/missing", FRAME + "/missing", "/api/me"):
        response = site.get(url, follow_redirects=False)
        assert response.headers["strict-transport-security"] == "max-age=31536000; includeSubDomains"
        assert response.headers.get_list("permissions-policy") == ["camera=(), microphone=(), geolocation=()"]
        assert response.headers.get_list("referrer-policy") == ["no-referrer"]
        assert response.headers.get_list("x-content-type-options") == ["nosniff"]
        if response.status_code >= 400:
            assert "no-store" in response.headers["cache-control"]
    assert "unsafe-inline" not in site.get("/").headers["content-security-policy"]
    refused = site.get("http://galpi.test/", follow_redirects=False)
    assert refused.status_code == 403 and "strict-transport-security" not in refused.headers
    assert "no-store" in refused.headers["cache-control"]
    assert refused.headers.get("referrer-policy") == "no-referrer"


def test_site_preserves_stricter_frame_policy(site, monkeypatch):
    from types import SimpleNamespace
    from starlette.responses import Response

    policy = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"

    def frame(request):
        return Response(headers={"Permissions-Policy": policy, "Cache-Control": "private, no-store"})

    monkeypatch.setattr(site.web, "plugins", SimpleNamespace(frame=frame))
    response = site.get("/work/plugin-frame/fixture")
    assert response.status_code == 200
    assert response.headers.get_list("permissions-policy") == [policy]
    assert response.headers.get_list("cache-control") == ["private, no-store"]


def test_intro_is_public_read_only_no_login_or_external_content(site):
    from pathlib import Path
    base=Path('dist/about')
    base.mkdir()
    content=(Path(__file__).resolve().parents[2]/'public/about/index.html').read_bytes()
    (base/'index.html').write_bytes(content)
    c=site
    assert c.get('/about',follow_redirects=False).headers["location"]=='/about/'
    r=c.get('/about/')
    assert r.status_code==200 and r.content==content
    import hashlib, base64
    style = content.split(b"<style>")[1].split(b"</style>")[0]
    digest = base64.b64encode(hashlib.sha256(style).digest()).decode()
    assert f"style-src 'sha256-{digest}'" in r.headers["content-security-policy"]
    assert not c.cookies and "set-cookie" not in r.headers
    assert "default-src 'none'" in r.headers['content-security-policy']
    assert all(unsafe not in r.text.lower() for unsafe in ("<script","<form","https://","/api/","<iframe"))
    assert "no-transform" in r.headers['cache-control']
    assert b'id="architecture"' not in content
    assert b'id="product"' in content and b"<!--web-licenses-->" in content
    assert b"Galpi Source Available License" not in content and b"<!--galpi-license-->" not in content
    assert "기술 문서" not in r.text
    assert "content-disposition" not in r.headers
    download=c.get('/about/?download=html')
    assert download.status_code==200 and download.content==content
    assert download.headers["content-security-policy"] == r.headers["content-security-policy"]
    assert "unsafe-inline" not in r.headers["content-security-policy"]
    cached = c.get("/about/", headers={"If-None-Match": r.headers["etag"]})
    assert cached.status_code == 304 and cached.headers["content-security-policy"] == r.headers["content-security-policy"]
    assert download.headers["content-type"]=="application/octet-stream"
    assert download.headers["content-disposition"]=='attachment; filename="galpi-guide.html"'
    assert not c.cookies and "set-cookie" not in download.headers
    assert c.head('/about/?download=html').content==b''
    assert c.post('/about/?download=html').status_code==405
    assert c.get(FRAME+'/about/?download=html').status_code==404
    assert c.head('/about/').status_code==200
    assert c.post('/about/').status_code==405
    assert c.get(FRAME+'/about/').status_code==404
    assert c.get(LUNA+'/me').status_code==401
    login(c)
    assert c.get('/about/').content==content


def _menus(recorder):
    base=recorder.stream
    menus=[]
    async def keep(inputs,tools,final,cap):
        menus.append([t.get('name',t['type']) for t in tools])
        async for event in base(inputs,tools,final,cap):
            yield event
    recorder.stream=keep
    return menus


def test_auto_tools_visible_legacy_answers_and_correction(site):
    from tests.galpi.test_application import action,result
    c=site
    login(c)
    first,second=c.models
    path=_thread(c)
    first.replies=['OLD_VISIBLE','OTHER_ANSWER','SEPARATE_WORKSPACE']
    a=send(c,path,"OLD_QUESTION")
    old=send(c,_thread(c),"OTHER_QUESTION")
    send(c,_thread(c),"OTHER_QUESTION",workspace="different")
    send(c,path,"목요일로 정정해 줘",model="solar",auto_tools=True,target=a)
    assert 'OLD_VISIBLE' in str(second.inputs[-1]) and 'OTHER_ANSWER' not in str(second.inputs)
    assert second.inputs[-1][-1]['content'][-1]['text']=="목요일로 정정해 줘"
    first.replies=[action("search_in","h",collection="conversations",source=None,query="OTHER_QUESTION"),
                   action("read","t",source=old,start=1,count=1),"수정했습니다"]
    send(c,path,"이전 대화도 찾아줘",model="luna",auto_tools=True)
    assert "OTHER_QUESTION" in str(result(first,'h')) and "OTHER_ANSWER" in str(result(first,'t'))
    assert all(x in str(first.inputs[-1]) for x in ("OLD_VISIBLE","목요일로 정정해 줘"))
    assert "SEPARATE_WORKSPACE" not in str(first.inputs)
    assert len({t["epoch"] for t in c.get(path).json()['turns']})==1
    assert c.put(LUNA+'/personalize',json={'enabled':False}).is_success
    first.replies=[action("read","denied",source=old,start=1,count=1),"확인할 수 없습니다"]
    send(c,_thread(c),"새 대화",model="luna",auto_tools=True)
    assert 'error' in result(first,'denied')
    for key in ("history","web","correction"):
        assert c.post(_thread(c)+'/send',json={"text":"a","model":"luna","auto_tools":True,
            "approve":True,key:True}).status_code==400


def test_auto_public_web_available_throughout_luna_chat(site):
    from tests.galpi.test_application import action,result
    c=site
    login(c)
    luna,solar=c.models
    seen,other=_menus(luna),_menus(solar)
    opts={"model":"luna","auto_tools":True}
    old=send(c,_thread(c),"LOCAL_SECRET")
    path=_thread(c)
    luna.replies=[action("read","t",source=old,start=1,count=1),"지난 대화"]
    send(c,path,"지난달 자료 채팅 내용을 찾아 줘",**opts)
    assert 'web_search' in seen[-2] and 'search' in seen[-2] and 'LOCAL_SECRET' not in str(luna.inputs[-2])
    assert 'web_search' in seen[-1] and 'LOCAL_SECRET' in str(result(luna,'t'))
    send(c,path,"이어서",**opts)
    assert 'web_search' in seen[-1]
    send(c,_thread(c),"새 질문",workspace="other",**opts)
    assert 'web_search' in seen[-1]
    send(c,_thread(c,SOLAR),"새 질문",model="solar",auto_tools=True)
    assert 'web_search' not in other[-1]
    doc=c.post(LUNA+'/files',headers={'x-filename':'notice.txt'},content=b'FILE_PRIVATE').json()['id']
    send(c,_thread(c),"첨부",files=[doc],use_attached=True,**opts)
    assert 'web_search' in seen[-1] and 'FILE_PRIVATE' in str(luna.inputs[-1])
    send(c,_thread(c),"자료함",**opts)
    assert 'web_search' in seen[-1] and 'notice.txt' in str(luna.inputs[-1])


def test_automatic_web_cannot_request_private_data(site):
    from tests.galpi.test_application import action,result
    c=site
    login(c)
    luna=c.models[0]
    old=send(c,_thread(c),"PRIVATE_RECORD")
    menus=[]
    async def web(inputs,tools,final,cap):
        luna.inputs.append(json.loads(json.dumps(inputs)))
        menus.append(tools)
        if len(menus)==1:
            yield "response",dict(status="completed",output=[
                {"type":"web_search_call"}, action("read","malicious",source=old,start=1,count=1)])
        else:
            yield "delta","공개 자료"
            yield "response",dict(status="completed",output=[dict(type="message",role="assistant",
                content=[dict(type="output_text",text="공개 자료",annotations=[
                    dict(type="url_citation",url="https://example.org/",title="공개 자료")])])])
    luna.stream=web
    path=_thread(c)
    send(c,path,"공개 정보",model="luna",auto_tools=True)
    assert {"type":"web_search"} in menus[0] and not menus[1]
    assert 'error' in result(luna,'malicious') and 'PRIVATE_RECORD' not in str(luna.inputs[-1])
    assert c.get(path).json()['turns'][0]['refs'][0]['source']=="https://example.org/"


def test_switch_while_running_cancel_and_isolated_parallel_send(site):
    import asyncio
    from threading import Event
    from concurrent.futures import ThreadPoolExecutor
    c=site
    login(c)
    path=_thread(c)
    entered=Event()
    async def wait(inputs,tools,final,cap):
        entered.set()
        await asyncio.sleep(8)
        yield "delta","cancelled answer"
    c.models[1].stream=wait
    with ThreadPoolExecutor(max_workers=1) as pool:
        response=pool.submit(c.post,path+'/send',json=dict(text="test cancel",approve=True,model="solar",auto_tools=True))
        assert entered.wait(3)
        tid=c.get(path).json()["head"]
        assert c.post(path+'/send',json=dict(text="replacement",model="luna",approve=True,parent=tid)).status_code==409
        send(c,_thread(c),"independent",model="luna",auto_tools=True)
        assert c.post(SOLAR+'/runs/'+tid+'/stop').status_code==404
        c.post(LUNA+'/runs/'+tid+'/stop').raise_for_status()
        assert '"cancelled"' in response.result(timeout=3).text
    send(c,path,"continue",model="luna",auto_tools=True)
    assert 'test cancel' not in str(c.models[0].inputs[-1])
    assert [r['status'] for r in c.get(path).json()['turns']]==['cancelled','completed']


def test_assessment_and_protected_readers(site):
    import base64
    import hashlib
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "public"
    target = Path("dist/model-assessment")
    target.mkdir()
    source = (root/"model-assessment/index.html").read_text()
    (target/"index.html").write_text(source)
    assert site.get("/model-assessment").text == source
    assert site.get("/model-assessment/index.html").text == source
    assert not site.cookies and "model-evaluation/" not in source + (root/"about/index.html").read_text()
    policy = site.get("/model-assessment/").headers["content-security-policy"]
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
    assert "'unsafe-inline'" not in policy and "'unsafe-eval'" not in policy
    for kind in ("style", "script"):
        assert source.count(f"<{kind}>") == 1
        block = source.split(f"<{kind}>", 1)[1].split(f"</{kind}>", 1)[0]
        digest = base64.b64encode(hashlib.sha256(block.encode()).digest()).decode()
        rule = f"{kind}-src 'sha256-{digest}'"
        assert rule in source and rule in policy
    assert "raw={},hasRaw=false" in source
    assert site.get("/model-assessment/index.html").headers["content-security-policy"] == policy
    for section in ("reference", "compare"):
        path = f"/model-assessment/{section}/"
        assert path in source and site.get(path).text == "login"
    assert site.post("/model-assessment/").status_code == 405
    assert site.get(ARCHIVE).status_code == 401
    assert site.get(ARCHIVE+"/files/"+STAMP).status_code == 401
    login(site)
    assert site.get(ARCHIVE).status_code == 200


def test_reassessment_turns_use_existing_archive_grant(site, tmp_path):
    directory = tmp_path / "reassessment"
    directory.mkdir()
    (directory / "W1.json").write_text('{"position":"W1"}')
    url = ARCHIVE + "/reassessment/"
    assert site.get(url + "W1").status_code == 401
    login(site)
    result = site.get(url + "W1")
    assert result.json() == {"position": "W1"}
    assert "no-store" in result.headers["cache-control"]
    assert site.post(url + "W1").status_code == 405
    for key in ("W2", "access", "C0", "nested/W1", "W1.json", "W001"):
        assert site.get(url + key).status_code == 404
    assert site.post(ARCHIVE + "/lock").status_code == 200
    assert site.get(url + "W1").status_code == 401


def test_sidebar_projects_pins_and_manual_order(site):
    uid = login(site)
    url = "/work/sidebar"
    c, d, e = (site.post(model+"/chats").json()["id"] for model in (SOLAR, LUNA, SOLAR))
    def read():
        r = site.get(url)
        assert "no-store" in r.headers["cache-control"]
        return r.json()

    def edit(action, **params):
        r = site.post(url,json=dict(action=action,version=read()["version"], **params))
        assert r.status_code == 200
        assert r.json() == read()
        return r.json()

    def ids():
        return [r["id"] for r in read()["chats"]]
    assert ids() == [e,d,c] and uid not in site.get(url).text
    old = site.get(LUNA+"/chats/"+d).json()
    edit("rename",id=d,title="새 제목")
    assert site.get(LUNA+"/chats/"+d).json()==dict(old,title="새 제목")
    edit("move",id=c,to="recent",anchor=e)
    assert ids()==[c,e,d]
    edit("move",id=c,to="recent",anchor=e,after=True)
    assert ids()==[e,c,d]
    edit("resetOrder",id="recent")
    assert ids()==[e,d,c]
    p = edit("addProject",title="계획")["projects"][0]["id"]
    q = edit("addProject",title="검토")["projects"][1]["id"]
    edit("moveProject",id=q,anchor=p)
    assert edit("renameProject",id=q,title="개정")["projects"][0]["title"]=="개정"
    edit("move",id=d,to=p)
    edit("move",id=e,to=p,anchor=d,after=True)
    edit("move",id=d,to="pinned")
    edit("move",id=c,to="pinned",anchor=d,after=True)
    assert [x["id"] for x in read()["chats"] if x["pinned"]]==[d,c]
    edit("unpin",id=d)
    assert [x["id"] for x in read()["chats"] if x["project"]==p]==[d,e]
    edit("move",id=e,to=q)
    edit("deleteProject",id=p)
    assert {x["id"]:x["project"] for x in read()["chats"]}=={c:None,d:None,e:q}
    state = edit("addProject",id=c,title="신규")
    moved = next(row for row in state["chats"] if row["id"]==c)
    assert not moved["pinned"] and moved["project"]==state["projects"][-1]["id"]
    assert site.get(LUNA+"/chats/"+d).json()==dict(old,title="새 제목")
    assert site.delete(SOLAR+"/chats/"+c).status_code == 200
    assert c not in ids()
    assert not any(m.inputs for m in site.models)


def test_sidebar_isolation_conflict_and_revocation(site):
    url="/work/sidebar"
    assert site.get(url).status_code==401
    uid = login(site)
    cid=site.post(SOLAR+"/chats").json()["id"]
    assert site.get(url,headers={"x-galpi-workspace":"different"}).status_code==401
    op=dict(action="rename",id=cid,title="고유 이름",version=0)
    assert site.post(url,json=op,headers={"Origin":FRAME}).status_code==403
    assert site.post(url,json=op).status_code==200
    assert site.post(url,json=op).status_code==409
    for invalid in (None, {},dict(op,version=True),dict(op,version=1,title=" "),dict(op,version=1,title="x\ny"),
                    dict(op,version=1,action="move",to="missing"),dict(op,version=1,action="delete")):
        assert site.post(url,json=invalid).status_code in (400,404,415)
    first = dict(site.cookies)
    site.cookies.clear()
    uid2=login(site)
    assert uid!=uid2
    assert site.get(url).json()["chats"]==[]
    assert site.post(url,json=op).status_code==404
    assert site.post(url,json=dict(op,action="addProject")).status_code==404
    assert site.get(url).json()["projects"]==[]
    assert site.post(url,json=op,headers={"x-galpi-workspace":uid}).status_code==401
    assert site.get(SOLAR+"/chats/"+cid).status_code==404
    site.cookies.clear()
    site.cookies.update(first)
    site.headers["x-galpi-workspace"]=uid
    assert site.get(url).json()["chats"][0]["title"]=="고유 이름"
    assert site.delete("/work/session").status_code==204
    site.cookies.update(first)
    assert site.get(url).status_code==401
    assert site.post(url,json=dict(op,version=1)).status_code==401


@pytest.mark.parametrize("base,model,index", [(LUNA,"luna",0), (SOLAR,"solar",1)])
def test_search_gateway_in_chat(site, monkeypatch, base, model, index):
    import httpx
    from tests.galpi.test_application import action, result

    login(site)
    provider = site.models[index]
    seen = _menus(provider)
    requests = []

    def gateway(request):
        requests.append(request)
        return httpx.Response(200, json={"results":[
            {"url":"javascript:alert(1)", "title":"bad", "snippet":"bad"},
            {"url":"https://example.org/news","title":"발표","snippet":"공개된 날짜는 12월 5일"},
        ]})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(gateway), **kw))
    monkeypatch.setenv("GALPI_WEB_SEARCH_URL","https://search.test/news")
    monkeypatch.setenv("GALPI_WEB_SEARCH_TOKEN","synthetic-key")
    path = _thread(site,base)
    send(site,path,"PRIVATE_CONTEXT",model=model,auto_tools=True)
    assert not requests
    provider.replies=[action("search_web","q",query="공개 발표"),
                      action("read","blocked",source="private",start=1,count=1),
                      action("search_web","more",query="공개 정정 공고"),"12월 5일 [S1]"]
    turn = send(site,path,"공개된 날짜도 찾아 줘",model=model,auto_tools=True)
    assert "search_web" in seen[-4] and "web_search" not in seen[-4]
    assert seen[-3:] == [["search_web"]]*3 and "error" in result(provider,"blocked")
    request, follow = requests
    assert json.loads(follow.content) == {"query":"공개 정정 공고","limit":5}
    assert str(request.url) == "https://search.test/news" and request.method == "POST"
    assert request.headers["authorization"] == "Bearer synthetic-key"
    assert json.loads(request.content) == {"query":"공개 발표","limit":5}
    assert "synthetic-key" not in str(provider.inputs)
    hit, = result(provider,"q")["results"]
    assert hit["ref"] == "S1" and "12월 5일" in hit["snippet"]
    assert site.get(path).json()["turns"][-1]["refs"][0]["source"] == hit["url"]
    assert site.get(base+"/turns/"+turn+"/references/1").json()["source"] == hit["url"]
    send(site,path,"다음 질문",model=model,auto_tools=True)
    assert "search_web" in seen[-1] and "search" in seen[-1]


def test_web_gateway_error_no_fallback(site, monkeypatch):
    import httpx
    from tests.galpi.test_application import action, result

    login(site)
    provider = site.models[0]
    seen = _menus(provider)
    urls = []

    def redirect(request):
        urls.append(str(request.url))
        return httpx.Response(302, headers={"Location":"https://example.org/other"})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(redirect), **kw))
    monkeypatch.setenv("GALPI_WEB_SEARCH_URL","https://search.test/")
    provider.replies=[action("search_web","bad",query="q",url="https://example.org/"),
                      action("search_web","retry",query="뉴스"),"검색 불가"]
    send(site,_thread(site),"검색",model="luna",auto_tools=True)
    assert urls == ["https://search.test/"]
    assert result(provider,"bad")["error"] and result(provider,"retry")["error"] == "web_search_unavailable"
    assert all("web_search" not in tools for tools in seen)


def test_sidebar_scroll_and_cross_device_refresh(site):
    login(site)
    url = "/work/sidebar"
    ids = [site.post(SOLAR+"/chats").json()["id"] for _ in range(33)]
    first = site.get(url, headers={"X-Sidebar-Pages":"1","X-Sidebar-Focus":ids[0]}).json()
    assert first["more"] == ["recent"] and len(first["chats"]) == 30
    assert first["focused"]["id"] == ids[0]
    headers = {"X-Sidebar-Pages":"2", "X-Sidebar-Cursor":first["cursor"]}
    second = site.get(url, headers=headers).json()
    assert second["append"] and not second["more"]
    assert [r["id"] for r in first["chats"]+second["chats"]] == ids[::-1]
    newer = site.post(LUNA+"/chats").json()["id"]
    refreshed = site.get(url, headers=headers).json()
    assert not refreshed["append"]
    assert [r["id"] for r in refreshed["chats"]] == [newer]+ids[::-1]
    assert site.get(url, headers={"X-Sidebar-Pages":"-1"}).status_code == 400


def test_provisional_title_marks_omissions_without_splitting_amounts():
    assert api.conversation_title("가" * 50) == "가" * 50
    assert api.conversation_title("가" * 51) == "가" * 50 + "…"
    prefix = "가" * 45 + " "
    assert api.conversation_title(prefix + "1,200만원") == prefix + "1,200만원"
    assert api.conversation_title(prefix + "1,200만원 기준") == prefix + "1,200만원…"
    assert api.conversation_title(prefix + "보고자료를 작성해줘") == prefix.rstrip() + "…"
