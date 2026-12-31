"""Exercise commit, lazy fallback, invalidation and races without live user data."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import numpy as np
import pytest
from fastapi.testclient import TestClient

from galpi.core.app import create_app
from galpi.core.indexing import HistoryIndex
from tests.core.test_app import Recorder, send
from tests.core.test_context import prior, scene, store
from galpi.backend import materials


def drain(index):
    with index.condition:
        assert index.condition.wait_for(lambda: not index.pending and not index.busy, 5)


def vectors(st):
    with st.db() as db:
        return [r[0] for r in db.execute("select record from record_vectors order by record")]


@pytest.fixture
def dense(monkeypatch):
    def mock(texts, role):
        return [np.ones(materials.contract().dim, dtype=np.float32) for _ in texts]

    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    monkeypatch.setattr(materials, "encoder", lambda: True)
    monkeypatch.setattr(materials, "embed", mock)
    return mock


def test_done_after_commit_does_not_wait_for_embedding(tmp_path, dense, monkeypatch):
    app = create_app(tmp_path / "private", Recorder())
    st = app.state.store
    entered, release = Event(), Event()

    def block(texts, role):
        with st.db() as db:
            assert db.execute("select status from turns").fetchone()[0] == "completed"
        entered.set()
        assert release.wait(5)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", block)
    with TestClient(app) as client:
        worker = st.history_index
        client.headers["Authorization"] = "Bearer " + st.identity("A")
        chat = "/api/chats/" + client.post("/api/chats").json()["id"]
        try:
            turn = send(client, chat, "문서")
            assert entered.wait(3) and not vectors(st)
        finally:
            release.set()
        drain(worker)
        assert len(vectors(st)) == 2 and all(key.startswith(turn+"@") for key in vectors(st))
    assert not worker.worker.is_alive() and st.history_index is None


@pytest.mark.parametrize("change", ["epoch", "withheld", "deleted"])
def test_revocation_during_background_encode_discards_batch(store, dense, monkeypatch, change):
    entered, release = Event(), Event()

    def block(texts, role):
        entered.set()
        assert release.wait(5)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", block)
    with closing(HistoryIndex(store)) as index:
        index.submit("self", prior(store, "Tfirst"), 1)
        try:
            assert entered.wait(3)
            with store.db() as db:
                if change == "epoch":
                    store.invalidate(db, "self")
                elif change == "withheld":
                    db.execute("insert into withheld values('self','Tfirst')")
                else:
                    db.execute("delete from turns where id='Tfirst'")
        finally:
            release.set()
        drain(index)
        assert not vectors(store) and not index.errors


def test_completed_owner_only_and_search_still_scoped(store, dense):
    with closing(HistoryIndex(store)) as index:
        store.history_index = index
        for key, opts in [("Tother", dict(owner="other")), ("Tbad", dict(status="failed")),
                          ("Tstop", dict(status="cancelled")), ("Tmiss", dict(status="incomplete")),
                          ("Told", dict(epoch=0)), ("Tside", dict(workspace="side")),
                          ("Tpeer", {}), ("Tok", {})]:
            index.submit("self", prior(store, key, **opts), 1)
        drain(index)
        assert len(vectors(store)) == 6
        _, ev = scene(store, "Tok")
        hits = ev.tool("search", dict(collection="conversations", query="text", source=None))
        assert {x["source"] for x in hits} == {"Tok"}
        with store.db() as db:
            store.invalidate(db, "self")
        assert not vectors(store)


def test_cache_reuse_and_fallback_after_index_error(store, dense, monkeypatch):
    calls = []

    def encode(texts, role):
        calls.append(role)
        if len(calls) == 1:
            raise RuntimeError
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", encode)
    with closing(HistoryIndex(store)) as index:
        store.history_index = index
        index.submit("self", prior(store, "T1"), 1)
        drain(index)
        assert index.errors == 1 and not vectors(store)
        _, ev = scene(store, "T1")
        assert ev.tool("search", dict(collection="conversations", query="ask", source=None))
        assert len(vectors(store)) == 2
        index.submit("self", "T1", 1)
        drain(index)
        assert calls == ["passage", "query", "passage"]


def test_foreground_sees_commit_without_duplicate_work(store, dense, monkeypatch):
    calls = []
    entered, release = Event(), Event()

    def block(texts, role):
        calls.append(role)
        if role == "passage":
            entered.set()
            assert release.wait(5)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", block)
    with closing(HistoryIndex(store)) as index, ThreadPoolExecutor(1) as pool:
        store.history_index = index
        index.submit("self", prior(store, "T1"), 1)
        _, ev = scene(store, "T1")
        args = dict(collection="conversations", query="ask", source=None)
        try:
            assert entered.wait(3)
            task = pool.submit(ev.tool, "search", args)
            assert ev.tool("search", args, dense=False)
            with index.condition:
                assert index.condition.wait_for(lambda: index.readers == 1, 1)
        finally:
            release.set()
        assert task.result(timeout=3)
        assert calls == ["passage", "query"]


def test_keyword_only_and_queue_overflow_do_not_drop_turns(store):
    with closing(HistoryIndex(store)) as worker:
        prior(store, "Tfirst")
        with worker.condition:
            for _ in range(130):
                worker.submit("self", "Tfirst", 1)
            assert worker.dropped == 2
        drain(worker)
        assert not vectors(store) and not worker.errors
        assert scene(store, "Tfirst")[1].tool(
            "search", dict(collection="conversations", query="ask", source=None))


def test_closed_worker_and_cancelled_search(store, dense):
    def cancelled():
        raise TimeoutError

    with closing(HistoryIndex(store)) as worker:
        with worker.condition:
            worker.encoding = True
        try:
            with pytest.raises(TimeoutError):
                with worker.foreground(cancelled):
                    pytest.fail("cancelled reader admitted")
            assert worker.readers == 0
        finally:
            with worker.condition:
                worker.encoding = False
    worker.submit("self", prior(store, "Tclosed"), 1)
    assert not worker.pending and not vectors(store)


def test_long_saved_turn_same_offsets_and_no_indexing_failed_response(store, dense):
    from tests.core.test_execution import Wire, run
    from galpi.backend.history import records

    with closing(HistoryIndex(store)) as worker:
        store.history_index = worker
        tid = prior(store, "Tlong", answer="문장." * 710 + "\n## 다른 부분\n끝")
        worker.submit("self", tid, 1)
        drain(worker)
        with store.db() as db:
            source = db.execute("select * from turns where id=?", (tid,)).fetchone()
        expected = sorted(r["id"] for r in records([source]))
        assert len(expected) > 3 and vectors(store) == expected
        row, _ = run(store, tid, Wire([""]))
        assert row["status"] != "completed"
        drain(worker)
        assert vectors(store) == expected


@pytest.mark.parametrize("change", ["revoke", "delete", "epoch"])
def test_file_ready_before_vectors_and_recheck_before_commit(store, dense, monkeypatch, change):
    from galpi.backend import reindex
    entered, release = Event(), Event()

    def paused(texts, role):
        entered.set()
        assert release.wait(5)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", paused)
    monkeypatch.setattr(reindex, "encoder", lambda: True)
    with closing(HistoryIndex(store, recover=True)) as index:
        drain(index)
        source = materials.ingest(store, "self", "reference.txt", b"harbor pilot data",
                                  defer_vectors=True, initial_approval=1)
        index.submit_file("self", source)
        try:
            assert entered.wait(3)
            with store.db() as db:
                assert reindex.index_status(db, "self", source)["pending_blocks"] == 1
                records = materials.ranked(db, "self", "harbor", dense=False)
                assert [r["source"] for r in records] == [source]
                if change == "delete":
                    db.execute("DELETE FROM blocks WHERE source=?", (source,))
                    db.execute("DELETE FROM sources WHERE id=?", (source,))
                elif change == "revoke":
                    db.execute("UPDATE sources SET approved=0 WHERE id=?", (source,))
                else:
                    store.invalidate(db, "self")
        finally:
            release.set()
        drain(index)
        with store.db() as db:
            assert not db.execute("SELECT 1 FROM blocks WHERE source=? AND vec IS NOT NULL", (source,)).fetchone()
            if change == "revoke":
                assert not materials.ranked(db, "self", "harbor", dense=False)
                db.execute("UPDATE sources SET approved=1 WHERE id=?", (source,))
        if change != "delete":
            index.submit_file("self", source)
            drain(index)
            with store.db() as db:
                assert reindex.index_status(db, "self", source)["ready_blocks"] == 1
        assert not index.errors


def test_record_cache_bounded_queries_and_unique_writes(store, dense, monkeypatch):
    row = dict(id="same", title="title", body="body")
    rows = [dict(row, id=str(i)) for i in range(129)]
    with store.db() as db:
        execute = db.execute
        reads = []

        def count(sql, params=()):
            if "from record_vectors" in sql.lower():
                reads.append(sql)
            return execute(sql, params)

        monkeypatch.setattr(db, "execute", count)
        written = []
        materials.record_vectors(db, "self", 1, [row] * 30 + rows, written=written)
        assert written == ["same", *(str(i) for i in range(23))]
        assert len(reads) == 2
        reads.clear()
        hits = materials.record_vectors(db, "self", 1, iter(rows), cached_only=True)
        assert set(hits) == set(written[1:]) and len(reads) == 2
        for changed in (dict(row, body="new"), dict(row, turn="T")):
            assert not materials.record_vectors(db, "self", 1, [changed], cached_only=True)
        assert not materials.record_vectors(db, "other", 1, [row], cached_only=True)


def test_reuse_batch_separates_file_names_and_approval(store, dense):
    from galpi.core.block_index import _reuse_batch

    c = materials.contract()
    full = b"a" * (4 * c.dim) + b"b" * (4 * c.dim)
    with store.db() as db:
        for key, name, owner, approved in [
            ("a", "old", "self", 1), ("b", "new", "self", 1),
            ("c", "new", "other", 1), ("d", "new", "self", 0),
        ]:
            db.execute("INSERT INTO sources(id,owner,name,approved) VALUES(?,?,?,?)",
                       (key, owner, name, approved))
            db.execute("INSERT INTO blocks(source,n,vec_digest,vec_contract,vec) VALUES(?,1,?,?,?)",
                       (key, key, c.key, full))
        db.execute("INSERT INTO blocks(source,n,vec_digest,vec_contract,vec) VALUES('a',2,'b',?,?)",
                   (c.key, bytes(len(full))))
        assert _reuse_batch(db, "self", "new", ["a", "b", "c", "d", "e"], c) == {
            "a": full[4*c.dim:], "b": full, "c": None, "d": None, "e": None,
        }
