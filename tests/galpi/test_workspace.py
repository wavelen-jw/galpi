"""Synthetic ASGI + real file store and tools. Never contact a provider."""
import json

import pytest

from tests.core.test_app import Recorder, send
from galpi import create_app
from tests.galpi.test_application import opened, action, result


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING","lexical")
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES",raising=False)


def chat(c):
    return "/api/chats/"+c.post("/api/chats").json()["id"]


def file(c,name,text,workspace=None,approve=True):
    sid=c.post("/api/files",headers={"x-filename":name},content=text.encode()).json()["id"]
    if workspace is not None:
        assert move(c,sid,"",workspace).is_success
    if approve:
        c.put("/api/files/"+sid+"/permission",json={"enabled":True}).raise_for_status()
    return sid


def move(c,sid,old,new):
    return c.put("/api/files/"+sid+"/workspace",json=dict(workspace=new,previous=old))


def allow(c,name,enabled):
    return c.put("/api/workspaces/discovery",json=dict(workspace=name,enabled=enabled))


def read(src,idx="r"):
    return action("read",idx,source=src,start=1,count=1)


def test_linked_recent_40_before_limit_and_scoped_read(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,_,_,path):
        old=file(c,"plan.txt","AUDIT older portal template","alpha")
        current=file(c,"plan.txt","AUDIT current portal deadline","alpha")
        secret=file(c,"plan.txt","AUDIT hidden counterparty","bravo")
        for i in range(43):
            file(c,f"unrelated-{i}.txt","AUDIT noise "+str(i),"bravo")
        p.replies=[action("search","joint",query="AUDIT"),read(current),
                   action("related","versions",source=old),
                   action("search_in","narrow",query="AUDIT",collection="documents",source=secret),
                   "확인 [S1]"]
        t=send(c,path,"업무자료 확인",workspace=" ALPHA ",history=True)
        first=str(p.inputs[0])
        assert current in first and old in first
        assert "unrelated-" not in str(p.inputs) and "hidden counterparty" not in str(p.inputs)
        assert "AUDIT current" in str(result(p,"joint"))
        assert "AUDIT current" in str(result(p,"r"))
        assert current in str(result(p,"versions"))
        assert secret not in str(result(p,"versions"))
        assert "error" in result(p,"narrow")
        p.replies=[read(secret,"other"),action("related","denied",source=secret),"보류"]
        send(c,chat(c),"별도 확인",workspace="alpha",history=True)
        assert all("error" in result(p,x) for x in ("other","denied"))
        refs=c.get(path).json()["turns"][-1]["refs"]
        assert {ref["source"] for ref in refs}=={old,current}
        link="/api/turns/"+t+"/references/1"
        assert c.get(link).is_success
        assert c.post(path+"/send",json=dict(parent=t,approve=True,files=[secret],text="다른 자료")).status_code==403
        assert move(c,current,"bravo","").status_code==409
        assert move(c,current,"alpha","bravo").is_success
        assert c.get(link).status_code==404
        assert c.get("/api/files/"+current+"/download").content==b"AUDIT current portal deadline"
        p.inputs.clear()
        p.replies=[read(current),"보류"]
        send(c,path,"링크 확인",history=True)
        assert "error" in result(p,"r") and "current portal" not in str(p.inputs)
        assert move(c,current,"bravo","").is_success
        assert not next(r for r in c.get("/api/files").json() if r["id"]==current)["workspace"]


def test_workspace_discovery_opt_in_and_revoke(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,st,owner,path):
        doc=file(c,"plan.txt","WISDOM saved deadline",approve=False)
        t=send(c,path,"WISDOM origin",workspace="alpha",history=True,files=[doc],use_attached=True)
        assert c.get("/api/files").json()[0]["workspace"]=="alpha"
        def probe(scope="",history=True):
            p.inputs.clear()
            p.replies=[read(t),read(doc,"d"),action("search","f",query="WISDOM"),"검토"]
            return send(c,chat(c),"이전에 정한 사항은?",history=history,workspace=scope)
        probe()
        assert "WISDOM origin" not in str(p.inputs) and "WISDOM saved" not in str(p.inputs)
        assert allow(c,"does-not-exist",True).status_code==404
        assert allow(c,"alpha",True).is_success
        probe(history=False)
        assert "WISDOM origin" not in str(p.inputs) and "WISDOM saved" not in str(p.inputs)
        probe("bravo")
        assert "WISDOM origin" not in str(p.inputs) and "WISDOM saved" not in str(p.inputs)
        turn=probe()
        assert "WISDOM origin" in str(result(p,"r"))
        assert "WISDOM saved" in str(result(p,"d"))
        assert "WISDOM" in str(result(p,"f"))
        ref=f"/api/turns/{turn}/references/1"
        assert c.get(ref).is_success
        assert allow(c,"alpha",False).is_success
        assert c.get(ref).status_code==404
        probe()
        assert "WISDOM origin" not in str(p.inputs) and "WISDOM saved" not in str(p.inputs)
        assert c.delete("/api/files/"+doc).is_success
        with st.db() as db:
            assert not db.execute("SELECT 1 FROM galpi_work_files WHERE source=?", (doc,)).fetchone()


def test_links_neither_grant_consent_nor_cross_owner(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,st,owner,path):
        doc=file(c,"unlisted.txt","ONLY_INTERNAL","alpha",False)
        assert c.post(path+"/send",json=dict(text="읽기",workspace="alpha",files=[doc],approve=True)).status_code==403
        p.replies=[read(doc),"대기"]
        send(c,path,"읽기",workspace="alpha")
        assert "error" in result(p,"r")
        assert "ONLY_INTERNAL" not in str(p.inputs) and "unlisted" not in str(p.inputs)
        c.headers["Authorization"]="Bearer "+st.identity("other")
        assert c.get("/api/workspaces").json()==[]
        assert move(c,doc,"alpha","x").status_code==404
        assert allow(c,"alpha",True).status_code==404
        assert c.get("/api/files/"+doc+"/download").status_code==404
        assert c.get("/api/files").json()==[]
        p.inputs.clear()
        p.replies=[read(doc),"대기"]
        send(c,chat(c),"다시",workspace="alpha",history=True)
        assert "error" in result(p,"r")
        assert "ONLY_INTERNAL" not in str(p.inputs)
        c.headers.pop('Authorization')
        assert c.get("/api/workspaces").status_code==401
        assert move(c,doc,"alpha","").status_code==401


def test_withdrawal_mid_tool_stops_followup(tmp_path):
    class Withdraw(Recorder):
        async def stream(self,*a):
            async for value in super().stream(*a):
                if value[0]=="response" and len(self.inputs)==1:
                    with st.db() as db:
                        db.execute("UPDATE sources SET approved=0 WHERE id=?",(doc,))
                        st.invalidate(db,owner)
                yield value
    p=Withdraw()
    with opened(create_app(tmp_path/"a",p)) as (c,st,owner,path):
        doc=file(c,"edition.txt","never send this","alpha")
        p.replies=[read(doc),"wrong"]
        resp=c.post(path+"/send",json=dict(text="조회",approve=True,workspace="alpha"))
        done=json.loads([l[6:] for l in resp.text.splitlines() if l.startswith("data: ")][-1])["value"]
        assert done["status"]!="completed" and len(p.inputs)==1
        assert "never send this" not in str(p.inputs)


@pytest.mark.parametrize("with_editor_links", [False, True])
def test_link_migration_scopes_attachments_and_editor_files_by_owner(tmp_path, with_editor_links):
    from galpi.workspace import _derive_work_files

    with opened(create_app(tmp_path/"links",Recorder())) as (c,st,_,path):
        attached=file(c,"own.txt","SINGLE")
        mixed=file(c,"two.txt","MULTIPLE")
        saved=file(c,"editor.txt","EDITOR")
        first=send(c,path,"one",workspace="a",files=[attached,mixed])
        other=chat(c)
        send(c,other,"two",workspace="b")
        c.headers["Authorization"]="Bearer "+st.identity("other")
        foreign=file(c,"other.txt","OTHER")
        with st.db() as db:
            db.execute("DELETE FROM galpi_work_files")
            # A stale reference from another owner must not confer a workspace.
            db.execute("UPDATE turns SET attachments=? WHERE id=?",
                       (json.dumps([attached,mixed,foreign]),first))
            if with_editor_links:
                for sid in (mixed,saved,foreign):
                    db.execute("INSERT INTO galpi_file_links(source,chat) VALUES(?,?)",
                               (sid,other.rsplit("/",1)[-1]))
            else:
                # Exercise the legacy schema entirely inside this test transaction.
                db.execute("ALTER TABLE galpi_file_links RENAME TO hidden_editor_links")
            _derive_work_files(db)
            expected={attached:"a",mixed:"a"}
            if with_editor_links:
                expected.update({saved:"b",mixed:""})
            assert dict(db.execute("SELECT source,workspace FROM galpi_work_files"))==expected
            db.rollback()


def test_existing_17_links_are_derived_once_and_shared_versions_are_not_global(tmp_path):
    from fastapi.testclient import TestClient
    p=Recorder()
    root=tmp_path/"compat"
    with opened(create_app(root,p)) as (c,st,o,path):
        token=c.headers["authorization"]
        first=file(c,"solo.txt","SINGLE0")
        shared=file(c,"shared.txt","MIXED0")
        send(c,path,"one",workspace="a",files=[first,shared])
        other=chat(c)
        send(c,other,"two",workspace="b",files=[shared])
        # Model an older installation immediately after PostgreSQL schema
        # provisioning, before existing turns have been linked to workspaces.
        with st.db() as db:
            existing=[tuple(t) for t in db.execute("select * from turns order by id")]
            db.execute("DELETE FROM galpi_work_files")
            db.execute("delete from settings where name='galpi.links.v1'")
    app=create_app(root,p)
    with TestClient(app,headers={"Authorization":token}) as c:
        links={d["id"]:d["workspace"] for d in c.get("/api/files").json()}
        assert links=={first:"a",shared:None}
        with app.state.store.db() as db:
            assert existing==[tuple(t) for t in db.execute("select * from turns order by id")]
        p.inputs.clear()
        p.replies=[read(first),read(shared,"s"),"다른 업무"]
        send(c,chat(c),"목록")
        assert first not in str(p.inputs[0]) and shared not in str(p.inputs[0])
        assert "error" in result(p,"r") and "error" in result(p,"s")
        for origin in [path,other]:
            p.inputs.clear()
            send(c,origin,"이어가기")
            assert "MIXED0" in str(p.inputs[0])
        assert move(c,shared,"","b").status_code==409
        assert move(c,shared,None,"b").is_success
        assert move(c,first,"a","").is_success
    with TestClient(create_app(root,p),headers={"Authorization":token}) as c:
        assert {d["id"]:d["workspace"] for d in c.get("/api/files").json()}=={first:"",shared:"b"}


def test_chat_relink_preserves_originals_and_will_not_move_shared_turns(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,st,o,path):
        first=send(c,path,"TODAY-1")
        last=send(c,path,"TODAY-2")
        def change(old,new,id=last):
            return c.put(path+"/workspace",json=dict(previous=old,workspace=new,head=id))
        assert change("","event",first).status_code==409
        assert change("","event").is_success
        assert change("","secondary").status_code==409
        for t in c.get(path).json()['turns']:
            assert t['workspace']=="event" and "TODAY-" in t['question']
        assert change("event","").is_success
        branch=c.post(path+"/branch",json=dict(before=last,explicit=True)).json()['id']
        assert change("","test").status_code==409
        send(c,"/api/chats/"+branch,"another turn")
        assert change("","test").status_code==409
        third=chat(c)
        attached=send(c,third,"private",files=[file(c,"internal.txt","NOATTACH")])
        assert c.put(third+"/workspace",json=dict(previous="",workspace="event",head=attached)).status_code==409
        c.headers["Authorization"]="Bearer "+st.identity("other")
        assert change("","test").status_code==404


def test_discovery_does_not_fill_composer_with_other_scopes(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path / "trial", p)) as (c, _, _, path):
        filing = file(c, "one.txt", "LOCAL ONLY")
        other = file(c, "not_in_prompt.txt", "DISCOVERABLE VALUE", "archive")
        assert allow(c, "archive", True).is_success
        p.replies = [action("search", "joint", query="DISCOVERABLE"), "결과"]
        send(c, path, "찾아봐", history=True)
        assert filing in str(p.inputs[0])
        assert other not in str(p.inputs[0]) and "not_in_prompt.txt" not in str(p.inputs[0])
        assert "DISCOVERABLE VALUE" in str(result(p, "joint"))
        assert "archive" in str(result(p, "joint"))
        p.inputs.clear()
        send(c, chat(c), "안녕하세요", history=True)
        assert len(p.inputs) == 1 and other not in str(p.inputs)


def test_multi_discovery_same_title_follows_pinned_workspace(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path / "editions", p)) as (c, _, _, path):
        old = file(c, "same.txt", "city 2019", "city")
        new = file(c, "same.txt", "city 2026", "city")
        for n in range(12):
            file(c, "same.txt", "rural " + str(n), "rural")
        outside = file(c, "same.txt", "different edition", "rural")
        assert allow(c, "city", True).is_success and allow(c, "rural", True).is_success
        p.replies = [action("related", "versions", source=new), read(outside, "other"), "확인"]
        send(c, path, "이전에 만든 판본", history=True)
        linked = result(p, "versions")
        assert linked["anchor"]["workspace"] == "city"
        assert [r["source"] for r in linked["links"]] == [old]
        assert "different edition" in str(result(p, "other"))
        assert not linked["more"]


def test_chat_link_moves_only_after_explicitly_matching_all_editions(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path / "book", p)) as (c, _, _, path):
        a = file(c, "memo.txt", "ORIGINAL")
        b = file(c, "memo.txt", "REVISION")
        head = send(c, path, "문안", files=[a, b])
        def relabel(before, after):
            return c.put(path + "/workspace", json=dict(previous=before, workspace=after, head=head))
        assert move(c, a, "", "spring").is_success
        assert relabel("", "spring").json()["detail"] == "work_files_need_same_scope"
        assert c.get(path).json()["turns"][0]["workspace"] == ""
        assert move(c, b, "", "spring").is_success
        assert relabel("", "spring").is_success
        assert c.get(path).json()["turns"][0]["attachments"] == [a, b]
        for file_id in (a, b):
            assert move(c, file_id, "spring", "").is_success
        assert relabel("spring", "").is_success
        assert c.get(path).json()["turns"][0]["workspace"] == ""
        assert c.get("/api/files/" + b + "/download").content == b"REVISION"


def test_discovery_explicit_descendants_are_atomic(tmp_path):
    with opened(create_app(tmp_path/"tree",Recorder())) as (c,_,_,_):
        def add(title, parent=None):
            return c.post("/api/workspaces",json={"title":title,"parent":parent}).json()["name"]

        root = add("계획")
        child = add("실행", root)
        leaf = add("보고", child)
        other = add("별도")

        def update(enabled, names):
            return c.put("/api/workspaces/discovery", json=dict(workspace=root, enabled=enabled, descendants=names))

        def active():
            return {s["name"] for s in c.get("/api/workspaces").json() if s["discoverable"]}

        assert allow(c, root, True).is_success and active() == {root}
        assert update(True, [child, other]).status_code == 404 and active() == {root}
        assert update(True, [leaf, child]).is_success and active() == {root, child, leaf}
        assert update(False, [leaf, "missing"]).status_code == 404 and active() == {root, child, leaf}
        assert update(False, [child, leaf]).is_success and not active()
