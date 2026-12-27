"""Ordinary file indexing and skill retrieval share exact, authorized windows."""
from collections import Counter

import numpy as np
import pytest

from galpi.backend import materials
from galpi.backend.store import Store, digest
from galpi.core import nemotron
from galpi.core.indexing import BACKFILL
from galpi.core.worker import Jobs, Worker
from galpi.writing import passage_index, semantic


@pytest.fixture
def encoder(monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    q = np.zeros(nemotron.CONTRACT.dim, "<f4")
    q[0] = 1
    calls = []

    def embed(texts, role):
        assert role == "passage"
        calls.extend(texts)
        return [q * (.95 if len(t) <= 440 and t.endswith("끝") else .2) for t in texts]

    monkeypatch.setattr(materials, "embed", embed)
    with nemotron.selected():
        yield q, calls


def setup(store):
    with store.db() as db:
        db.execute("INSERT INTO users(id,org,token) VALUES('author','org','fixture')")
    store.history_index = Jobs(store)


def upload(store, name, text):
    source = materials.ingest(store, "author", name, text.encode(), initial_approval=1,
                              defer_vectors=True, reuse_latest=False)
    store.history_index.submit_file("author", source)
    return source


def drain(store):
    worker = Worker(store)
    worker.batch = 1
    for _ in range(64):
        if not worker.process():
            return
        assert not worker.errors
    pytest.fail("index queue did not drain")


def positions(store, source):
    c = materials.contract()
    with store.db() as db:
        rows = db.execute("""SELECT w.n,w.start_pos,w.fingerprint,length(v.vec)
            FROM galpi_block_windows w LEFT JOIN galpi_skill_vectors v
            ON v.kind='source' AND v.item=w.source AND v.fingerprint=w.fingerprint AND v.contract=?
            WHERE w.source=?""", (c.key, source)).fetchall()
    assert all(size == c.dim * 4 for _, _, _, size in rows)
    return {(n, pos): key for n, pos, key, _ in rows}


def paragraph(size):
    # Distinct pieces make a skipped position or a duplicate computation visible.
    return "".join(f"{n:05d}" for n in range(2000))[:size - 1] + "끝"


def exercise(store, encoder):
    q, calls = encoder
    setup(store)
    for size, upfront, total in [(440, 0, 0), (1000, 3, 3), (10000, 2, 16)]:
        name = f"{size}.txt"
        text = paragraph(size)
        calls.clear()
        source = upload(store, name, text)
        drain(store)
        assert calls[:2] == [name + " " + text, text]
        initial = positions(store, source)
        assert len(initial) == len(calls[2:]) == upfront
        if size == 10000:
            assert (1, 0) not in initial
        if upfront:
            assert (1, size - semantic.EXCERPT) in initial
        with store.db() as db:
            similarities = {}
            hit, = materials.ranked(db, "author", "어디", source=source, bounds=(1, 1),
                                    query_vector=q, include_structure=True, similarities=similarities)
            assert hit["source"] == source and hit["n"] == 1
            assert materials.model_passage(hit, preview=640)["body"].endswith("끝")
            assert similarities[source, 1] == pytest.approx(.95)
            assert not materials.ranked(db, "reader", "어디", source=source, query_vector=q)
            assert not materials.ranked(db, "author", "어디", bounds=(2, 3), query_vector=q)
            asset = dict(source=source, material=None, id="asset")
            sample = semantic._sample(db, asset, materials.contract(), 1)
            required = {pos: digest(body.encode()) for pos, body in sample}
            assert len(required) == total and initial.items() <= required.items()
            if upfront < total:
                assert not passage_index.ready(db, "source", source, materials.contract())

        passage_index.schedule(store, "author", draft=[dict(source=source, role="knowledge", linked=True)])
        drain(store)
        assert len(calls) == 2 + total
        assert Counter(calls[2:]) == Counter(body for _, body in sample)
        assert positions(store, source) == required
        with store.db() as db:
            assert passage_index.ready(db, "source", source, materials.contract())
            scores, candidates = semantic.passages(db, [asset], q)
        calls.clear()
        match = semantic.complete(store, scores, candidates, q)
        assert match["asset"] == ((1, size - semantic.EXCERPT) if total else 1)
        assert not calls


def test_upload_then_link_only_fills_missing_windows(tmp_path, encoder):
    exercise(Store(tmp_path), encoder)


def test_upload_budget_is_per_file_and_reuses_an_approved_edition(tmp_path, encoder):
    _, calls = encoder
    store = Store(tmp_path)
    setup(store)
    text = "\n".join(str(n) * 1000 + "끝" for n in range(6))
    source = upload(store, "many.txt", text)
    drain(store)
    sample = positions(store, source)
    assert len(sample) == 3 and len(calls) == 2 * 6 + 3
    assert (6, 1001 - semantic.EXCERPT) in sample
    calls.clear()
    newer = upload(store, "many.txt", text)
    drain(store)
    assert newer != source and positions(store, newer) == sample
    assert not calls
    with store.db() as db:
        db.execute("UPDATE sources SET approved=0 WHERE id=?", (source,))
    assert not positions(store, source) and positions(store, newer) == sample


def test_restart_after_first_upload_window_and_revoke_before_next(tmp_path, encoder):
    _, calls = encoder
    store = Store(tmp_path)
    setup(store)
    source = upload(store, "doc.txt", paragraph(1000))
    worker = Worker(store)
    worker.batch = 1
    assert worker.process() and not worker.errors
    with store.db() as db:
        assert db.execute("SELECT priority FROM index_jobs WHERE kind='windows'").fetchone()[0] == BACKFILL
    assert worker.process() and len(positions(store, source)) == 1
    calls.clear()
    drain(store)
    assert len(calls) == 2 and len(positions(store, source)) == 3

    other = upload(store, "other.txt", paragraph(1200))
    assert worker.process() and not worker.errors
    with store.db() as db:
        db.execute("UPDATE sources SET approved=0 WHERE id=?", (other,))
    calls.clear()
    drain(store)
    assert not calls and not positions(store, other)
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_skill_vectors WHERE item=?", (other,)).fetchone()


def test_shared_positions_cover_ann_filter_and_do_not_replace_exact_hits(tmp_path, encoder, monkeypatch):
    q, _ = encoder
    store = Store(tmp_path)
    setup(store)
    early = upload(store, "plain.txt", "기존 공고")
    other = upload(store, "latest.txt", "서두표식" + paragraph(3900))
    drain(store)
    with store.db() as db:
        block = db.execute("SELECT id FROM blocks WHERE source=?", (early,)).fetchone()[0]
        monkeypatch.setenv("GALPI_PG_SEARCH", "primary")
        monkeypatch.setattr("galpi.pg_search.candidates", lambda *args: [block])
        top, = materials.ranked(db, "author", "다른 표현", limit=1, query_vector=q, include_structure=True)
        assert top["source"] == other
        preview = materials.model_passage(top, preview=1600)
        assert preview["body"].endswith("끝") and preview["span"][0] > 0
        assert "_focus" not in materials.ranked(db, "author", "일반", limit=1, query_vector=q)[0]
        exact, = materials.ranked(db, "author", "기존 공고", limit=1, query_vector=q)
        assert exact["source"] == early
        assert materials.ranked(db, "author", "다른 표현 공", limit=1, query_vector=q)[0]["source"] == other
        assert materials.ranked(db, "author", "공", limit=1, query_vector=q)[0]["source"] == early
        assert materials.ranked(db, "author", "다른 표현 공", limit=1, dense=False)[0]["source"] == early
        opening, = materials.ranked(db, "author", "서두표식", source=other, query_vector=q, include_structure=True)
        assert materials.model_passage(opening, preview=640)["body"].startswith("서두표식")
        db.execute("UPDATE galpi_skill_vectors SET contract='old' WHERE item=?", (other,))
        assert materials.ranked(db, "author", "다른 표현", limit=1, query_vector=q)[0]["source"] == early


def test_ordinary_upload_can_reuse_exact_plain_paragraph_and_recover_positions(tmp_path, encoder):
    _, calls = encoder
    store = Store(tmp_path)
    setup(store)
    text = paragraph(1000)
    upload(store, "plain.txt", text[-440:])
    drain(store)
    calls.clear()
    sid = upload(store, "long.txt", text)
    drain(store)
    assert len(calls) == 4 and text[-440:] not in calls
    initial = positions(store, sid)
    with store.db() as db:
        db.execute("DELETE FROM galpi_block_windows WHERE source=?", (sid,))
    calls.clear()
    for job in Worker(store)._recover():
        store.history_index._enqueue(job)
    drain(store)
    assert not calls and positions(store, sid) == initial


def test_more_than_one_page_of_windows_and_detached_copy_do_not_leak(tmp_path, encoder):
    q, _ = encoder
    store = Store(tmp_path)
    setup(store)
    text = paragraph(10000)
    sid = upload(store, "large.txt", text)
    drain(store)
    with store.db() as db:
        db.execute("DELETE FROM galpi_block_windows")
        db.execute("DELETE FROM galpi_skill_vectors")
        for pos in range(130):
            key = digest(text[pos:pos+440].encode())
            db.execute("INSERT INTO galpi_block_windows(source,n,start_pos,fingerprint) VALUES(?,1,?,?)",
                       (sid, pos, key))
            for kind, score in (("source", .1 if pos < 129 else .7), ("material", .99)):
                db.execute("INSERT INTO galpi_skill_vectors(kind,item,fingerprint,contract,vec) VALUES(?,?,?,?,?)",
                           (kind, sid, key, materials.contract().key, (q * score).tobytes()))
        checks, sims = [], {}
        hit, = materials.ranked(db, "author", "test", query_vector=q, similarities=sims, include_structure=True,
                                check=lambda: checks.append(True))
        assert len(checks) >= 2 and sims[sid, 1] == pytest.approx(.7)
        assert hit["_focus"] == 129 + 220


def test_repeated_file_notification_keeps_one_windows_job(tmp_path, encoder):
    _, calls = encoder
    store = Store(tmp_path)
    setup(store)
    source = upload(store, "doc.txt", paragraph(1000))
    worker = Worker(store)
    assert worker.process()
    store.history_index.submit_file("author", source)
    assert worker.process() and not worker.errors
    with store.db() as db:
        assert db.execute("SELECT kind FROM index_jobs").fetchall() == [("windows",)]
    drain(store)
    assert len(calls) == 5 and len(positions(store, source)) == 3
