from uuid import uuid4

from tests.galpi.test_accounts import (
    browsers,
    register,
    site,
    EMAIL,
    SECOND,
    LUNA,
    SOLAR,
)
from galpi.sharing import SharedFiles
from galpi.skills import Scope

API = LUNA + "/teams"


def upload(c, name, text, folder=""):
    r = c.post(
        LUNA + "/files",
        params={"workspace": folder},
        headers={"x-filename": name},
        content=text.encode(),
    )
    assert r.is_success, r.text
    return r.json()["id"]


def invite(a, b, path, role):
    assert a.post(path + "/members", json={"email": SECOND, "role": role}).is_success
    target = next(t for t in b.get(API).json() if not t["joined"])
    assert b.get(path).status_code == 404
    grant = path + "/members/" + target["grantId"]
    assert b.put(grant, json={"action": "accept"}).is_success
    return grant


def test_share_and_inherit(browsers, site):
    a, b = browsers(), browsers()
    register(a, EMAIL)
    register(b, SECOND)
    folder = a.post(LUNA + "/workspaces", json={"title": "기획"}).json()["name"]
    old = upload(a, "plan.txt", "original", folder)
    sid = upload(a, "plan.txt", "revision", folder)
    other = upload(a, "private.txt", "other", folder)
    assert a.post(API + "/bind", json={"source": old}).status_code == 409
    assert b.post(API + "/bind", json={"source": sid}).status_code == 404
    path = API + "/" + a.post(API + "/bind", json={"source": sid}).json()["team"]
    invite(a, b, path, "view")
    doc = b.get(path).json()["docs"][0]
    assert doc["head"] == sid
    url = path + "/docs/" + doc["id"]
    for protected in (old, other):
        assert b.get(url + "/" + protected + "/download").status_code == 404
    assert b.get(url + "/" + sid + "/download").content == b"revision"
    assert b.get(API + "/search?q=other").json()["items"] == []
    assert b.get(API + "/search?q=revision").json()["items"][0]["source"] == sid
    parent = (
        API + "/" + a.post(API + "/bind", json={"workspace": folder}).json()["team"]
    )
    grant = invite(a, b, parent, "edit")
    assert b.get(path).json()["role"] == "edit"
    upload(a, "later.txt", "later", folder)
    assert len([t for t in b.get(API).json() if t["parent"]]) == 3
    assert a.put(grant, json={"action": "remove"}).is_success
    assert b.get(path).json()["role"] == "view"
    assert len(b.get(API).json()) == 1
    assert a.delete(LUNA + "/files/" + sid).status_code == 409
    assert a.get(LUNA + "/files/" + old + "/download").content == b"original"


def test_search_dual_optin(browsers, site):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    sid = upload(a, "notes.txt", "approved passage")
    path = API + "/" + a.post(API + "/bind", json={"source": sid}).json()["team"]
    grant = invite(a, b, path, "edit")
    reader = SharedFiles(lambda: site.web.work.state.store)
    owner = "@account-" + b.headers["X-Galpi-Workspace"]
    scope = Scope(owner, "", site.models[0].key.rsplit("/", 1)[0], 0, True, True)
    data = dict(source=sid, enabled=True)
    assert b.put(path + "/ai", json=data).is_success
    assert not reader.enabled(scope)
    assert a.put(path + "/ai", json=data).is_success
    (key,) = reader.search(scope, "approved")
    assert reader.read(scope, key).body == "approved passage"
    assert not reader.enabled(
        Scope(owner, "", site.models[1].key.rsplit("/", 1)[0], 0, True, True)
    )
    from tests.galpi.test_account_continuity import say, _thread, action, result

    model = site.models[0]
    model.replies = [
        action(
            "search_in",
            "find",
            collection="shared_files",
            source=None,
            query="approved",
        ),
        "ok [S1]",
    ]
    chat = _thread(b, LUNA)
    turn = say(b, chat, "luna", "공유받은 문서 approved 검색")
    assert "approved passage" in str(result(model, "find"))
    ref = LUNA + "/turns/" + turn + "/references/1"
    assert b.get(ref).json()["excerpt"] == "approved passage"
    # Simulate the persisted boundary of an interrupted response. Access
    # must be rechecked both for opening a citation and for a continuation.
    with b.web.db() as db:
        db.execute("UPDATE turns SET status='interrupted',receipts=? WHERE id=?",
                   ('[{"operation":"partial_answer"}]', turn))
    assert b.get(ref).json()["excerpt"] == "approved passage"
    assert a.get(ref).status_code == 404
    assert a.put(path + "/ai", json=dict(source=sid, enabled=False)).is_success
    before = len(model.inputs)
    response = b.post(chat + "/send", json=dict(
        text="이어서 작성", parent=turn, resume_of=turn, approve=True, model="luna", auto_tools=True))
    assert response.status_code == 403 and len(model.inputs) == before
    assert b.get(ref).status_code in (403, 404)
    assert reader.read(scope, key) is None
    for c in (a, b):
        assert c.put(path + "/ai", json=data).is_success
    assert a.put(grant, json={"action": "remove"}).is_success
    assert not reader.enabled(scope)
    assert b.get(path).status_code == 404


def test_single_file_does_not_capture_namesakes_or_reopen_old_reviews(browsers):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    sid = upload(a, "report.txt", "first")
    path = API + "/" + a.post(API + "/bind", json={"source": sid}).json()["team"]
    grant = invite(a, b, path, "edit")
    assert a.delete(path + "/binding").status_code == 409
    duplicate = upload(a, "report.txt", "private")
    assert b.get(path).json()["docs"][0]["head"] == sid
    assert b.get(API + "/search?q=private").json()["items"] == []
    doc = b.get(path).json()["docs"][0]["id"]
    request = dict(
        params={"doc": doc, "base": sid},
        headers={"x-filename": "report.txt"},
        content=b"revision",
    )
    v = b.post(path + "/upload", **request).json()["source"]
    assert b.post(path + "/upload", **request).status_code == 409
    assert a.get(LUNA + "/files/" + v + "/download").content == b"revision"
    assert a.put(grant, json={"action": "remove"}).is_success
    assert a.delete(path + "/binding").is_success
    for key, expected in [(sid, b"first"), (duplicate, b"private"), (v, b"revision")]:
        assert a.get(LUNA + "/files/" + key + "/download").content == expected
    again = API + "/" + a.post(API + "/bind", json={"source": v}).json()["team"]
    invite(a, b, again, "view")
    doc = b.get(again).json()["docs"][0]["id"]
    assert b.get(again + "/docs/" + doc + "/" + sid + "/download").status_code == 404


def test_file_and_workspace_registration_race(browsers):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    a = browsers()
    register(a)
    folder = a.post(LUNA + "/workspaces", json={"title": "등록 경합"}).json()["name"]
    sid = upload(a, "report.txt", "initial", folder)
    gate = Barrier(3)

    def bind(payload):
        gate.wait(timeout=10)
        result = a.post(API + "/bind", json=payload)
        assert result.is_success, result.text
        return result.json()["team"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        first, second, parent = pool.map(
            bind, [{"source": sid}, {"source": sid}, {"workspace": folder}]
        )
    assert first == second
    children = [row for row in a.get(API).json() if row.get("parent") == parent]
    assert [row["id"] for row in children] == [first]
    docs = a.get(API + "/" + first).json()["docs"]
    assert len(docs) == 1 and docs[0]["head"] == sid
    assert a.get(LUNA + "/files/" + sid + "/download").content == b"initial"


def test_open_local_file_is_private_even_when_name_and_bytes_match(browsers):
    from io import BytesIO
    from zipfile import ZipFile

    a,b=browsers(),browsers()
    register(a)
    register(b,SECOND)
    def put(body,personal=True):
        data=BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr("Contents/header.xml","<header/>")
            archive.writestr("Contents/content.hpf","<package/>")
            archive.writestr("Contents/section0.xml",f"<section><p><run><t>{body}</t></run></p></section>")
        headers={"X-Filename":"example.hwpx","X-Reuse-Identical":"1"}
        if personal:
            headers["X-Open-Personal"]="1"
        return data.getvalue(),headers
    def send(pair):
        data,headers=pair
        r=a.post(LUNA+"/files?workspace=",headers=headers,content=data)
        assert r.status_code==200,r.text
        return r.json()["id"]
    original=put("original",False)
    head=send(original)
    path=API+"/"+a.post(API+"/bind",json={"source":head}).json()["team"]
    invite(a,b,path,"edit")
    local=original[0],dict(original[1],**{"X-Open-Personal":"1"})
    first=send(local)
    assert first!=head and send(local)==first
    other=send(put("different"))
    assert b.get(path).json()["docs"][0]["head"]==head
    assert b.get(LUNA+"/files/"+other+"/download").status_code==404
    text=upload(a,"other.txt","not a document")
    result=a.post(LUNA+"/account/library/page",json={"hancom":True}).json()
    assert {d["id"] for d in result["docs"]}=={head,first,other}
    assert a.post(API+"/bind",json={"source":text}).is_success
    for source in (text,other):
        assert a.put(LUNA+"/workspace-hub/archive",json={"source":source,"enabled":True}).is_success
    for status,match in (("shared",head),("archived",other)):
        result=a.post(LUNA+"/account/library/page",json={"hancom":True,status:True,"counts":True}).json()
        assert [d["id"] for d in result["docs"]]==[match]
        assert result["counts"]==[{"space":"","total":4}]
    assert a.post(LUNA+"/files?workspace=",headers=local[1],content=b"broken").status_code==422
    folder=a.post(LUNA+"/workspaces",json={"title":"개인 편집"}).json()["name"]
    def open_in(space, **extra):
        return a.post(LUNA+"/files",params={"workspace":space},headers={**local[1],**extra},content=local[0])
    saved=open_in(folder)
    assert saved.is_success and saved.json()["id"]!=first
    assert open_in(folder).json()["id"]==saved.json()["id"]
    assert open_in(folder,**{"X-Version-Base":first}).status_code==422
    assert not open_in("없는 공간").is_success
    shared=a.post(LUNA+"/workspaces",json={"title":"공동 편집"}).json()["name"]
    assert a.post(API+"/bind",json={"workspace":shared}).is_success
    assert open_in(shared).status_code==409


def test_tree_visibility_and_file_invite_rollback(browsers, site):
    a, b = browsers(), browsers()
    register(a, EMAIL)
    register(b, SECOND)
    base = LUNA + "/workspaces"
    parent = a.post(base, json={"title": "사업"}).json()["name"]
    child = {"title": "초안", "parent": parent}
    assert b.post(base, json=child).status_code == 404
    assert b.get(base).json() == []
    sub = a.post(base, json=child).json()["name"]
    assert a.request("DELETE", base, json={"workspace": parent}).status_code == 409
    assert a.put(base, json={"workspace": parent, "title": "계획"}).is_success
    assert next(s for s in a.get(SOLAR + "/workspaces").json() if s["name"] == sub)["parent"] == parent
    source = upload(a, "file.txt", "draft", sub)
    body = {"source": source, "invitation": {"email": "missing@example.org", "role": "edit"}}
    assert a.post(API + "/bind", json=body).status_code == 404
    assert a.get(API).json() == []
    team = a.post(API + "/bind", json={"workspace": parent}).json()["team"]
    invite(a, b, API + "/" + team, "view")
    assert [t["id"] for t in b.get(API).json()] == [team]
    body["invitation"]["email"] = SECOND
    assert a.post(API + "/bind", json=body).is_success
    pending = [t for t in b.get(API).json() if not t["joined"]]
    assert [t["kind"] for t in pending] == ["file"]
    assert pending[0].get("location") is None
    assert next(t["location"] for t in a.get(API).json() if t["kind"] == "file") == "초안"


def test_scoped_invitation_link(browsers, site, monkeypatch):
    a, b, c = browsers(), browsers(), browsers()
    for client, email in [(a, EMAIL), (b, SECOND), (c, "third@example.org")]:
        register(client, email)
    src = upload(a, "one.txt", "only")
    upload(a, "other.txt", "private")
    invitation = a.post(API+"/bind", json={"source":src, "linkRole":"edit"}).json()
    path = API+"/"+invitation["team"]
    redeem = API+"/redeem-link"
    link = path+"/invite-link"
    assert b.post(link, json={}).status_code == 404
    status = path+"/invite-status"
    assert b.post(status, json={}).status_code == 404
    assert a.post(status,json={}).json()==dict(active=True, matches=False, role="edit", expires=invitation["expires"])
    assert b.post(redeem,json=dict(invitation,accept=False)).json()["title"]=="one.txt"
    assert b.get(path).status_code == 404
    assert a.delete(link).is_success
    assert a.post(status,json={}).json()==dict(active=False, matches=False)
    assert b.post(redeem,json=dict(invitation,accept=True)).status_code == 410
    token = a.post(link, json={}).json()
    fresh = a.post(link, json={}).json()
    assert b.post(redeem,json=dict(token,accept=True)).status_code == 410
    with monkeypatch.context() as patch:
        from galpi import teams
        later = teams.now()+7*86400+1
        patch.setattr(teams, "now", lambda: later)
        assert a.post(status,json={}).json()==dict(active=False, matches=False)
        assert b.post(redeem,json=dict(fresh,accept=True)).status_code == 410
    view=a.post(link,json={"role":"view"}).json()
    assert a.post(status+"?role=view",json={"token":view["token"]}).json()["matches"]
    assert b.post(redeem,json=dict(fresh,accept=True)).is_success
    assert a.post(status+"?role=edit",json={}).json()["accepted"]
    assert "초대 수락" in str(a.get(API+"/notifications").json())
    assert a.post(status+"?role=view",json={}).json()["active"]
    assert a.delete(link+"?role=view").is_success
    assert c.post(redeem,json=dict(view,accept=True)).status_code==410
    assert a.post(status,json={}).json()==dict(active=False, matches=False)
    token = fresh
    assert c.post(redeem,json=dict(token,accept=True)).status_code == 410
    assert b.get(path).json()["role"]=="edit"
    assert [d["name"] for d in b.get(path).json()["docs"]]==["one.txt"]
    assert b.delete(link).status_code==403
    folder = a.post(LUNA+"/workspaces",json={"title":"공유"}).json()["name"]
    upload(a,"child.txt","in folder",folder)
    team = a.post(API+"/bind",json={"workspace":folder}).json()["team"]
    token = a.post(API+"/"+team+"/invite-link",json={"role":"view"}).json()
    assert c.post(redeem,json=dict(token,accept=True)).is_success
    assert any(event["team"]==team and not event["doc"] and event["kind"]=="초대 수락"
               for event in a.get(API+"/notifications").json())
    assert {t["kind"] for t in c.get(API).json()}=={"workspace","file"}
    assert all(t["role"]=="view" for t in c.get(API).json())


def test_coauthor_guest_scope_and_lifetime(browsers, monkeypatch):
    from types import SimpleNamespace
    from galpi import guest_edit

    a, b, guest = browsers(), browsers(), browsers()
    register(a)
    register(b, SECOND)
    panel = SimpleNamespace(panel={"phase": 3}, store=a.web.work.state.store)
    monkeypatch.setattr(a.web, "team_link", panel)
    monkeypatch.setattr(a.web.work.state, "team_link", panel)
    create = API + "/coauthor"
    assert a.post(create, json={"title": "plan", "invitation": {"email": "unknown@example.org"}}).status_code == 404
    assert not a.get(create).json()
    item = a.post(create, json={"title": "plan", "invitation": {"email": SECOND}}).json()
    assert a.post(create, json={"title": "plan"}).status_code == 409
    assert a.get(create).json()[0]["doc"] == item["doc"]
    assert not b.get(create).json()
    team = API + "/" + item["team"]
    path = team + "/docs/" + item["doc"] + "/guest-link"
    assert b.post(path, json={}).status_code == 404
    grant = b.get(API).json()[0]["grantId"]
    assert b.put(team + "/members/" + grant, json={"action": "accept"}).is_success
    assert b.get(create).json()[0]["doc"] == item["doc"]
    assert b.post(path, json={}).status_code == 403
    assert a.post(path, json={"password": ""}).status_code == 422
    assert a.post(path, json={"password": "      "}).status_code == 422
    def issue(payload):
        result = a.post(path, json=payload).json()
        return dict(doc=result["doc"], token=result["token"])

    old = issue({})
    status=path.replace("guest-link","guest-status")
    state=a.post(status,json={"token":old["token"]}).json()
    assert state["active"] and state["matches"] and state["participants"]==[]
    assert guest_edit.now()+604790 <= state["expires"] <= guest_edit.now()+604800
    viewer=issue({"role":"view","members":True,"download":False})
    assert guest.post("/work/guest",json=dict(viewer,name="손님")).status_code==403
    info=guest.post("/work/guest",json=viewer).json()
    assert info["role"]=="view" and info["members"] and not info["download"]
    current=a.post(status+"/view",json={"token":viewer["token"]}).json()
    endpoint=path+"/view/"+current["linkId"]
    assert a.put(endpoint,json={"days":30}).is_success
    assert guest.post("/work/guest",json=viewer).json()["expires"] > state["expires"]
    assert a.delete(endpoint).is_success
    assert guest.post("/work/guest",json=viewer).status_code==410
    assert b.post(status,json={}).status_code==403
    assert guest.post("/work/guest", json=old).json()["password"] is False
    # An old, still unexpired multi-user link is no longer valid for admission.
    with panel.store.db() as db:
        _, record = guest_edit.read(db, old["doc"], guest_edit.digest(old["token"].encode()))
        record.pop("version")
        record["expires"] = guest_edit.now() + 3600
        guest_edit.write(db, old["doc"], record)
    assert guest.post("/work/guest", json=old).status_code == 410
    assert not a.post(status, json={"token": old["token"]}).json()["active"]
    protected = issue({"password": uuid4().hex})
    assert not a.post(status,json={"token":old["token"]}).json()["matches"]
    assert guest.post("/work/guest", json=old).status_code == 410
    assert guest.post("/work/guest", json=protected).json()["password"] is True
    assert guest.get(team).status_code == 401
    assert guest.get(LUNA + "/files").status_code == 401
    assert guest.get(LUNA + "/chats").status_code == 401
    for _ in range(5):
        assert guest.post("/work/guest", json=dict(protected, name="guest", password="wrong")).status_code == 403
    assert guest.post("/work/guest", json=dict(protected, name="guest", password="wrong")).status_code == 429
    later = guest_edit.now() + 86401
    monkeypatch.setattr(guest_edit, "now", lambda: later)
    assert guest.post("/work/guest", json=protected).json()["password"] is True
    assert a.delete(path).is_success
    assert guest.post("/work/guest", json=protected).status_code == 410
    assert len(a.get(team).json()["members"]) == 2


def test_quick_password_link_is_created_with_document(browsers, monkeypatch):
    from types import SimpleNamespace

    owner, guest = browsers(), browsers()
    register(owner)
    panel = SimpleNamespace(panel={"phase": 3, "origin":"https://editor.example.org"},
                            store=owner.web.work.state.store)
    monkeypatch.setattr(owner.web, "team_link", panel)
    monkeypatch.setattr(owner.web.work.state, "team_link", panel)
    path = API + "/coauthor"
    payload = {"title": "project", "guest": {"password": "short"}}
    assert owner.post(path, json=payload).status_code == 422
    assert owner.get(path).json() == []
    payload["guest"] = {"password": "example-123"}
    result = owner.post(path, json=payload).json()
    hint = result["panelTarget"]
    assert hint["owner"] and hint["team"] == result["team"]
    assert hint["doc"]["id"] == result["doc"] and hint["doc"]["number"] == 1
    assert "token" not in hint and "members" not in hint and not hint["doc"]["opened"]
    assert "token" not in owner.get(path).json()[0]
    link = {"doc": result["doc"], "token": result["token"]}
    assert guest.post("/work/guest", json=link).json()["password"] is True
    assert guest.post("/work/guest", json=dict(link, name="guest")).status_code == 403


def test_upload_coauthor_copy(browsers, monkeypatch):
    from types import SimpleNamespace
    from pathlib import Path
    from galpi import teams

    owner = browsers()
    register(owner)
    store = owner.web.work.state.store
    monkeypatch.setattr(owner.web.work.state, "team_link", SimpleNamespace(panel=True))
    path = API + "/coauthor/upload"
    raw = (Path(teams.__file__).parent / "onedit" / "blank-1.8.0.hwpx").read_bytes()

    def upload(name, data):
        return owner.post(path, data={"title": "copy"}, files={"file": (name, data)})

    assert upload("wrong.hwpx", b"bad").status_code == 422
    assert upload("wrong.hwp", raw).status_code == 422
    protected = owner.post(path, data={"title":"protected", "password":"test-only",
                            "options":'{"role":"view","days":30}'}, files={"file":("sample.hwpx",raw)})
    assert protected.is_success and protected.json()["role"] == "view"
    saved = upload("sample.hwpx", raw).json()
    assert upload("sample.hwpx", raw).status_code == 409
    with store.db() as db:
        doc = teams.document(db, saved["team"], saved["doc"])
        assert doc["name"] == "copy.hwpx"
        assert teams.original(store, teams.source_row(db, saved["doc"], doc["head"])) == raw


def test_personal_and_team_share_one_version_counter_after_rename(browsers):
    from galpi.teams import save
    from tests.galpi.test_editions import add,files
    a,b=browsers(),browsers()
    register(a,EMAIL)
    register(b,SECOND)
    first=add(a,"first.txt","initial")
    from tests.galpi.test_accounts import NAME
    assert a.get(LUNA+"/files/"+first+"/versions").json()[0]["authorName"]==NAME
    second=add(a,"renamed.txt","changed",base=files(a)[first])
    team=a.post(API+"/bind",json={"source":second}).json()["team"]
    invite(a,b,API+"/"+team,"edit")
    doc=b.get(API+"/"+team).json()["docs"][0]["id"]
    result=save(a.web.work.state.store,b.headers["X-Galpi-Workspace"],team,
                "renamed.txt",b"shared",doc,second)
    third=result["source"]
    assert files(a)[third]["version"]==3
    with a.web.db() as db:
        assert db.execute("SELECT number FROM team_versions WHERE source=?",(third,)).fetchone()[0]==3
    fourth=add(a,"newname.txt","personal",base=files(a)[third])
    assert files(a)[fourth]["version"]==4
    assert b.get(API+"/"+team).json()["docs"][0]["head"]==fourth
    assert b.get(API+"/"+team+"/docs/"+doc+"/"+first+"/download").status_code==404


def test_space_contribution(browsers, site):
    a, b = browsers(), browsers()
    register(a, EMAIL)
    register(b, SECOND)
    folder = a.post(LUNA+"/workspaces",json={"title":"합동"}).json()["name"]
    private = upload(a, "same.txt", "private")
    path = API + "/" + a.post(API + "/bind", json={"workspace":folder}).json()["team"]
    grant = invite(a, b, path, "edit")
    policy = a.get(path).json()["policy"]
    assert not policy["contribute"] and not policy["chat"]
    blank = {"title":"new.hwpx"}
    assert b.post(path+"/blank", json=blank).status_code == 403
    policy["contribute"] = True
    assert b.put(path+"/policy",json=policy).status_code == 403
    updated = a.put(path+"/policy",json=policy)
    assert updated.is_success, updated.text
    assert a.put(path+"/policy",json=policy).status_code == 409
    for result in (b.post(path+"/blank",json=blank),
                   b.post(path+"/upload",headers={"x-filename":"same.txt"},content=b"public")):
        assert result.is_success, result.text
        child = API + "/" + result.json()["team"]
        doc = b.get(child).json()["docs"][0]
        assert doc["head"] != private and doc["number"] == 1 and not doc["approved"]
        assert a.get(child).json()["role"] == "owner"
    assert a.put(grant,json={"action":"view"}).is_success
    assert b.post(path+"/blank",json=blank).status_code == 403


def test_scoped_shared_question(browsers, site):
    from tests.galpi.test_account_continuity import say, _thread, action, result

    a, b = browsers(), browsers()
    register(a, EMAIL)
    register(b, SECOND)
    folder = a.post(LUNA+"/workspaces",json={"title":"합동"}).json()["name"]
    team = a.post(API + "/bind", json={"workspace":folder}).json()["team"]
    path = API + "/" + team
    invite(a, b, path, "edit")
    model = site.models[0]
    blocked = dict(text="test",model="luna",auto_tools=True,approve=True,shared_space=team)
    assert b.post(_thread(b,LUNA)+"/send",json=blocked).status_code==403
    a.post(LUNA+"/workspace-note",json={"space":folder,"text":"approved memo","revision":""}).raise_for_status()
    sid = upload(a,"shared.txt","approved shared",folder)
    upload(b,"personal.txt","approved PRIVATE")
    child = API + "/" + next(t["id"] for t in b.get(API).json() if t["id"] != team)
    for c in (a,b):
        c.put(child+"/ai",json=dict(source=sid,enabled=True)).raise_for_status()
    policy = a.put(path+"/policy",json=dict(chat=True,contribute=False,revision="")).json()
    other = upload(a, "different.txt", "approved OUTSIDE")
    other_team = API + "/" + a.post(API+"/bind", json={"source":other}).json()["team"]
    invite(a, b, other_team, "edit")
    for c in (a,b):
        c.put(other_team+"/ai",json=dict(source=other,enabled=True)).raise_for_status()
    model.replies = [action("search_in","find",collection="shared_files",source=None,query="approved"),"ok [S1]"]
    turn = say(b, _thread(b,LUNA), "luna", "approved 검색",shared_space=team)
    found = str(result(model,"find"))
    assert "OUTSIDE" not in str(model.inputs)
    assert "approved shared" in found and "approved memo" in found and "PRIVATE" not in str(model.inputs)
    ref = LUNA + "/turns/" + turn + "/references/1"
    assert b.get(ref).is_success
    policy["chat"] = False
    a.put(path+"/policy",json=policy).raise_for_status()
    assert b.get(ref).status_code in (403,404)


def test_shared_space_revoked_before_first_delta(browsers, site, monkeypatch):
    from tests.galpi.test_account_continuity import _thread

    a, b = browsers(), browsers()
    register(a, EMAIL)
    register(b, SECOND)
    folder = a.post(LUNA+"/workspaces", json={"title":"가상 회의"}).json()["name"]
    team = a.post(API+"/bind", json={"workspace":folder}).json()["team"]
    path = API + "/" + team
    grant = invite(a, b, path, "edit")
    a.put(path+"/policy", json=dict(chat=True, contribute=False, revision="")).raise_for_status()
    model = site.models[0]
    original = model.stream
    model.replies = ["REVOKED_RESULT"]

    async def revoke(*args, **kwargs):
        a.put(grant, json={"action":"remove"}).raise_for_status()
        async for item in original(*args, **kwargs):
            yield item

    monkeypatch.setattr(model, "stream", revoke)
    chat = _thread(b, LUNA)
    body = dict(text="가상 회의", model="luna", auto_tools=True, shared_space=team, approve=True)
    res = b.post(chat+"/send",json=body)
    assert res.is_success and "permissions_changed" in res.text, res.text
    assert "REVOKED_RESULT" not in res.text + b.get(chat).text
    assert b.post(_thread(b,LUNA)+"/send",json=body).status_code == 403
