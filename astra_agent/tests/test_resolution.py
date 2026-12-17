"""Regression checks for actual Solar read shapes, without live calls."""
import asyncio
import time
from types import SimpleNamespace

import pytest

from astra_agent import tools
from astra_agent.tests.test_context import store, scene, prior
from astra_agent.tests.test_execution import Wire, run
from chatnext.materials import ingest
from chatnext.store import dump


def test_citation_number_means_only_that_live_block(store):
    doc = ingest(store, "self", "draft.txt", b"first\nsecond\nthird")
    other = ingest(store, "self", "draft.txt", b"replacement")
    with store.db() as db:
        db.execute("update sources set approved=1")
    _, ev = scene(store, files=[doc])
    slot = ev.tool("read", dict(source=doc, start=2, count=1), dense=False)[0]
    before = ev.refs.copy()
    for n in (5, 10):
        result = ev.tool("read", dict(source=slot["ref"], start=1, count=n))
        assert result == [slot] and result[0]["body"] == "second" and other not in dump(result)
    assert before == ev.refs
    for label, at, length in ((slot["ref"],2,2), ("S0001",1,1), ("S9999",1,1),
                               (slot["ref"],True,1), (slot["ref"],1,31)):
        with pytest.raises((ValueError,PermissionError)):
            ev.tool("read", dict(source=label,start=at,count=length))
    with store.db() as db:
        db.execute("update sources set approved=0 where id=?", (doc,))
    with pytest.raises(PermissionError):
        ev.tool("read",dict(source=slot["ref"],start=1,count=10))


def test_citation_does_not_expose_foreign_duplicate_or_expired_sources(store):
    for owner in ("self","other"):
        doc = ingest(store,owner,"note.txt",b"entry1\nentry2")
        with store.db() as db:
            db.execute("update sources set approved=1 where id=?",(doc,))
            loc=db.execute("select loc from blocks where source=? and n=1",(doc,)).fetchone()[0]
        _,ev=scene(store)
        label=ev.cite(doc,loc,"note.txt")
        args=dict(source=label,start=1,count=3)
        if owner=="self":
            assert ev.tool("read",args)[0]["body"]=="entry1"
            ev.epoch=2
            with pytest.raises(PermissionError):
                ev.tool("read",args)
            ev.epoch=1
            with store.db() as db:
                db.execute("update blocks set loc=? where source=? and n=2",(loc,doc))
        with pytest.raises(PermissionError):
            ev.tool("read",args)


def test_scope_hint_never_opens_a_memory_or_weakens_an_explicit_cap(store):
    _,ev=scene(store,personal=True)
    with store.db() as db:
        db.execute("insert into memories values('Mknown','self','island','global','manual',1,1,9,'experience')")
    access=tools.Access(ev,dict(question="기억 찾아줘",attachments="[]",workspace="project"),
                        SimpleNamespace(web=False,target=None), Wire([]), lambda db:None, time.monotonic()+5)
    for invalid in ("null","Mknown","",False):
        call=dict(name="search",call_id="bad",arguments=dump(dict(collection="memory",query="island",source=invalid)))
        item,event=asyncio.run(access.run(call,0))
        assert event["outcome"]=="invalid_search_source_scope"
        assert not ev.refs and "island" not in item["output"]
    assert ev.tool("search",dict(collection="memory",query="island",source=None),dense=False)[0]["source"]=="Mknown"


def test_revocation_before_first_request_still_finalizes(store):
    wire=Wire(["must not be sent"])
    previous=prior(store,"Tfirst")
    with store.db() as db:
        db.execute("update users set epoch=epoch+1 where id='self'")
    row,events=run(store,previous,wire)
    assert row["status"]=="cancelled" and events[-1][1]["error"]=="permissions_changed"
    assert not wire.calls and not row["answer"]


def test_cited_memory_resolves_one_original_without_renumbering(store):
    _, ev = scene(store, personal=True)
    with store.db() as db:
        db.execute("insert into memories values('Mfirst','self','older','project','manual',1,1,1,'experience')")
        db.execute("insert into memories values('Msecond','self','newer','global','manual',1,1,2,'experience')")
    refs = [ev.cite(k, "record", "confirmed") for k in ("Mfirst", "Msecond")]
    for index, text in ((1, "newer"), (0, "older")):
        result = ev.tool("read", dict(source=refs[index], start=1, count=5))
        assert result["ref"] == refs[index] and result["body"] == text
        assert result["updated"] == index + 1 and result["kind"] == "experience"
    assert len(ev.refs) == 2


@pytest.mark.parametrize("denial", ["disabled", "changed", "epoch", "owner", "scope",
                                    "inactive", "unconfirmed", "deleted", "wrong_location"])
def test_cited_memory_rechecks_access(store, denial):
    _, ev = scene(store, personal=denial != "disabled")
    with store.db() as db:
        db.execute("insert into memories values('Mitem','self','private','project','manual',1,1,20,'experience')")
    ref = ev.cite("Mitem", "answer" if denial == "wrong_location" else "record", "stored")
    mutation = {
        "changed": "update users set personalize=0",
        "epoch": "update users set epoch=epoch+1",
        "owner": "update memories set owner='other'",
        "scope": "update memories set scope='elsewhere'",
        "inactive": "update memories set active=0",
        "unconfirmed": "update memories set confirmed=0",
        "deleted": "delete from memories",
    }
    if denial in mutation:
        with store.db() as db:
            db.execute(mutation[denial])
    with pytest.raises(PermissionError):
        ev.tool("read", dict(source=ref, start=1, count=5))
    assert len(ev.refs) == 1
