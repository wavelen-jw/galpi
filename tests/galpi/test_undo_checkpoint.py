"""An Undo may clean only the exact current draft, never a formal version."""
import pytest
from fastapi import HTTPException

from galpi.backend.store import digest
from galpi.onedit import checkpoints
from tests.galpi.test_checkpoints import draft, meta, put, transport
from tests.galpi.test_accounts import browsers
from tests.galpi.test_website import site
from tests.galpi.test_onedit import fake_export


def test_compare_formal_bytes_before_retiring_a_draft(draft):
    c, bridge, s = draft
    s.observed.add("exportDocument")
    m, _, _ = fake_export(c, s.sid, s.current)
    raw = transport("<p><run><t>가상 자료</t></run></p>")
    m.update(sha256=digest(raw), byteLength=len(raw))
    saved = bridge.persist(s.owner, m, raw)
    sid = saved["hostVersion"]
    compare = dict(exportId="undo-export", hostVersion=sid, sha256=digest(raw))
    with c.web.db() as db:
        s.decide(db,dict(method="acknowledgeSaved",binding=s.current,
                         receipt=dict(exportId=m["exportId"],binding=s.current,sha256=m["sha256"],
                                      newVersion=sid,proof=saved["proof"])))
        def verify(data):
            s.decide(db,dict(method="getState",binding=s.current,comparison=data))
        with pytest.raises(HTTPException):
            verify(compare)
        s.decide(db,dict(method="exportDocument",binding=s.current))
        for changed in (dict(hostVersion="other"),dict(sha256="a"*64)):
            with pytest.raises(HTTPException):
                verify(compare|changed)
        verify(compare)
        assert s.receipt is None
        s.decide(db,dict(method="releaseExport",binding=s.current,exportId=compare["exportId"]))
        with pytest.raises(HTTPException):
            verify(compare)
    # A manual save may arrive before the Undo comparison runs. The SDK
    # cannot acknowledge another save to its existing hostVersion.
    s.observed.add("exportDocument")
    again=dict(m,binding=s.current,exportId="no-op",namedReceipt=True)
    assert bridge.persist(s.owner,again,raw)["hostVersion"]==sid
    with c.web.db() as db:
        s.decide(db,dict(method="releaseExport",binding=s.current,exportId="no-op"))
        assert s.receipt is None
    s.released = s.current
    other = transport("<p><run><t>동일 길이</t></run></p>")
    assert len(raw) == len(other)
    assert put(c, dict(meta(s, other), unchanged=True), other).status_code == 409
    changed = put(c, meta(s, other), other).json()
    assert changed["version"]
    s.released = s.current
    undo = dict(meta(s, raw), unchanged=True)
    assert put(c, dict(undo, ifMatch=None), raw).status_code == 409
    assert put(c, undo, raw).json()["unchanged"]
    assert put(c, undo, raw).json()["version"] is None
    with c.web.db() as db:
        assert not checkpoints.workspace_drafts(db, s.owner)
        assert db.execute("SELECT COUNT(*) FROM sources WHERE owner=?", (s.owner,)).fetchone()[0] == 1
    s.released = s.current
    assert put(c, meta(s, other), other).json()["version"]
    assert put(c, undo, raw).status_code == 409
