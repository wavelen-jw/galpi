"""Anonymous isolated stores. No network or user data."""
import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from astra_agent import tools
from astra_agent.tests.test_context import scene, store, prior, POLICY
from chatnext.materials import ingest
from chatnext.store import dump


def menu(ev):
    with ev.store.db() as db:
        kinds = ev.collections(db)
    schemas = tools.available(False, ev.personal, kinds)
    return [item["parameters"]["properties"]["collection"]["enum"] for item in schemas
            if item["name"] == "search"]


def find(ev, collection="conversations", source=None):
    return ev.tool("search", dict(collection=collection, source=source, query="cobalt"), dense=False)


def test_only_actual_source_collections_and_no_leaks(store):
    blocked = ingest(store, "self", "withheld.txt", b"cobalt blocked")
    other = ingest(store, "other", "owned.txt", b"cobalt other")
    with store.db() as db:
        db.execute("update sources set approved=1 where id=?", (other,))
    _, ev = scene(store)
    assert menu(ev) == []
    first = prior(store,"Tstart", answer="cobalt from answer")
    prior(store, "Tsibling", first, answer="cobalt bad")
    prior(store, "Tother", owner="other", answer="cobalt bad")
    _, ev = scene(store, first)
    assert menu(ev) == [["conversations"]]
    assert "bad" not in dump(find(ev)) and "from answer" in dump(find(ev))
    with store.db() as db:
        db.execute("insert into withheld values('self',?)", (first,))
    assert menu(ev) == [] and not find(ev)
    assert not ev.refs or {x["source"] for x in ev.refs} == {first}


def test_separate_exact_evidence_never_widens_a_scope(store):
    doc = ingest(store,"self","file.txt",b"cobalt today")
    prev = prior(store, "Tstart", answer="cobalt yesterday")
    with store.db() as db:
        db.execute("update sources set approved=1 where id=?", (doc,))
    _, ev = scene(store, prev)
    assert set(menu(ev)[0]) == {"conversations","documents","outline"}
    assert find(ev,"documents")["passages"][0]["body"] == "cobalt today"
    assert find(ev)[0]["excerpt"] == "cobalt yesterday"
    assert find(ev,"documents",doc)["passages"][0]["source"] == doc
    assert len(find(ev,"conversations",prev)) == 1
    assert not find(ev,"conversations",doc)
    for val in ("null","",0,False):
        with pytest.raises(ValueError):
            find(ev,source=val)
    with pytest.raises(PermissionError):
        find(ev, "available")
    with store.db() as db:
        db.execute("update sources set approved=0")
    assert "documents" not in menu(ev)[0]


def test_destination_is_not_a_prefix_match(store):
    first = prior(store, "Tbase", answer="cobalt correct")
    bad = prior(store, "Telse", first, provider=POLICY.replace("synthetic","synthetic-other"),
                answer="cobalt foreign")
    _, ev = scene(store, bad)
    assert not find(ev, "conversations", bad)
    assert "foreign" not in dump(find(ev))


def test_empty_read_handle_never_defaults_to_a_recent_turn(store):
    _, ev = scene(store, prior(store, "Ttest"))
    for value in ("", " ", "@answer:0-4", "null", None):
        with pytest.raises(ValueError):
            ev.tool("read",dict(source=value, start=1, count=1),dense=False)
    assert not ev.refs


def test_memory_inactive_or_other_scope_has_no_surface(store):
    first = prior(store, "Tbase", answer="cobalt")
    with store.db() as db:
        for mid, owner, scope, active, confirmed in [
            ("yes", "self", "project",1,1), ("out", "self","office",1,1),
            ("pending", "self", "global",0,0), ("revoked","self","global",0,1),
            ("other","other","project",1,1)]:
            db.execute("insert into memories values(?,?,?,?,?,?,?,?,?)",
                       ("M"+mid, owner, "cobalt "+mid, scope, first, confirmed, active, 21,"experience"))
    _, ev = scene(store, first)
    assert "memory" not in menu(ev)[0]
    with pytest.raises(PermissionError):
        find(ev, "memory")
    _, ev = scene(store, first, personal=True)
    assert "memory" in menu(ev)[0]
    r=find(ev,"memory")
    assert [x["source"] for x in r] == ["Myes"]
    with pytest.raises(PermissionError):
        find(ev,"memory","Mout")
    with store.db() as db:
        db.execute("update memories set active=0")
    assert "memory" not in menu(ev)[0] and not find(ev, "memory")


def test_memory_versions_are_not_implicitly_overwritten(store):
    with store.db() as db:
        for mid, ms, text in [("Mhistoric",12,"cobalt historic"),("Mnew",18,"cobalt revised"+" 자료"*360)]:
            db.execute("insert into memories values(?,?,?,?,?,?,?,?,?)",
                       (mid,"self",text,"project","manual",1,1,ms,"experience"))
    _,ev=scene(store,personal=True)
    hits={i["source"]:i for i in find(ev,"memory")}
    assert set(hits)=={"Mhistoric","Mnew"}
    assert hits["Mhistoric"]["user_confirmed"] and hits["Mhistoric"]["updated"]==12
    assert hits["Mnew"]["read_full"]=="Mnew" and hits["Mnew"]["scope"]=="project"
    assert hits["Mnew"]["kind"]=="experience" and hits["Mnew"]["updated"]==18
    body=ev.tool("read",dict(source="Mnew",start=1,count=1))["body"]
    assert len(body)==hits["Mnew"]["chars"] and body.startswith(hits["Mnew"]["excerpt"])
    with store.db() as db:
        db.execute("delete from memories where id='Mnew'")
    assert [i["source"] for i in find(ev,"memory")]==["Mhistoric"]
