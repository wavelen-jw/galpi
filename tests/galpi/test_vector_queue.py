"""Immediate upload retrieval and small, owner-scoped inference batches."""

from contextlib import closing
from threading import Event
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from galpi.backend import materials
from galpi.backend.reindex import index_status
from galpi.core.index_resources import cpu_budget, quantum
from galpi.core.indexing import HistoryIndex
from galpi.reading import Reading
from tests.core.test_context import prior, store
from tests.core.test_indexing import dense, drain
from tests.galpi.test_library import view, memo


def upload(store, text, name="plan.txt", owner="self"):
    return materials.ingest(
        store, owner, name, text.encode(), initial_approval=1, defer_vectors=True
    )


def test_cpu_budget_matches_available_cores_and_cuda_profile(monkeypatch):
    monkeypatch.delenv("GALPI_INDEX_CPUS", raising=False)
    monkeypatch.delenv("GALPI_INDEX_BATCH", raising=False)
    monkeypatch.setenv("CHATNEXT_EMBED_BATCH", "8")
    assert cpu_budget(range(16)) == {12, 13, 14, 15}
    assert cpu_budget([3, 5, 6, 7]) == {6, 7}
    assert cpu_budget([7]) == {7}
    assert (quantum(False), quantum(True)) == (2, 8)
    monkeypatch.setenv("GALPI_INDEX_CPUS", "1,2")
    with pytest.raises(ValueError):
        cpu_budget([3, 4])


def test_revision_reuses_only_same_owner_authorized_matching_views(
    store, dense, monkeypatch
):
    calls = []

    def log(texts, role):
        calls.extend(texts)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", log)
    with closing(HistoryIndex(store, recover=True)) as worker:
        drain(worker)

        def send(text, name="plan.txt", owner="self"):
            calls.clear()
            sid = upload(store, text, name, owner)
            worker.submit_file(owner, sid)
            drain(worker)
            with store.db() as db:
                assert not index_status(db, owner, sid)["pending_blocks"]
            assert not worker.errors
            return sid

        old = send("one\ntwo\nthree")
        assert len(calls) == 6
        send("one\nchanged\nthree")
        assert calls == ["plan.txt changed", "changed"]
        send("three\nchanged\none")
        assert not calls
        send("three\nchanged\none", "renamed.txt")
        assert calls == ["renamed.txt three", "renamed.txt changed", "renamed.txt one"]
        send("one", "plan.txt", "other")
        assert calls == ["plan.txt one", "one"]
        with store.db() as db:
            db.execute("UPDATE sources SET approved=0 WHERE id=?", (old,))
        wrong = send("two")
        assert calls == ["plan.txt two", "two"]
        with store.db() as db:
            db.execute("UPDATE blocks SET vec_contract='old' WHERE source=?", (wrong,))
        send("two")
        assert calls == ["plan.txt two", "two"]


def test_foreground_between_views_and_current_then_other_account(
    store, dense, monkeypatch
):
    entered, release = Event(), Event()
    order = []

    def trace(texts, role):
        order.append(texts[0])
        if len(order) == 1:
            entered.set()
            assert release.wait(5)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", trace)
    with (
        closing(HistoryIndex(store, recover=True)) as index,
        ThreadPoolExecutor(2) as pool,
    ):
        store.history_index = index
        drain(index)
        a = upload(store, "one\ntwo\nthree\nfour")
        b = upload(store, "other", "peer.txt", "other")
        c = upload(store, "fresh", "today.txt")
        index.submit_file("self", a)

        def query():
            with index.foreground(None):
                materials.embed(["ask"], "query")

        try:
            assert entered.wait(2)
            index.submit_file("self", c)
            index.submit_file("other", b)
            index.submit_file("self", c, current=True)
            f = pool.submit(query)
            with index.condition:
                assert index.condition.wait_for(lambda: index.readers, 1)
            # No vector exists. Exact reads and in-file search must not join
            # the query wait queue behind an unrelated forward pass.
            ev = view(store)
            hit = ev.tool(
                "search_in", dict(collection="documents", source=c, query="fresh")
            )
            assert hit["passages"][0]["body"] == "fresh"
            assert (
                ev.tool("read", dict(source=c, start=1, count=1))[0]["body"] == "fresh"
            )
        finally:
            release.set()
        f.result(timeout=2)
        drain(index)
        assert order[:7] == [
            "plan.txt one",
            "ask",
            "one",
            "today.txt fresh",
            "fresh",
            "peer.txt other",
            "other",
        ]
        assert index.committed == 6 and not index.errors


def test_pending_edition_exact_body_above_semantic_backlog(store, dense):
    c = materials.contract()
    old = upload(
        store, "\n".join("별마루도서관 일반 공지 " + str(i) for i in range(75))
    )
    with store.db() as db:
        db.execute(
            "UPDATE blocks SET vec_contract=?,vec=? WHERE source=?",
            (c.key, np.ones(c.dim * 2, dtype=np.float32).tobytes(), old),
        )
    latest = upload(store, "별마루도서관 8월 7일 정정")
    foreign = upload(store, "별마루도서관 공개 금지", owner="other")
    with store.db() as db:
        got = materials.ranked(
            db, "self", "별마루도서관", query_vector=np.ones(c.dim, dtype=np.float32)
        )
        assert got[0]["source"] == latest and foreign not in str(got)
        assert (
            materials.ranked(db, "self", "별마루도서관", source=old)[0]["source"] == old
        )
        db.execute("UPDATE sources SET approved=0 WHERE id=?", (latest,))
        assert latest not in str(materials.ranked(db, "self", "별마루도서관"))


def test_restart_resumes_legacy_and_one_query_for_all_collections(
    store, dense, monkeypatch
):
    prior(store, "T1", question="새봄 도서관", answer="기존 초안")
    memo(store, "새봄 도서관 일정 변경")
    sid = upload(store, "새봄 도서관")
    with store.db() as db:
        db.execute("UPDATE blocks SET vec_digest='' WHERE source=?", (sid,))
    with closing(HistoryIndex(store, recover=True)) as index:
        store.history_index = index
        drain(index)
        assert not index.errors
        with store.db() as db:
            assert index_status(db, "self", sid)["ready_blocks"] == 1
            assert db.execute("SELECT count(*) FROM record_vectors").fetchone()[0] == 3
        calls = []

        def tracked(texts, role):
            calls.append(role)
            return dense(texts, role)

        monkeypatch.setattr(materials, "embed", tracked)
        out = view(store, history=True).tool("search", dict(query="새봄 도서관"))
        assert all(
            out["results"][k]["hits"] for k in ("memory", "conversations", "documents")
        )
        assert calls == ["query"]


def test_unread_spreads_first_page_across_ten_large_files(store):
    ids = [
        upload(
            store, "\n".join(f"{i}-{j} " + "가" * 1800 for j in range(30)), f"{i}.txt"
        )
        for i in range(10)
    ]
    reading = Reading({}, [])
    reading.docs = {
        sid: dict(total=30, version=1, status="extracted", seen=set()) for sid in ids
    }
    ev = view(store)
    ev.current_files = ids
    for i in range(30):
        part = reading.read(ev, dict(source="unread", start=1, count=30), None)
        if not i:
            assert {p["source"] for p in part["pages"]} == set(ids)
        reading.record(part)
        assert part["remaining_blocks"] == sum(
            len(p["seen"]) * -1 + 30 for p in reading.docs.values()
        )
        if not part["remaining_blocks"]:
            break
    assert not reading.summary()


def test_legacy_completed_revision_supplies_unchanged_blocks(store, dense, monkeypatch):
    old = materials.ingest(
        store, "self", "plan.txt", b"keep\nbefore", initial_approval=1
    )
    with store.db() as db:
        db.execute("UPDATE blocks SET vec_digest='' WHERE source=?", (old,))
    log = []

    def tracked(texts, role):
        log.extend(texts)
        return dense(texts, role)

    monkeypatch.setattr(materials, "embed", tracked)
    with closing(HistoryIndex(store, recover=True)) as worker:
        drain(worker)
        sid = upload(store, "keep\nafter")
        worker.submit_file("self", sid)
        drain(worker)
        assert worker.errors == 0 and worker.reused == 2
        assert log == ["plan.txt after", "after"]


def test_quiet_burst_respects_ceiling(monkeypatch):
    from galpi.core.index_resources import file_quantum

    monkeypatch.setattr("os.getloadavg", lambda: (0.0, 0.0, 0.0), raising=False)
    monkeypatch.delenv("GALPI_INDEX_BATCH", raising=False)
    monkeypatch.setenv("CHATNEXT_EMBED_BATCH", "8")
    assert file_quantum(2, range(4)) == 4
    assert file_quantum(2, range(2)) == 2
    monkeypatch.setenv("GALPI_INDEX_BATCH", "2")
    assert file_quantum(2, range(4)) == 2


def test_device_check_rejects_shifted_neighbors():
    from scripts.check_embedding_device import compare

    eye = np.eye(4, dtype=np.float32)
    sample = eye, eye, eye
    assert compare(sample, sample)["compatible"]
    assert not compare(sample, (eye, eye[::-1], eye))["compatible"]


def test_scattered_terms_and_older_exact_phrase(store, dense):
    old = materials.ingest(
        store, "self", "plan.txt", "개편 예산 예정".encode(), initial_approval=1
    )
    newer = upload(store, "개편 시범 예산 정정")
    with store.db() as db:
        hits = materials.ranked(db, "self", "개편 예산")
        assert [h["source"] for h in hits][:2] == [old, newer]
        assert materials.ranked(db, "self", "예산 개편")[0]["source"] == newer


def test_balanced_table_refill(store):
    from tests.galpi.test_packing import make
    from galpi.packing import refill

    ids = [
        upload(
            store,
            "구분,점검\n" + "\n".join(f"{i}-{n}," + "점검 " * 70 for n in range(200)),
            f"{i}.csv",
        )
        for i in range(5)
    ]
    run, frames = make(store, ids=ids, question="전체 첨부를 빠짐없이 검토")
    refill(run, frames, {}, {}, 90000)
    docs = Reading(list(frames[-1].items())[0], ids).docs
    counts = [len(d["seen"]) for d in docs.values()]
    assert len(counts) == 5 and min(counts) > 0 and max(counts) - min(counts) <= 3
