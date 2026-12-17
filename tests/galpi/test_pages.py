"""Public tool boundary and exact, scoped continuation, using local synthetic stores."""
import asyncio
import json

import pytest

from tests.core.test_context import prior, read, store
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from tests.galpi.test_library import file, linked, narrower, view
from tests.galpi.test_packing import make, doc


def request(run, name="read", **args):
    call = dict(name=name, call_id="t", arguments=dump(args))
    result, info = asyncio.run(run.access.run(call, 0))
    assert result["call_id"] == "t"
    return json.loads(result["output"])


def test_header_and_next_do_not_change_edition_or_range(store):
    sid = file(store, "same.txt", "\n".join("old " + str(i) for i in range(1, 131)))
    other = file(store, "same.txt", "new")
    run, frames = make(store, ids=[sid, other])
    ref = doc(frames[0])["ref"]
    ask = request(run, source=ref, start=1, count=130)
    assert ask["error"] == "invalid_range" and ask["blocks"] == 130
    rows = []
    while ask.get("next_read"):
        assert ask["next_read"]["source"] == ref
        ask = request(run, **ask["next_read"])
        assert ask["edition"] == 1 and ask["blocks"] == 130 and len(ask["passages"]) <= 30
        assert ask["start"] == len(rows)+1
        rows.extend(ask["passages"])
    assert [p["body"] for p in rows] == ["old " + str(i) for i in range(1, 131)]
    assert all(p["source"] == sid for p in rows)
    assert request(run, source=ref, start=131, count=1)["error"] == "out_of_range"
    assert linked(run.evidence, ref)["anchor"]["source"] == sid
    assert request(run, source=rows[60]["ref"], start=1, count=1)[0]["body"] == "old 61"
    assert request(run, source=rows[60]["ref"], start=2, count=2)["error"] == "invalid_range"
    with pytest.raises(PermissionError):
        narrower(run.evidence, "documents", "old", rows[60]["ref"])


def test_error_not_a_cross_document_search(store):
    sid = file(store, "doc.txt", "same token")
    file(store, "other.txt", "same token")
    run, frames = make(store, ids=[sid])
    for source in (sid[:-1], "S999999", "S0", sid + "xx"):
        value = request(run, "search_in", source=source, query="token", collection="documents")
        assert value["error"] == "source_unavailable" and "token" not in dump(value)
        value = request(run, source=source, start=1, count=50)
        assert value["error"] == "source_unavailable" and "next_read" not in value
    for bad in ("null", " ", None):
        assert "error" in request(run, source=bad, start=1, count=1)
    for a,b in ((0,1),(False,1),(1,True),(1,"30"),(1.2,20)):
        assert request(run, source=sid, start=a, count=b)["error"] == "invalid_range"


@pytest.mark.parametrize("bad", ["title","ambiguous","revoked","owner","deleted","epoch"])
def test_file_ref_fails_closed_on_change(store, bad):
    sid=file(store, "one.md","private value")
    ev=view(store)
    ref=ev.cite(sid,"file","one.md")
    assert read(ev,ref)[0]["body"]=="private value"
    with store.db() as db:
        if bad=="title":ev.refs[0]["title"]="another.md"
        if bad=="ambiguous":db.execute("update blocks set loc='file' where source=?",(sid,))
        if bad=="revoked":db.execute("update sources set approved=0 where id=?",(sid,))
        if bad=="owner":db.execute("update sources set owner='other' where id=?",(sid,))
        if bad=="deleted":db.execute("delete from sources where id=?",(sid,))
        if bad=="epoch":db.execute("update users set epoch=epoch+1")
    for op in (lambda:read(ev,ref),lambda:linked(ev,ref),lambda:narrower(ev,"outline","",ref),
               lambda:ev.tool("_page",dict(source=ref,start=1,count=130))):
        with pytest.raises(PermissionError):
            op()


def test_section_and_turn_positions(store):
    a=file(store,"a.md","# First\nred\nblue\n# Second\ngreen")
    text="☘한글"*550
    head=prior(store,"T1",answer=text)
    run,_=make(store,head,ids=[a])
    sec=narrower(run.evidence, "outline","",a)["sections"][0]
    assert sec["start"]==1 and sec["end"]==3
    page=request(run,source=sec["source"],start=2,count=1)
    assert page["next_read"]==dict(source=sec["source"],start=3,count=1)
    assert "green" not in dump(page)
    assert "next_read" not in request(run,**page["next_read"])
    x=request(run,source="T1@answer:0-900", start=1,count=1)
    y=request(run,**x["next_read"])
    assert x["body"]+y["body"]==text and "next_read" not in y
    assert request(run,source="T1@answer:0-901",start=1,count=1)["error"]=="invalid_range"


def test_tool_byte_limit_preserves_full_blocks_and_only_publishes_visible_refs(store):
    sid=file(store,"wide.txt","\n".join(str(i)for i in range(30)))
    body="가"*2900
    with store.db()as db:
        db.execute("update blocks set body=? where source=?", (body,sid))
    run,_=make(store)
    before=len(run.evidence.refs)
    page=request(run,source=sid,start=1,count=30)
    assert limits(page)<=125000 and page["next_read"]["start"]<31
    all_rows=[]
    while True:
        all_rows.extend(page["passages"])
        assert len(run.evidence.refs)==len(all_rows)+before
        if "next_read" not in page:break
        page=request(run,**page["next_read"])
    assert [v["n"] for v in all_rows]==list(range(1,31))
    assert all(v["body"]==body for v in all_rows)
