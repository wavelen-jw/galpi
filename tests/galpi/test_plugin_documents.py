"""Plugin proposals use a fresh personal document or an exact user-selected range."""
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import HTTPException
import pytest

from galpi.backend.store import digest
from galpi.onedit import Bridge
from galpi.onedit.policy import Session, fingerprint, ms
from galpi.shared import Member, library


UID = "b"*32
RUN = "fixtureRun"
LOCAL = dict(documentId="empty",workingCopyId="empty",documentInstanceId="empty",
             mutationRevision=0,hostVersion="local")


@pytest.fixture
def host():
    member = Member(library(UID,"luna"), "luna", {})
    session = Session(member, "chat", 1, "", "", connected=True, web_session="login")
    db, plugins = Mock(), Mock()
    db.execute.return_value.fetchone.return_value = None
    bridge = SimpleNamespace(store=None, get=lambda *args: session)

    def action(name, **kwargs):
        data = dict(sessionId=session.sid, binding=session.current, **kwargs)
        return Bridge.action(bridge, db, member, name, data, plugins)

    session.sync(LOCAL)
    return session, action, plugins, db


def prepare(host):
    session, action, plugins, db = host
    plan = action("plan",kind="create",plugin=RUN,title="회의 안내")
    plugins.authorize_document.assert_called_once_with(db,UID,RUN,"login")
    assert plan["name"] == "회의 안내.hwpx" and session.draft["turn"] is None
    assert RUN not in str(session.draft)
    session.decide(db, dict(method="prepareDocument",binding=LOCAL))
    until = ms()+60_000
    dest = plan["destination"]
    preview = dict(candidateId="preview",bytesHash=digest(b"draft"),destination=dest,
                   replaceDirty=False,expiresAt=until,layout={"pageCount":1},warnings=[])
    preview["previewDigest"] = fingerprint(["preview",LOCAL,preview["bytesHash"],dest,
                                             False,until,preview["layout"],[]])
    with pytest.raises(HTTPException):
        action("review",kind="create",operationId=plan["operationId"],preview=dict(preview,replaceDirty=True))
    grant = action("review",kind="create",operationId=plan["operationId"],preview=preview)
    assert not session.active and not session.permit and RUN not in str(session.review)
    return grant, dest


def test_create_requires_live_approval_without_an_answer(host):
    session, action, plugins, db = host
    grant,dest = prepare(host)
    for invalid in [dict(plugin=RUN,confirmed=False),dict(plugin="other",confirmed=True),dict(confirmed=True)]:
        with pytest.raises(HTTPException):
            action("approve",**grant,**invalid)
    approval = action("approve",**grant,plugin=RUN,confirmed=True)
    assert RUN not in str(approval)
    op = dict(id=grant["operationId"],kind="commitPreparedDocument",phase="authorize-write")
    request = dict(method=op["kind"],operation=op,binding=LOCAL,approval=approval,destination=dest)
    session.decide(db, request)
    with pytest.raises(HTTPException):
        session.decide(db, request)
    session.sync(dict(dest,documentInstanceId="created",mutationRevision=1))
    assert session.active["name"] == "회의 안내.hwpx"
    with pytest.raises(HTTPException):
        action("plan",kind="create",plugin=RUN,title="기존 문서 대체")


def test_revoked_before_approval_does_not_issue_write_grant(host):
    session, action, plugins, db = host
    grant, _ = prepare(host)
    plugins.authorize_document.side_effect = HTTPException(403)
    with pytest.raises(HTTPException):
        action("approve",**grant,plugin=RUN,confirmed=True)
    assert not session.permit and not session.active
    plugins.authorize_document.assert_called_with(db,UID,RUN,"login")


def _review_edit(host):
    session, action, _, db = host
    session.active = dict(name="개인 문서.hwpx",source=None,base=None,turn=None)
    session.current = dict(LOCAL,hostVersion="current",mutationRevision=1)
    snap = dict(snapshotId="snapshot",targetId="target",binding=session.current,selectionRevision=1,
                expiresAt=ms()+90_000,start=0,end=3,sourceSha256=digest(b"old"),formatDigest="c"*64)
    params = dict(plugin=RUN,snapshot=snap,hash=digest(b"new"))
    with pytest.raises(HTTPException):
        action("plugin-pin",**params)
    session.decide(db,dict(method="readSelection",binding=session.current))
    action("plugin-pin",**params)
    session.decide(db,dict(method="previewEdits",binding=session.current))
    preview = dict(targetId="target",sourceSha256=snap["sourceSha256"],formatDigest=snap["formatDigest"],
                   before="old",after="new",proposalId="proposal",expiresAt=ms()+60_000,previewDigest="d"*64)
    for bad in (dict(before="changed"),dict(after="other"),dict(targetId="different")):
        with pytest.raises(HTTPException):
            action("review",kind="edit",preview=preview|bad)
    grant = action("review",kind="edit",preview=preview)
    assert not session.permit and RUN not in str(session.edit)
    return grant


@pytest.mark.parametrize("revoked", [False, True])
def test_edit_approval_rechecks_plugin_run(host, revoked):
    session, action, plugins, db = host
    grant = _review_edit(host)
    if revoked:
        plugins.authorize_document.side_effect = HTTPException(403)
    run = RUN if revoked else "differentRun"
    with pytest.raises(HTTPException) as exc:
        action("approve", plugin=run, **grant, confirmed=True)
    assert exc.value.status_code == 403 and not session.permit
    plugins.authorize_document.assert_called_with(db, UID, run, "login")


@pytest.mark.parametrize("stale", [False, True])
def test_edit_binds_selection_replacement_and_version(host, stale):
    session, action, _, db = host
    grant = _review_edit(host)
    if stale:
        session.sync(dict(session.current,mutationRevision=2))
        with pytest.raises(HTTPException):
            action("approve",plugin=RUN,**grant,confirmed=True)
        assert not session.permit
    else:
        approval = action("approve",plugin=RUN,**grant,confirmed=True)
        op = dict(id=grant["operationId"],kind="applyProposal",phase="authorize-write")
        request = dict(method=op["kind"],operation=op,binding=session.current,approval=approval)
        session.decide(db,request)
        with pytest.raises(HTTPException):
            session.decide(db,request)


def test_anonymous_preview_or_shared_member_without_session_is_not_authorized(host):
    session, action, plugins, db = host
    session.web_session = ""
    with pytest.raises(HTTPException):
        action("plan",kind="create",plugin=RUN,title="다른 사용자")
    plugins.authorize_document.assert_not_called()
