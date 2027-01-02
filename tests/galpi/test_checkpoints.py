"""Host-side compare-and-swap tests. Stub zip is only a transport fixture, never a generated document."""
from io import BytesIO
import json
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from galpi.backend.store import digest, uid
from galpi import shared
from galpi.onedit import checkpoints as desk
from galpi.onedit.policy import Session, WIRE, RESTART_KEY, edition, ms
from tests.galpi.test_accounts import browsers, register, SECOND
from tests.galpi.test_website import site, _thread, SOLAR, LUNA


def transport(text):
    buf=BytesIO()
    with ZipFile(buf,"w") as z:
        for name in ["header.xml","section0.xml","content.hpf"]:
            z.writestr("Contents/"+name,text)
    return buf.getvalue()


@pytest.fixture
def draft(browsers):
    c=browsers()
    register(c)
    chat=_thread(c,LUNA).split("/")[-1]
    bridge=c.web.work.state.onedit
    # This fixture injects live Session objects and tests the one-process
    # shutdown handoff. Checkpoint data still goes through PostgreSQL.
    bridge.distributed=False
    with c.web.db() as db:
        o,epoch=db.execute("SELECT owner,u.epoch FROM chats JOIN users u ON u.id=owner WHERE chats.id=?",(chat,)).fetchone()
        member=shared.Member(o,"luna",c.web.models.allowed)
        s=Session(member,chat,epoch,"","",connected=True)
        s.current=dict(documentId="a",documentInstanceId="b",workingCopyId="c",mutationRevision=0,hostVersion="local")
        s.active=dict(name="notice.hwpx",base=None,source=None,turn=None)
        bridge.sessions[s.sid]=s
        desk.attach(db,s,dict(binding=s.current))
    return c,bridge,s


def meta(s,blob):
    return dict(sessionId=s.sid,binding=s.current,slot=s.active["slot"],ifMatch=s.active["head"],
                writeId=uid("nonce"),sha256=digest(blob),byteLength=len(blob))


def put(c,m,blob):
    return c.post(SOLAR+'/onedit/checkpoint',content=blob,headers={
        'Content-Type':'application/octet-stream','x-onedit-export':json.dumps(m)})


def test_explicit_empty_draft_filters_never_list_the_workspace(draft):
    c, _, s = draft
    blob = transport("only the selected slot")
    s.released = s.current
    assert put(c, meta(s, blob), blob).status_code == 200
    with c.web.db() as db:
        slot = s.active["slot"]
        assert [d["slot"] for d in desk.workspace_drafts(db, s.owner)] == [slot]
        assert desk.workspace_drafts(db, s.owner, slot=slot)[0]["slot"] == slot
        assert not desk.workspace_drafts(db, s.owner, slot="")
        assert not desk.workspace_drafts(db, s.owner, source="")
        assert not desk.workspace_drafts(db, s.owner, source="different", slot=slot)


def test_draft_scope_is_not_the_destination_or_another_devices_head(draft):
    from galpi import workspace
    c,bridge,s=draft
    name="검토 문서"
    with c.web.db() as db:
        workspace.create_space(db,s.owner,workspace.WorkspaceCreate(title=name))
    blob=transport("local-only")
    s.released=s.current
    checkpoint=dict(meta(s,blob),context=dict(place=name,scope=name))
    first=put(c,checkpoint,blob).json()["version"]
    viewer=Session(s.owner,s.chat,s.epoch,"","",connected=True,current=s.current)
    def restore():
        with c.web.db() as db:
            doc=dict(destination={},operationId="op",binding=viewer.current)
            return desk.plan(db,viewer,dict(resume=dict(slot=s.active['slot'],version=first)),doc,{})["recovered"]
    assert restore()["location"] == checkpoint["context"]
    update=dict(sessionId=s.sid,binding=s.current,slot=s.active["slot"],ifMatch=first,previous=name,scope="")
    def change(**kwargs):
        return c.post(SOLAR+"/onedit/checkpoint-place",json=dict(update,**kwargs))
    assert change(slot="alien").status_code==403
    assert change(ifMatch="stale").status_code==409
    assert change(scope="다른 계정").status_code==409
    assert change().json()==dict(version=first,scope="")
    assert change().status_code==409
    with c.web.db() as db:
        with pytest.raises(HTTPException):
            desk.restore_check(db,viewer,viewer.draft)
        assert desk.workspace_drafts(db,s.owner)[0]["workspace"]==name
    assert restore()["location"]==dict(place=name,scope="")
    with c.web.db() as db:
        workspace.delete_space(db,s.owner,workspace.WorkspaceKey(workspace=name),bridge.store)
        workspace.create_space(db,s.owner,workspace.WorkspaceCreate(title=name))
    assert restore()["location"]==dict(place=None,scope="")
    s.released=s.current
    later=transport("continued in still-open editor")
    first=put(c,dict(meta(s,later),context=dict(place=name,scope="")),later).json()["version"]
    assert restore()["location"]==dict(place=None,scope="")
    with c.web.db() as db:
        with pytest.raises(HTTPException):
            desk.confirm_location(db,viewer,dict(place=name,scope=name))
        desk.confirm_location(db,viewer,dict(place="",scope=""))
        viewer.active=viewer.draft
        desk.attach(db,viewer,dict(binding=viewer.current))
        assert desk.workspace_drafts(db,s.owner)[0]["workspace"]==""
        assert not db.execute("SELECT 1 FROM sources").fetchone()
        db.execute("DELETE FROM galpi_desk WHERE slot=?",(s.active["slot"],))
        assert not db.execute("SELECT 1 FROM galpi_desk_places").fetchone()


def test_legacy_unknown_draft_distinct_from_unclassified(draft):
    c,bridge,s=draft
    blob=transport("legacy")
    location=dict(place=None,scope=None)
    for context in (None,dict(place="",scope=""),dict(place="",scope="invalid")):
        s.released=s.current
        data=meta(s,blob)
        if context is not None:
            data["context"]=context
            location=dict(place="",scope="" if not context["scope"] else None)
        version=put(c,data,blob).json()["version"]
        viewer=Session(s.owner,s.chat,s.epoch,"","",connected=True,current=s.current)
        with c.web.db() as db:
            doc=dict(destination={},operationId="op",binding=viewer.current)
            restored=desk.plan(db,viewer,dict(resume=dict(slot=s.active['slot'],version=version)),doc,{})["recovered"]
            assert restored["location"]==location
            assert restored["touched"]>0
            assert desk.download(db,viewer,dict(operationId="op")).body==blob


@pytest.mark.parametrize("change", ["none", "expired", "revoked", "pending", "release"])
def test_editor_restart_preserves_only_live_stable_bindings(draft, change):
    c,bridge,s=draft
    proof,cookie="fixture-editor-proof","fixture-editor-cookie"
    s.proof,s.cookie=digest(proof.encode()),digest(cookie.encode())
    s.active['destination']=edition(s.current)
    with c.web.db() as db:
        s.web_session=db.execute("SELECT name FROM settings WHERE starts_with(name,'work.account-session.') AND value LIKE ?",
                                 (str(s.owner).partition('-')[2]+':%',)).fetchone()[0]
    blob=transport('preserved draft')
    s.released=s.current
    assert put(c,meta(s,blob),blob).is_success
    saved_head=s.active['head']
    s.edit={'unrestored':'selection'}
    if change=='pending':
        s.receipt={'unconfirmed':True}
    bridge.suspend()
    bridge.sessions.clear()
    with c.web.db() as db:
        item=db.execute('SELECT value FROM settings WHERE name=?',(RESTART_KEY,)).fetchone()
        if change=='pending':
            assert item is None
        else:
            assert proof not in item[0] and cookie not in item[0] and 'unrestored' not in item[0]
            if change=='expired':
                state=json.loads(item[0]); state['entries'][0]['expires']=ms()-1
                db.execute('UPDATE settings SET value=? WHERE name=?',(json.dumps(state),RESTART_KEY))
            elif change=='revoked':
                db.execute('DELETE FROM settings WHERE name=?',(s.web_session,))
            elif change=='release':
                bridge.release='a'*64
    bridge.resume(c.web.models)
    with c.web.db() as db:
        assert not db.execute('SELECT 1 FROM settings WHERE name=?',(RESTART_KEY,)).fetchone()
        from galpi.backend.objects import draft_bytes
        item = db.execute('SELECT content,sha FROM galpi_desk WHERE slot=?',(s.active['slot'],)).fetchone()
        assert item[0] == len(blob) and draft_bytes(db, *item) == blob
    if change!='none':
        assert s.sid not in bridge.sessions
        return
    restored=bridge.sessions[s.sid]
    assert restored is not s and restored.active['head']==saved_head and restored.edit is None
    request={**WIRE,'origin':bridge.config.host,'sessionId':s.sid,'sessionProof':proof,'method':'getState','binding':s.current}
    assert not bridge.authorize(request,'wrong-cookie')
    assert not bridge.authorize(dict(request,sessionProof='wrong-proof'),cookie)
    assert not bridge.authorize(dict(request,binding=dict(s.current,documentInstanceId='different')),cookie)
    assert bridge.authorize(request,cookie)
    assert c.post(SOLAR+'/onedit/renew',json={'sessionId':s.sid}).is_success
    assert bridge.authorize(dict(request,method='exportDocument'),cookie)
    assert bridge.authorize(dict(request,method='releaseExport',exportId='new-export'),cookie)
    newer=transport('edited after restart')
    assert put(c,meta(restored,newer),newer).is_success


def test_exact_retries_only_and_delete_chat_clears_backup(draft,browsers):
    c,bridge,s=draft
    one=transport('draft')
    m=meta(s,one)
    assert put(c,m,one).status_code==409  # export handle not released
    s.released=s.current
    assert put(c,m,b'changed').status_code==422
    r=put(c,m,one)
    assert r.is_success and put(c,m,one).json()==r.json()
    first=r.json()['version']
    latest=LUNA+"/onedit/workspace-drafts"
    recent=c.post(latest,json={"recent":True}).json()
    assert len(recent)==1 and recent[0]["chat"]==s.chat and recent[0]["version"]==first
    other=browsers()
    register(other,SECOND)
    assert other.post(latest,json={"recent":True}).json()==[]
    assert put(other,m,one).status_code==403
    later=transport('later')
    m2=meta(s,later)
    s.released=s.current
    assert put(c,dict(m2,writeId=m['writeId']),later).status_code==409
    assert put(c,dict(m2,ifMatch=None),later).status_code==409
    assert put(c,dict(m2,binding=dict(m2['binding'],mutationRevision=1)),later).status_code==409
    assert put(c,m2,later).json()['version']!=first
    assert put(c,m,one).status_code==409
    with c.web.db() as db:
        assert len(desk.list_work(db,s.owner,s.chat))==1
        from galpi.backend.objects import draft_bytes
        assert draft_bytes(db, *db.execute("SELECT content,sha FROM galpi_desk").fetchone()) == later
        assert not db.execute("SELECT 1 FROM sources").fetchone()
        assert not db.execute("SELECT 1 FROM blocks").fetchone()
        assert not db.execute("SELECT 1 FROM record_vectors").fetchone()
    assert c.delete(LUNA+"/chats/"+s.chat).is_success
    assert c.post(latest,json={"recent":True}).json()==[]
    assert not put(c,m2,later).is_success
    with c.web.db() as db:
        from galpi.backend.objects import draft_bytes
        assert draft_bytes(db, *db.execute("SELECT content,sha FROM galpi_desk").fetchone()) == later
        assert not desk.list_work(db,s.owner,s.chat)
        deleted=db.execute("SELECT deleted FROM chat_trash WHERE chat=?",(s.chat,)).fetchone()[0]
    c.web.work.state.store.purge_trash(deleted+604800)
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_desk").fetchone()


def test_tied_to_chat_ttl_head_and_storage_hash(draft):
    c,bridge,s=draft
    data=transport('first')
    s.released=s.current
    initial=put(c,meta(s,data),data).json()
    viewer=Session(s.owner,s.chat,s.epoch,"","",connected=True,current=s.current)
    def prepare(db):
        doc=dict(destination={},operationId="op",binding=viewer.current)
        desk.plan(db,viewer,dict(resume=dict(slot=s.active['slot'],version=initial['version'])),doc,{})
    with c.web.db() as db:
        prepare(db)
        restored=desk.download(db,viewer,dict(operationId='op'))
        assert restored.body==data and 'no-store' in restored.headers['cache-control']
        viewer.draft['expiresAt']=ms()-1
        with pytest.raises(HTTPException):
            desk.download(db,viewer,dict(operationId='op'))
        viewer.chat=uid("chat")
        with pytest.raises(HTTPException):
            prepare(db)
        viewer.chat=s.chat
        prepare(db)
    newer=transport('corrected')
    s.released=s.current
    assert put(c,meta(s,newer),newer).is_success
    with c.web.db() as db:
        with pytest.raises(HTTPException):
            desk.download(db,viewer,dict(operationId='op'))
        with pytest.raises(HTTPException):
            desk.restore_check(db,viewer,viewer.draft)


def test_stale_device_cannot_use_earlier_working_copy_for_ai(draft):
    from types import SimpleNamespace
    c, bridge, s = draft
    viewer = Session(s.owner, s.chat, s.epoch, "", "", connected=True,
                     current=s.current.copy(), active=s.active.copy())
    bridge.sessions[viewer.sid] = viewer
    params = SimpleNamespace(onedit=dict(mode='working', sessionId=viewer.sid, binding=viewer.current))
    with c.web.db() as db:
        desk.guard(db, viewer)
    blob = transport("other device")
    s.released = s.current
    assert put(c, meta(s, blob), blob).is_success
    with c.web.db() as db:
        desk.guard(db, s)
        with pytest.raises(HTTPException) as exc:
            bridge.for_model(db, s.owner, s.chat, uid("request"), params, "", "")
        assert (exc.value.status_code, exc.value.detail) == (409, desk.CONFLICT)
        assert not db.execute("SELECT 1 FROM turns WHERE owner=?", (s.owner,)).fetchone()


def test_save_destination_and_identical_export(draft):
    from tests.galpi.test_onedit import fake_export
    c,bridge,s=draft
    s.observed.add("exportDocument")
    m,blob,_=fake_export(c,s.sid,s.current)
    with pytest.raises(HTTPException, match="editor_destination"):
        bridge.persist(s.owner,dict(m,fileName="계획",destination=dict(workspace="없는 공간",shared=False)),blob)
    result=bridge.persist(s.owner,dict(m,fileName="계획",destination=dict(workspace="",shared=False)),blob)
    sid=result["hostVersion"]
    assert result["version"]==1
    s.current=dict(s.current,hostVersion=sid)
    s.active.update(source=sid,base=sid,name=result["name"],head=None,destination=edition(s.current))
    s.receipt=None
    s.observed.add("exportDocument")
    again=bridge.persist(s.owner,dict(m,binding=s.current,exportId="repeat"),blob)
    assert again["hostVersion"]==sid and again["version"]==1
    with c.web.db() as db:
        assert db.execute("SELECT count(*) FROM sources WHERE owner=?",(s.owner,)).fetchone()[0]==1


def test_chat_link_tracks_newest_but_keeps_original(draft):
    from tests.galpi.test_onedit import fake_export
    from tests.galpi.test_editions import files
    c,bridge,s=draft
    s.observed.add("exportDocument")
    m,blob,_=fake_export(c,s.sid,s.current)
    first=bridge.persist(s.owner,dict(m,fileName="업무계획",destination=dict(workspace="",shared=False)),blob)
    sid=first["hostVersion"]
    from urllib.parse import quote
    newer=fake_export(c,s.sid,s.current,padding=1)[1]
    def add(space):
        r=c.post(SOLAR+"/files",headers={"x-filename":quote("업무계획.hwpx")},
                 params={"workspace":space},content=newer)
        r.raise_for_status()
        return r.json()["id"]
    second=add("")
    other=add(c.post(LUNA+"/workspaces",json={"title":"다른 공간"}).json()["name"])
    assert files(c)[other]["version"]==1
    with c.web.db() as db:
        link,=bridge.action(db,s.owner,"list",{"chat":s.chat})
        assert link["id"]==sid and link["version"]==1
        assert link["latest"]["id"]==second and link["latest"]["version"]==2
    s.current=dict(s.current,hostVersion=sid)
    s.active.update(source=sid,base=sid,name=first["name"],head=None,destination=edition(s.current))
    s.receipt=None
    s.observed.add("exportDocument")
    with pytest.raises(HTTPException,match="editor_save_conflict"):
        bridge.persist(s.owner,dict(m,binding=s.current,exportId="repeat"),blob)


def test_repeated_checkpoint_reuses_blob_but_rotates_writer_token(draft):
    from galpi.backend.objects import object_path
    c,bridge,s=draft
    blob=transport("same content")
    s.released=s.current
    first=put(c,meta(s,blob),blob).json()["version"]
    path=object_path(bridge.store.objects,"drafts",digest(blob))
    original=path.stat().st_ino
    s.released=s.current
    second=put(c,meta(s,blob),blob).json()["version"]
    assert first!=second and path.stat().st_ino==original
    path.write_bytes(b"invalid")
    s.released=s.current
    assert put(c,meta(s,blob),blob).is_success
    assert path.read_bytes()==blob


def test_named_copy_during_live_room(draft):
    from tests.galpi.test_onedit import fake_export
    from tests.galpi.test_sharing import API
    from galpi.team_link import Link
    import asyncio
    c,bridge,s=draft
    folder=c.post(LUNA+"/workspaces",json={"title":"업무"}).json()["name"]
    s.observed.add("exportDocument")
    m,data,_=fake_export(c,s.sid,s.current)
    result=bridge.persist(s.owner,dict(m,fileName="사업계획",destination=dict(workspace=folder,shared=False)),data)
    sid=result["hostVersion"]
    s.current=dict(s.current,hostVersion=sid)
    s.active.update(source=sid,base=sid,name=result["name"],head=None,destination=edition(s.current))
    s.receipt=None
    team=c.post(API+"/bind",json={"source":sid}).json()["team"]
    doc=c.get(API+"/"+team).json()["docs"][0]["id"]
    with c.web.db() as db:
        db.execute("UPDATE chats SET title='업무 검토' WHERE id=?",(s.chat,))
        db.execute("INSERT INTO team_rooms(doc,base,reservation,opened,room) VALUES(?,?,?,?,?)",
                   (doc,sid,"reserved",ms(),"live"))
    s.observed.add("exportDocument")
    meta2,data2,_=fake_export(c,s.sid,s.current)
    copy=bridge.persist(s.owner,dict(meta2,fileName="독립 사본",destination=dict(workspace="",shared=False)),data2)
    assert copy["name"]=="독립 사본.hwpx" and copy["hostVersion"]!=sid
    with c.web.db() as db:
        assert db.execute("SELECT head FROM team_docs WHERE id=?", (doc,)).fetchone()[0]==sid
        assert db.execute("SELECT base FROM team_rooms WHERE doc=?", (doc,)).fetchone()[0]==sid


def test_document_draft_discovery_and_room_exclusion(draft,browsers):
    from tests.galpi.test_onedit import fake_export
    from tests.galpi.test_sharing import API
    from galpi.team_link import Link
    import asyncio
    c,bridge,s=draft
    folder=c.post(LUNA+"/workspaces",json={"title":"업무"}).json()["name"]
    s.observed.add("exportDocument")
    m,data,_=fake_export(c,s.sid,s.current)
    result=bridge.persist(s.owner,dict(m,fileName="사업계획",destination=dict(workspace=folder,shared=False)),data)
    sid=result["hostVersion"]
    s.current=dict(s.current,hostVersion=sid)
    s.active.update(source=sid,base=sid,name=result["name"],head=None,destination=edition(s.current))
    s.receipt=None
    team=c.post(API+"/bind",json={"source":sid}).json()["team"]
    doc=c.get(API+"/"+team).json()["docs"][0]["id"]
    with c.web.db() as db:
        db.execute("UPDATE chats SET title='업무 검토' WHERE id=?",(s.chat,))
        db.execute("INSERT INTO team_rooms(doc,base,reservation,opened,room) VALUES(?,?,?,?,?)",
                   (doc,sid,"reserved",ms(),"live"))
    # A formal save refused by the live room must not compete with the
    # shared writer. Reopen the isolated recovery slot in a fresh session.
    blob=transport("<section><p><run><t>TEMP24</t></run></p></section>")
    s.observed.add("exportDocument")
    attempt=dict(sessionId=s.sid,binding=s.current,sha256=digest(blob),byteLength=len(blob),
                 exportId="export24",exportRevision=s.current["mutationRevision"])
    rejected=c.post(LUNA+"/onedit/save",content=blob,headers={
        "content-type":"application/octet-stream","x-onedit-export":json.dumps(attempt)})
    assert rejected.json()["detail"]=="editor_private_recovery", rejected.text
    recovery,=c.post(LUNA+"/onedit/workspace-drafts",json={"recent":True}).json()
    assert recovery["base"] is None and "개인 복구" in recovery["name"]
    assert rejected.json()["recovery"]==recovery and recovery["workspace"]==folder
    assert recovery["originalName"]==result["name"] and recovery["edition"]==1
    viewer=Session(s.owner,s.chat,s.epoch,"","",connected=True,current=dict(s.current,hostVersion="local"))
    with c.web.db() as db:
        desk.plan(db,viewer,dict(resume=dict(slot=recovery["slot"],version=recovery["version"])),
                  dict(destination={},operationId="restore24",binding=viewer.current),{})
        # Old clients provide no search setting. A shared folder alone cannot grant one.
        assert viewer.draft["location"]==dict(place=folder,scope=None)
        assert desk.download(db,viewer,dict(operationId="restore24")).body==blob
        assert db.execute("SELECT head FROM team_docs WHERE id=?",(doc,)).fetchone()[0]==sid
    blob=transport("private")
    s.released=s.current
    assert put(c,meta(s,blob),blob).json()["detail"]=="editor_live_conflict"
    with c.web.db() as db:
        db.execute("DELETE FROM team_rooms WHERE doc=?",(doc,))
    version=put(c,meta(s,blob),blob).json()["version"]
    path=LUNA+"/onedit/workspace-drafts"
    row,=c.post(path,json={"source":sid}).json()
    assert row["documentId"]==doc
    assert row["version"]==version and row["workspace"]==folder and row["chat"]==s.chat
    assert c.post(path,json={}).json()==[row,recovery]
    other=browsers()
    register(other,SECOND)
    assert other.post(path,json={"source":sid}).json()==[]
    # Use the actual entry implementation, without a running upstream. A
    # private draft must block the reservation before any transport is needed.
    link = Link.__new__(Link)
    link.store = bridge.store
    with pytest.raises(HTTPException,match="history_draft"):
        asyncio.run(link.start(team, doc, c.headers["X-Galpi-Workspace"], sid))
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM team_rooms WHERE doc=?", (doc,)).fetchone()
    assert c.post(path,json={}).json()==[row,recovery]


def _formal(draft, *, unfiled=False):
    from tests.galpi.test_onedit import fake_export
    c,bridge,s=draft
    folder="" if unfiled else c.post(LUNA+"/workspaces",json={"title":"보관"}).json()["name"]
    s.observed.add("exportDocument")
    m,blob,_=fake_export(c,s.sid,s.current)
    saved=bridge.persist(s.owner,dict(m,fileName="회의안",destination=dict(workspace=folder,shared=False)),blob)
    sid=saved["hostVersion"]
    s.current=dict(s.current,hostVersion=sid)
    s.active.update(source=sid,base=sid,name=saved["name"],head=None,destination=edition(s.current))
    s.receipt=None
    return sid,folder


def _save(c,s,blob,**extra):
    data=dict(sessionId=s.sid,binding=s.current,sha256=digest(blob),byteLength=len(blob),
              exportId=uid("export"),exportRevision=s.current["mutationRevision"],**extra)
    return c.post(LUNA+"/onedit/save",content=blob,headers={
        "content-type":"application/octet-stream","x-onedit-export":json.dumps(data)})


def test_retired_checkpoint_cannot_be_approved_and_latest_is_openable(draft):
    from galpi.onedit.policy import fingerprint
    from tests.galpi.test_onedit import LOCAL
    c,bridge,s=draft
    sid,folder=_formal(draft)
    blob=transport("pending")
    s.released=s.current
    version=put(c,dict(meta(s,blob),context=dict(place=folder,scope="")),blob).json()["version"]
    viewer=Session(s.owner,s.chat,s.epoch,"","",connected=True,current=LOCAL)
    bridge.sessions[viewer.sid]=viewer
    def post(action,**fields):
        return c.post(LUNA+"/onedit/"+action,json=dict(sessionId=viewer.sid,binding=LOCAL,**fields))
    plan=post("plan",kind="open",resume=dict(slot=s.active["slot"],version=version)).json()
    op=plan["operationId"]
    assert post("checkpoint-open",operationId=op).content==blob
    preview=fingerprint(["onedit-host",2,"1.0","checked-open-v1",viewer.sid,op,LOCAL,plan["file"],plan["expiresAt"]])
    review=post("review",kind="open",operationId=op,
                preview=dict(expiresAt=plan["expiresAt"],previewDigest=preview)).json()
    s.observed.add("exportDocument")
    latest=transport("<section><p><run><t>newer</t></run></p></section>")
    result=_save(c,s,latest).json()
    assert result["version"]==2
    for stale in (post("approve",**review,confirmed=True,context=plan["recovered"]["location"]),
                  post("checkpoint-open",operationId=op)):
        assert stale.status_code==409 and stale.json()["detail"]==desk.CONFLICT
    assert viewer.active is None and viewer.permit is None
    rows=c.post(LUNA+"/account/library/lookup",json=dict(ids=[sid],heads=True)).json()
    assert {d["newest"] for d in rows}=={result["hostVersion"]}
    opened=post("plan",kind="open",source=result["hostVersion"]).json()
    assert opened["file"]["sha256"]==digest(latest) and "recovered" not in opened


@pytest.mark.parametrize("distributed",[False,True])
def test_private_recovery_is_exact_and_preserves_only_valid_settings(
        browsers,monkeypatch,distributed):
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import quote
    from galpi import workspace
    from galpi.onedit import transient
    from tests.galpi.test_onedit import LOCAL
    c=browsers()
    register(c)
    chat=_thread(c,LUNA).split("/")[-1]
    bridge=c.web.work.state.onedit
    # Both modes use PostgreSQL. Only the session handoff differs.
    assert bridge.distributed
    if not distributed:
        bridge.distributed=False
    bridge.models=c.web.models
    folder,scope=[c.post(LUNA+"/workspaces",json={"title":title}).json()["name"] for title in ("보관","검색")]
    name="회의안.hwpx"
    def hwpx(text):
        return transport(f"<section><p><run><t>{text}</t></run></p></section>")
    def upload(text):
        return c.post(LUNA+"/files",headers={"x-filename":quote(name)},params={"workspace":folder},
                      content=hwpx(text)).json()["id"]
    sid=upload("original")
    with c.web.db() as db:
        owner,epoch=db.execute("SELECT owner,u.epoch FROM chats JOIN users u ON u.id=owner WHERE chats.id=?",
                               (chat,)).fetchone()
        s=Session(shared.Member(owner,"luna",c.web.models.allowed),chat,epoch,"","",connected=True,
                  current=dict(LOCAL,hostVersion=sid),active=dict(name=name,base=sid,source=sid,turn=None),
                  observed={"exportDocument"})
        if distributed:
            transient.track(bridge,db,s)
        else:
            bridge.sessions[s.sid]=s
    latest=upload("saved elsewhere")
    assert latest!=sid
    peer=browsers(c.web)
    peer.cookies.update(c.cookies)
    peer.headers["X-Galpi-Workspace"]=c.headers["X-Galpi-Workspace"]
    # Same second, two writers. A repeated export returns the same exact head,
    # a different one gets a different slot and a non-conflicting filename.
    monkeypatch.setattr(desk,"ms",lambda:1798761600000)
    first,second=hwpx("first private edit"),hwpx("second private edit")
    def conflict(client,blob=first,search=scope):
        response=_save(client,s,blob,context=dict(place="",scope=search))
        assert response.status_code==409 and response.json()["detail"]=="editor_private_recovery"
        assert "no-store" in response.headers["cache-control"]
        return response.json()["recovery"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a,b=pool.map(conflict,[c,peer])
    assert a==b and a["source"]==sid and a["base"] is None
    assert a["originalName"]==name and a["edition"]==1 and a["workspace"]==folder
    assert "개인 복구 v1" in a["name"] and "2027-01-01" in a["name"] and a["slot"][-12:] not in a["name"]
    b=conflict(c,second,"not available")
    assert b["slot"]!=a["slot"] and b["name"]!=a["name"]
    assert conflict(c,first,"")==a
    assert c.post(LUNA+"/onedit/workspace-drafts",json={}).json()==[b,a]
    assert [d["originalName"] for d in c.post(LUNA+"/onedit/resume-list",json={"chat":chat}).json()]==[name,name]
    viewer=Session(s.owner,chat,epoch,"","",connected=True,current=LOCAL)
    def reopen(db,row,blob):
        choice={k:row[k] for k in ("slot","version")}
        plan=desk.plan(db,viewer,dict(resume=choice),dict(destination={},operationId="restore",binding=LOCAL),{})
        restored=plan["recovered"]
        assert restored["originalName"]==name and restored["edition"]==1
        assert desk.download(db,viewer,dict(operationId="restore")).body==blob
        return restored["location"]
    with c.web.db() as db:
        assert reopen(db,b,second)==dict(place=folder,scope=None)
        assert reopen(db,a,first)==dict(place=folder,scope=scope)
        assert shared.latest(db,s.owner,name,sid)==latest
        assert db.execute("SELECT count(*) FROM sources WHERE owner=?",(owner,)).fetchone()[0]==2
        assert not db.execute("SELECT 1 FROM blocks WHERE body LIKE '%private edit%'").fetchone()
    with c.web.db() as db:
        workspace.delete_space(db,s.owner,workspace.WorkspaceKey(workspace=scope),bridge.store)
        workspace.create_space(db,s.owner,workspace.WorkspaceCreate(title=scope))
    assert conflict(c)==a
    with c.web.db() as db:
        with pytest.raises(HTTPException,match=desk.CONFLICT):
            desk.restore_check(db,viewer,viewer.draft)
        assert reopen(db,a,first)==dict(place=folder,scope=None)
    other=browsers(c.web)
    register(other,SECOND)
    assert other.post(LUNA+"/onedit/workspace-drafts",json={}).json()==[]
    denied=_save(other,s,first)
    assert denied.status_code==403 and "recovery" not in denied.json()


@pytest.mark.parametrize("mode", ["ask", "edit"])
@pytest.mark.parametrize("change", ["first_save", "stable", "older", "unrelated", "superseded", "revoked", "moved", "deleted"])
def test_member_selection_checks_saved_edition_outside_retrieval(draft, site, mode, change):
    """A saved file is a checkpoint, not an implicit whole-file attachment."""
    from galpi.onedit import transient
    from tests.galpi.test_application import action, result
    from tests.galpi.test_onedit import LOCAL
    c,bridge,s = draft
    path = LUNA+"/chats/"+s.chat
    name = "review.hwpx"

    def upload(private):
        raw = transport(f"<section><p><run><t>선택구절</t></run></p><p><run><t>{private}</t></run></p></section>")
        return c.post(LUNA+"/files", headers={"x-filename":name}, content=raw).json()["id"]

    if change == "first_save":
        # Keep the same live editor and draft slot across local -> formal v1.
        slot = s.active["slot"]
        source, _ = _formal(draft, unfiled=True)
        assert s.active["slot"] == slot and s.current["hostVersion"] == source
    else:
        earlier = upload("unselected_secret_v1")
        current = upload("unselected_secret_v2")
        source = earlier if change == "older" else current
        s.current = dict(LOCAL, hostVersion=source)
        s.active = dict(name="copy.hwpx" if source == earlier else name, source=source,
                        base=None if source == earlier else source, turn=None)
    bridge.distributed = True
    bridge.models = c.web.models
    s.observed.add("readSelection")
    with c.web.db() as db:
        desk.attach(db, s, dict(binding=s.current))
        transient.track(bridge,db,s)

    text = "가상 자료" if change == "first_save" else "선택구절"
    snap = dict(snapshotId="snap", targetId="selected", binding=s.current, selectionRevision=2,
                start=0, end=len(text), expiresAt=ms()+60000,
                sourceSha256=digest(text.encode()), formatDigest=digest(b"style"))
    context = dict(sessionId=s.sid, binding=s.current, mode=mode, snapshot=snap, text=text, transfer=True)
    provider = site.models[0]
    provider.replies = [action("read", "other", source=source, start=1, count=2), "수정구절"]
    stream = provider.stream

    async def during(*args, **kwargs):
        async for event, value in stream(*args, **kwargs):
            if event == "response" and len(provider.inputs) == 1:
                if change == "superseded":
                    assert upload("newer") != source
                elif change == "revoked":
                    with c.web.db() as db:
                        db.execute("UPDATE sources SET approved=0 WHERE id=?", (source,))
                elif change == "unrelated":
                    from galpi.file_access import revoke
                    with c.web.db() as db:
                        revoke(db, s.owner, earlier)
                elif change == "deleted":
                    with c.web.db() as db:
                        db.execute("DELETE FROM sources WHERE id=?", (source,))
                elif change == "moved":
                    folder = c.post(LUNA+"/workspaces", json={"title":"별도 업무"}).json()["name"]
                    from galpi.workspace import connect
                    with c.web.db() as db:
                        connect(db, source, folder)
            yield event, value

    provider.stream = during
    res = c.post(path+"/send", json=dict(text="선택한 글만 확인해", model="luna", approve=True,
                                          auto_tools=True, parent=None, onedit=context))
    res.raise_for_status()
    done = [json.loads(line[6:]) for line in res.text.splitlines() if line.startswith("data: ")][-1]["value"]
    assert text in str(provider.inputs) and "unselected_secret" not in str(provider.inputs)
    if change in ("first_save", "stable", "older", "unrelated"):
        assert done["status"] == "completed" and "error" in result(provider, "other")
    else:
        assert len(provider.inputs) == 1
        assert done["status"] == "cancelled" and done["error"] == "editor_changed"


def test_discard_workspace_drafts_exact_heads_and_owner(draft, browsers):
    c, _, s = draft
    s.released = s.current
    blob = transport("임시본")
    assert put(c, meta(s, blob), blob).is_success
    path = LUNA + "/onedit/workspace-drafts"
    row, = c.post(path, json={}).json()
    item = {k: row[k] for k in ("slot", "version")}
    def discard(client, *items):
        return client.post(path + "-discard", json=dict(items=items))
    other = browsers()
    register(other, SECOND)
    assert discard(other, item).status_code == 409
    assert discard(c, item, item).status_code == 422
    assert discard(c, dict(item, version="old")).status_code == 409
    assert discard(c, item, dict(slot="zzzzzzz", version="absent")).status_code == 409
    assert c.post(path, json={}).json() == [row]
    assert discard(c, item).json() == {"discarded": 1}
    assert c.post(path, json={}).json() == []
    assert discard(c, item).status_code == 409


def test_discard_draft_keeps_formal_version_and_stale_editor_cannot_replace_it(draft):
    c, _, s = draft
    sid, folder = _formal(draft)
    blob = transport("검토 문장")
    s.released = s.current
    version = put(c, dict(meta(s, blob), context=dict(place=folder, scope="")), blob).json()["version"]
    path = LUNA + "/onedit/workspace-drafts"
    ref = dict(slot=s.active["slot"], version=version)
    assert c.post(path+"-discard", json=dict(items=[ref])).is_success
    assert c.post(path, json={}).json() == []
    with c.web.db() as db:
        assert shared.latest(db,s.owner,"회의안.hwpx",sid) == sid
        assert db.execute("SELECT source FROM galpi_desk WHERE slot=?", (ref["slot"],)).fetchone()[0] == sid
    s.released = s.current
    assert put(c, meta(s, blob), blob).status_code == 409


@pytest.mark.parametrize("distributed",[False,True])
def test_renew_diagnostics(draft,distributed,capsys,browsers):
    from galpi.onedit import transient
    c,bridge,s = draft
    ops = c.web.ops
    ops.enabled = True
    bridge.distributed = distributed
    bridge.models = c.web.models
    trace = "d"*24
    other=browsers()
    register(other,SECOND)
    refs = set()
    for cause in ("owner_mismatch","session_expired","connect_timeout","not_connected","session_missing","epoch_changed","ok"):
        s.opened = ms()-65000 if cause=="connect_timeout" else ms()
        s.connected = cause not in ("connect_timeout","not_connected")
        s.expires = ms()-150 if cause=="session_expired" else ms()+60000
        if cause=="epoch_changed":
            s.epoch += 1
        if distributed:
            with c.web.db() as db:
                transient.track(bridge,db,s)
        else:
            bridge.sessions[s.sid]=s
        sid = "PRIVATE_MISSING" if cause=="session_missing" else s.sid
        start = ops.q.qsize()
        caller = other if cause=="owner_mismatch" else c
        res = caller.post(LUNA+"/onedit/renew",json={"sessionId":sid},headers={"X-Galpi-Trace":trace})
        if cause=="epoch_changed":
            s.epoch -= 1
        rows = list(ops.q.queue)[start:]
        assert rows[-1][1:3]==(trace,"onedit.renew.POST")
        data = json.loads(rows[-1][-1])
        if cause=="ok":
            assert res.is_success and not data
            continue
        assert res.status_code==403 and cause not in res.text
        assert data["stage"]==("editor_access" if cause=="epoch_changed" else "editor_session")
        assert data["cause"]==cause and data["sessionStore"]==("database" if distributed else "local")
        assert data["headersMs"]>=0 and data["requestRef"] not in refs
        refs.add(data["requestRef"])
        if cause in ("session_expired","connect_timeout"):
            assert data["overdueMs"]>=100 and data["connected"]==s.connected
            assert res.json()["detail"]=="editor_session"
        if cause!="not_connected":
            assert json.loads(rows[0][-1])["requestRef"]==data["requestRef"]
        captured = str(rows)+capsys.readouterr().err
        assert sid not in captured and str(s.owner) not in captured and "notice.hwpx" not in captured


@pytest.mark.parametrize("distributed",[False,True])
@pytest.mark.parametrize("case",["active", "other_frame", "too_late", "revoked", "pending", "no_binding"])
def test_suspended_tab_only_renews_same_authorized_working_copy(draft, distributed, case):
    from galpi.onedit import transient
    from galpi.onedit.policy import RESUME_WINDOW
    c,bridge,s=draft
    bridge.distributed=distributed
    bridge.models=c.web.models
    with c.web.db() as db:
        s.web_session=db.execute("SELECT name FROM settings WHERE starts_with(name,'work.account-session.') AND value LIKE ?",
                                 (str(s.owner).partition('-')[2]+':%',)).fetchone()[0]
        s.expires=ms()-(RESUME_WINDOW+100 if case=="too_late" else 1410988)
        if case=="revoked":
            s.epoch+=1
        if case=="pending":
            s.receipt={"pending":True}
        if distributed:
            transient.track(bridge,db,s)
    # A different tab starting a new session must not destroy dormant frames.
    if distributed:
        from galpi.onedit.policy import prune_transient
        with c.web.db() as db:
            prune_transient(db)
    else:
        bridge.prune()
    current=dict(s.current,mutationRevision=7)
    if case=="other_frame":
        current["documentInstanceId"]="foreign"
    data={"sessionId":s.sid}
    if case!="no_binding":
        data["resumeBinding"]=current
    response=c.post(LUNA+"/onedit/renew",json=data)
    if case=="active":
        assert response.is_success and response.json()["expiresAt"]>ms()
        assert c.post(LUNA+"/onedit/renew",json={"sessionId":s.sid}).is_success
    else:
        assert response.status_code==403
