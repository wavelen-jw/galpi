"""Host-side compare-and-swap tests. Stub zip is only a transport fixture, never a generated document."""
from io import BytesIO
import json
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from galpi.backend.store import digest, uid
from galpi import shared
from galpi.onedit import checkpoints as desk
from galpi.onedit.policy import Session, ms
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
    other=browsers()
    register(other,SECOND)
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
        assert db.execute("SELECT content FROM galpi_desk").fetchone()[0]==later
        assert not db.execute("SELECT 1 FROM sources").fetchone()
        assert not db.execute("SELECT 1 FROM blocks").fetchone()
        assert not db.execute("SELECT 1 FROM record_vectors").fetchone()
    assert c.delete(LUNA+"/chats/"+s.chat).is_success
    assert not put(c,m2,later).is_success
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
