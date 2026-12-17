"""Look up a document by its file citation without expanding any partial citation."""
import json

import pytest

from astra_agent.tests.test_context import DEST, prior, scene, store
from astra_agent.tools import Sources
from chatnext.materials import ingest


def fresh(st):
    d1 = ingest(st, "self", "동명 문서.md", "# 운영안\n소풍 출발은 동관".encode())
    d2 = ingest(st, "self", "동명 문서.md", "# 운영안\n소풍 출발은 서관".encode())
    denied = ingest(st, "other", "동명 문서.md", "# 운영안\n소풍 출발 비공개".encode())
    with st.db() as db:
        db.execute("update sources set approved=1")
    hist = prior(st, "Tfirst", attachments=json.dumps([d1]))
    _, evidence = scene(st, hist, files=[d2])
    inst = Sources(st, "self", 1, False, False, DEST, hist, "project")
    inst.refs = evidence.refs.copy()
    return inst, d1, d2, denied


@pytest.mark.parametrize("kind", ["documents", "outline"])
def test_exact_file_alias_different_versions_not_blocks(store, kind):
    ev, d1, d2, denied = fresh(store)

    def search(source):
        query = "출발" if kind == "documents" else ""
        return ev.tool("search", dict(collection=kind, source=source, query=query), dense=False)

    found_files = set()
    for i, ref in enumerate(ev.refs[:], 1):
        if ref["location"] != "file":
            with pytest.raises(PermissionError):
                search(f"S{i}")
            continue
        hits = search(f"S{i}")
        assert hits == search(ref["source"]) and ref["source"] in str(hits)
        assert (d2 if ref["source"] == d1 else d1) not in str(hits)
        assert denied not in str(hits)
        found_files.add(ref["source"])
    assert found_files == {d1, d2}
    assert search(d1) != search(d2)
    with pytest.raises(PermissionError):
        search("S9999999")


@pytest.mark.parametrize("why", [
    "revoked", "other", "epoch", "stale", "ambiguous", "foreign", "turn", "section"
])
def test_alias_denied(store, why):
    ev, d1, d2, other = fresh(store)
    ref = ev.refs[0]
    sid = ref["source"]
    assert ref["location"] == "file" and sid in {d1, d2}
    with store.db() as db:
        if why == "revoked":
            db.execute("update sources set approved=0 where id=?", (sid,))
        elif why == "other":
            ref["source"] = other
        elif why == "epoch":
            db.execute("update users set epoch=2")
        elif why == "stale":
            ref["title"] = "새 제목"
        elif why == "ambiguous":
            db.execute("update blocks set loc='file' where source=?", (sid,))
        elif why == "foreign":
            ref["source"] = "Dmissing"
        elif why == "turn":
            ref["source"] = "Tfirst"
        elif why == "section":
            ref["location"] = "section"
    for kind in ("documents", "outline"):
        with pytest.raises(PermissionError):
            ev.tool("search", dict(collection=kind, source="S1", query="출발"), dense=False)


def test_literal_scope_and_disabled_memory_preserved(store):
    ev, *_ = fresh(store)
    with pytest.raises(ValueError):
        ev.tool("search", dict(collection="documents", source="null", query="출발"), dense=False)
    with pytest.raises(PermissionError):
        ev.tool("search", dict(collection="memory", source="S1", query="출발"), dense=False)
    with pytest.raises(PermissionError):
        ev.tool("read", dict(source="S1", start=1, count=1), dense=False)
