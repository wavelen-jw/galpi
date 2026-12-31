from tests.galpi.test_accounts import browsers, register, site, EMAIL, SECOND, LUNA
from tests.galpi.test_sharing import upload, invite, API


def test_recycle(browsers,site):
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    folder=a.post(LUNA+"/workspaces",json={"title":"기획"}).json()["name"]
    upload(a,"a.txt","before",folder)
    last=upload(a,"a.txt","after",folder)
    url=LUNA+"/workspace-bin"
    def files():
        return a.post(LUNA+"/account/library/page",json={}).json()["docs"]
    assert files()[0]["editions"]==2
    for target in ({"source":last},{"workspace":folder}):
        result=a.post(url,json=target)
        assert result.is_success,result.text
        assert not any(d["id"]==last for d in files())
        assert b.get(url).json()==[]
        path=url+"/"+result.json()["id"]+"/restore"
        assert b.post(path).status_code==404
        assert a.post(path).is_success
        assert files()[0]["id"]==last and files()[0]["editions"]==2
        assert a.post(path).status_code==404
    path=API+"/"+a.post(API+"/bind",json={"source":last}).json()["team"]
    invite(a,b,path,"edit")
    assert a.post(url,json={"source":last}).status_code==409
    assert b.get(path).json()["docs"][0]["head"]==last


def test_hub(browsers):
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    w=a.post(LUNA+"/workspaces",json={"title":"기획"}).json()["name"]
    sid=upload(a,"plan.txt","draft",w)
    hub=LUNA+"/workspace-hub"
    assert a.put(hub,json={"workspace":w,"source":sid}).is_success
    last=upload(a,"plan.txt","revision",w)
    assert b.get(hub,params={"workspace":w}).status_code==404
    result=a.get(hub,params={"workspace":w})
    assert result.is_success,result.text
    assert [d["id"] for d in result.json()["documents"]]==[last]
    assert b.put(hub,json={"workspace":w,"source":sid}).status_code==404
    # Without pins, a confirmed historical version precedes the recent fallback.
    assert a.put(hub,json={"workspace":w,"source":last,"enabled":False}).is_success
    saved = a.get(LUNA+"/files/"+sid+"/versions").json()
    assert a.post(LUNA+"/files/"+sid+"/versions",json={
        "action":"confirm","token":saved[0]["historyToken"],"others":{}
    }).is_success
    assert [d["id"] for d in a.get(hub,params={"workspace":w}).json()["documents"]]==[sid]


def test_review_grants(browsers):
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    sid=upload(a,"report.txt","approved")
    path=API+"/"+a.post(API+"/bind",json={"source":sid}).json()["team"]
    grant=invite(a,b,path,"view")
    url=path+"/docs/"+a.get(path).json()["docs"][0]["id"]
    assert b.post(url+"/review",json={"source":sid}).status_code==403
    assert a.post(url+"/review",json={"source":sid}).status_code==409
    assert a.put(grant,json={"action":"edit"}).is_success
    grant=path+"/members/"+b.get(API).json()[0]["grantId"]
    assert a.post(url+"/review",json={"source":sid}).is_success
    assert b.get(path).json()["docs"][0]["reviewing"]
    notice=API+"/notifications"
    event=b.get(notice).json()[0]
    assert event["kind"]=="검토 요청" and event["unread"]
    assert a.put(notice+"/"+event["id"]).status_code==404
    assert a.post(notice+"/read",json={"ids":[event["id"]]}).status_code==404
    assert b.post(notice+"/read",json={"ids":[event["id"],"stale"]}).status_code==404
    assert b.get(notice).json()[0]["unread"]
    assert b.post(notice+"/read",json={"ids":[event["id"]]}).is_success
    assert b.put(notice+"/"+event["id"]).is_success
    assert not b.get(notice).json()[0]["unread"]
    assert a.post(url+"/versions",json={"base":sid,"action":"confirm","source":sid,"final":None}).is_success
    assert not b.get(path).json()["docs"][0]["reviewing"]
    assert b.get(notice).json()[0]["kind"]=="문서 확정"
    assert b.post(notice+"/read",json={"ids":[event["id"]]}).is_success
    assert b.get(notice).json()[0]["unread"]
    assert a.put(grant,json={"action":"remove"}).is_success
    assert not b.get(notice).json()


def test_reupload_and_marks(browsers):
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    sid=upload(a,"file.txt","first")
    url=LUNA+"/workspace-hub/archive"
    op={"source":sid,"enabled":True}
    assert b.put(url,json=op).status_code==404
    assert a.put(url,json=op).is_success
    page=LUNA+"/account/library/page"
    assert a.post(page,json={"archived":True}).json()["docs"][0]["archived"]
    trash=LUNA+"/workspace-bin"
    token=a.post(trash,json={"source":sid}).json()["id"]
    latest=upload(a,"file.txt","second")
    assert a.post(trash+"/"+token+"/restore").is_success
    result=a.post(page,json={}).json()["docs"][0]
    assert result["id"]==latest and result["version"]==2 and not result["archived"]
    assert a.post(page,json={"archived":True}).json()["docs"][0]["id"]==sid


def test_empty_bin_checks_actor_and_whole_confirmed_snapshot(browsers,site,monkeypatch):
    from galpi import work_bin
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    trash=LUNA+"/workspace-bin"
    empty=trash+"/empty"
    folder=a.post(LUNA+"/workspaces",json={"title":"임시 폴더"}).json()["name"]
    nested=upload(a,"note.txt","removed",folder)
    gone=upload(a,"file.txt","v1")
    keep=upload(a,"file.txt","v2")
    other=upload(b,"file.txt","v1")
    first=a.post(trash,json={"source":gone}).json()["id"]
    theirs=b.post(trash,json={"source":other}).json()["id"]
    old=a.get(trash).json()
    monkeypatch.setenv("GALPI_FILE_TRASH_DAYS","9")
    assert a.get(trash+"?policy=true").json()=={"days":9,"items":old}
    assert b.post(empty,json={"items":[first]}).status_code==409
    assert a.post(empty,json={"items":[]}).status_code==422
    second=a.post(trash,json={"workspace":folder}).json()["id"]
    for stale in ([first],[first,first],[first,theirs],[second,first,theirs]):
        assert a.post(empty,json={"items":stale}).status_code==409
        assert len(a.get(trash).json())==2
    assert a.post(empty,json={"items":[first,second]}).json()=={"removed":2}
    assert a.get(trash).json()==[]
    assert a.post(trash+"/"+first+"/restore").status_code==404
    assert a.post(empty,json={"items":[first,second]}).status_code==409
    store=site.web.work.state.store
    work_bin.purge(store)
    assert b.post(trash+"/"+theirs+"/restore").is_success
    with store.db() as db:
        for sid in (gone,nested):
            assert not db.execute("SELECT 1 FROM sources WHERE id=?",(sid,)).fetchone()
        for sid in (keep,other):
            assert db.execute("SELECT 1 FROM sources WHERE id=?",(sid,)).fetchone()


def test_expire_only_removed(browsers, site, monkeypatch):
    from galpi import work_bin
    a=browsers()
    register(a,EMAIL)
    first=upload(a,"first.txt","temporary")
    keep=upload(a,"keep.txt","keep")
    trash=LUNA+"/workspace-bin"
    item=a.post(trash,json={"source":first}).json()
    monkeypatch.setattr(work_bin,"now",lambda:item["expires"]+1)
    assert a.post(trash+"/"+item["id"]+"/restore").status_code==404
    store=site.web.work.state.store
    work_bin.purge(store)
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM sources WHERE id=?",(first,)).fetchone()
        assert db.execute("SELECT 1 FROM sources WHERE id=?",(keep,)).fetchone()


def test_review_not_inherited_by_replacement(browsers):
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    sid=upload(a,"plan.txt","before")
    path=API+"/"+a.post(API+"/bind",json={"source":sid}).json()["team"]
    invite(a,b,path,"edit")
    doc=b.get(path).json()["docs"][0]["id"]
    url=path+"/docs/"+doc+"/review"
    assert a.post(url,json={"source":sid}).is_success
    new=b.post(path+"/upload",params={"doc":doc,"base":sid},
               headers={"x-filename":"plan.txt"},content=b"revision").json()["source"]
    assert not a.get(path).json()["docs"][0]["reviewing"]
    assert a.post(url,json={"source":sid}).status_code==409
    assert b.get(API+"/notifications").json()[0]["source"]==sid
    assert a.post(url,json={"source":new}).is_success
    assert b.post(url,json={"source":new,"finish":True}).is_success
    assert not a.get(path).json()["docs"][0]["reviewing"]


def test_member_search(browsers):
    a,b,c=browsers(),browsers(),browsers()
    register(a,EMAIL,name="김하늘")
    register(b,SECOND,name="이강민")
    register(c,"other@example.org",name="이강민")
    def find(q):
        return a.post(API+"/member-search",json={"query":q}).json()
    assert find("하늘")==find(" ")==find("%")==[]
    matches=find("강")
    assert len(matches)==2 and matches==find("강민")
    assert SECOND not in str(matches)
    person=next(m["key"] for m in matches if m["hint"].startswith("t"))
    sid=upload(a,"plan.txt","before")
    def share(q):
        return a.post(API+"/bind",json={"source":sid,"invitation":{"query":q,"person":person}})
    assert not share("하늘").is_success
    r=share("강")
    assert r.is_success,r.text
    assert r.json()["team"] in b.get(API).text and r.json()["team"] not in c.get(API).text


def test_workspace_note(browsers):
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    space=a.post(LUNA+"/workspaces",json={"title":"기획"}).json()["name"]
    url=LUNA+"/workspace-note"
    def save(c,**body):
        return c.post(url,json=body)
    original=save(a,space=space,text="회의 일정").json()
    assert original["text"]=="회의 일정"
    assert save(b,space=space).status_code==404
    assert save(a,space=space,text="late").status_code==409
    trash=LUNA+"/workspace-bin"
    token=a.post(trash,json={"workspace":space}).json()["id"]
    assert save(a,space=space).status_code==404
    assert a.post(trash+"/"+token+"/restore").is_success
    assert save(a,space=space).json()==original
    source=upload(a,"plan.txt","text",space)
    single=a.post(API+"/bind",json={"source":source}).json()["team"]
    invite(a,b,API+"/"+single,"edit")
    assert save(b,team=single).status_code==404
    team=a.post(API+"/bind",json={"workspace":space}).json()["team"]
    invite(a,b,API+"/"+team,"view")
    assert save(b,team=team).json()["text"]=="회의 일정"
    assert save(b,team=team,text="view",revision=original["revision"]).status_code==403
    assert save(a,space=space,text="",revision=original["revision"]).is_success
    assert save(b,team=team).json()["text"]==""


def test_note_context_scope(browsers,site):
    from tests.galpi.test_account_continuity import say, _thread
    c=browsers()
    register(c,EMAIL)
    one,two=site.models
    space=c.post(LUNA+"/workspaces",json={"title":"운영계획"}).json()["name"]
    marker="계획-only-note-2026"
    assert c.post(LUNA+"/workspace-note",json=dict(space=space,text=marker)).is_success
    one.replies=["ok"]
    say(c,_thread(c,LUNA),"luna","계획 정리",workspace=space)
    assert marker in str(one.inputs[-1])
    two.replies=["ok"]
    from tests.galpi.test_accounts import SOLAR
    say(c,_thread(c,SOLAR),"solar","계획 정리")
    assert marker not in str(two.inputs[-1])


def test_document_box_confirmed_edition_and_space_counts(browsers,site):
    from tests.galpi.test_account_continuity import say, _thread
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    space=a.post(LUNA+"/workspaces",json={"title":"검토"}).json()["name"]
    sid=upload(a,"old.txt","초안",space)
    current=upload(a,"old.txt","내용 변경",space)
    saved=a.get(LUNA+"/files/"+sid+"/versions").json()
    assert a.post(LUNA+"/files/"+sid+"/versions",json={
        "action":"confirm","token":saved[0]["historyToken"],"others":{}
    }).is_success
    url=LUNA+"/account/library/page"
    assert [r["id"] for r in a.post(url,json={}).json()["docs"]]==[current]
    assert [r["id"] for r in a.post(url,json={"confirmed":True}).json()["docs"]]==[sid]
    assert a.post(url,json={"confirmed":True,"query":"old.txt","latest":True}).json()["docs"]==[]
    assert b.post(url,json={"confirmed":True}).json()["docs"]==[]
    site.models[0].replies=["ok"]
    say(a,_thread(a,LUNA),"luna","계획 정리",workspace=space)
    hub=LUNA+"/workspace-hub"
    chat=a.get(hub,params={"workspace":space}).json()["chats"][0]["id"]
    assert a.put(hub,json={"workspace":space,"chat":chat}).is_success
    assert a.get(hub+"/counts").json()=={space:1}
    assert b.get(hub+"/counts").json()=={}


def test_general_note_discovery_scope(browsers,site):
    from tests.galpi.test_account_continuity import say, _thread
    c=browsers()
    register(c,EMAIL)
    one,_=site.models
    space=c.post(LUNA+"/workspaces",json={"title":"업무공간"}).json()["name"]
    marker="세종청사 대회의실"
    c.post(LUNA+"/workspace-note",json=dict(space=space,text="GALPI-QA-9942 "+marker)).raise_for_status()
    def check(expected, question="GALPI-QA-9942 회의 장소를 찾아줘"):
        one.replies=["ok"]
        say(c,_thread(c,LUNA),"luna",question)
        assert (marker in str(one.inputs[-1])) == expected
    check(False)
    c.put(LUNA+"/workspaces/discovery",json=dict(workspace=space,enabled=True)).raise_for_status()
    check(True)
    check(False,"점심 메뉴 추천")
    c.put(LUNA+"/workspaces/discovery",json=dict(workspace=space,enabled=False)).raise_for_status()
    check(False)
