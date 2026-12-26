"""The first request must retrieve the same authorized excerpts with an empty process cache."""
import os
from uuid import uuid4

import numpy as np
import pytest

from galpi.backend import materials
from galpi.backend.store import Store, digest
from galpi.core import nemotron
from galpi.core.worker import Jobs, Worker
from galpi.writing import passage_index, personal, semantic


@pytest.fixture
def vectors(monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    encoded = []
    q = np.zeros(nemotron.CONTRACT.dim, "<f4")
    q[0] = 1

    def embed(texts, role):
        assert role == "passage"
        encoded.extend(texts)
        return [q * (.95 if "끝 조항" in t else .2) for t in texts]

    monkeypatch.setattr(materials, "embed", embed)
    with nemotron.selected():
        yield q, encoded


def setup(store, q):
    store.history_index = Jobs(store)
    c = materials.contract()
    with store.db() as db:
        db.executescript(personal.SCHEMA)
        db.execute("INSERT INTO users(id,org,token) VALUES('author','org','one'),('reader','org','two')")
        db.execute("INSERT INTO sources(id,owner,name,approved,status) VALUES('doc','author','file',1,'extracted')")
        for n, text in enumerate(["요약", "가"*440 + "나"*440 + "끝 조항"], 1):
            db.execute("""INSERT INTO blocks(source,n,body,vec_contract,vec,vec_digest,vec_plain)
                VALUES('doc',?,?,?,?,?,'')""", (n, text, c.key, q.tobytes() + (.3*q).tobytes(), digest(text.encode())))
        db.executemany("INSERT INTO galpi_writing_skills VALUES(?,?, 'a','b','c','all','','v',100,0)",
                       [("first", "author"), ("second", "reader")])
        db.execute("INSERT INTO galpi_skill_assets VALUES('asset','first',0,'knowledge',1,'file','doc',NULL)")


def retrieve(store, q, skill):
    with store.db() as db:
        assets = personal._assets(db, dict(key=skill, owned=True))
        scores, candidates = semantic.passages(db, assets, q)
    matched = semantic.complete(store, scores, candidates, q)
    return matched[assets[0]["id"]]


def exercise(store, vectors):
    q, encoded = vectors
    setup(store, q)
    expected = retrieve(store, q, "first")
    assert expected == (2, 444) and len(encoded) == 3
    encoded.clear()
    passage_index.schedule(store, "author", skill="first")
    assert not encoded
    worker = Worker(store)
    worker.batch = 1
    assert worker.process() and len(encoded) == 1
    # The first persisted window must not be encoded again during a partial hit.
    encoded.clear()
    assert retrieve(store, q, "first") == expected and len(encoded) == 2
    encoded.clear()
    # A duplicate notification must not restart indexing at the first block.
    passage_index.schedule(store, "author", skill="first")
    worker = Worker(store)
    while worker.process():
        assert not worker.errors
    assert len(encoded) == 2 and "요약" not in encoded
    encoded.clear()
    assert retrieve(store, q, "first") == expected and not encoded
    assert not list(worker._recover())
    with store.db() as db:
        personal._copy_assets(db, "second", dict(key="first", owned=False))
        db.execute("DELETE FROM sources WHERE id='doc'")
        assert not db.execute("SELECT 1 FROM galpi_skill_vectors WHERE kind='source'").fetchone()
        assert db.execute("SELECT count(*) FROM galpi_skill_vectors WHERE vec IS NOT NULL").fetchone()[0] == 4
    assert retrieve(store, q, "second") == expected and not encoded
    with store.db() as db:
        db.execute("UPDATE galpi_skill_vectors SET contract='previous'")
    jobs = list(worker._recover())
    assert len(jobs) == 1 and jobs[0].key == "material:asset"
    store.history_index._enqueue(jobs[0])
    while worker.process():
        assert not worker.errors
    assert len(encoded) == 4 and retrieve(store, q, "second") == expected
    with store.db() as db:
        personal._remove_asset(db, personal._assets(db, dict(key="second", owned=True))[0])
        assert not db.execute("SELECT 1 FROM galpi_skill_vectors").fetchone()


def test_persist_copy_recover_and_delete(tmp_path, vectors):
    exercise(Store(tmp_path), vectors)


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="disposable server only")
def test_pg_persist_copy_recover_and_delete(tmp_path, vectors):
    from galpi.pg_primary import initialize
    from galpi.pg_transfer import postgres, statement
    ns = "galpi_skill" + uuid4().hex
    with postgres() as pg:
        initialize(tmp_path / "pg", pg, ns)
        try:
            exercise(Store(tmp_path / "pg"), vectors)
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))


def test_only_linked_knowledge_and_no_late_commit_after_revocation(tmp_path, vectors, monkeypatch):
    q, encoded = vectors
    store = Store(tmp_path)
    setup(store, q)
    worker = Worker(store)
    link = dict(source="doc", role="knowledge", linked=True)
    passage_index.schedule(store, "reader", draft=[link])
    passage_index.schedule(store, "author", draft=[dict(link, linked=False), dict(link, role="example")])
    assert not worker.process()
    passage_index.schedule(store, "author", draft=[link])
    embed = materials.embed

    def revoke(texts, role):
        with store.db() as db:
            db.execute("UPDATE sources SET approved=0")
        return embed(texts, role)

    monkeypatch.setattr(materials, "embed", revoke)
    assert worker.process() and encoded and not worker.errors
    assert not worker.process() and not list(worker._recover())
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_skill_vectors").fetchone()


def test_copy_does_not_reuse_filename_or_nonmatching_plain_text(tmp_path, vectors):
    q, encoded = vectors
    store = Store(tmp_path)
    setup(store, q)
    with store.db() as db:
        db.execute("UPDATE blocks SET vec_digest='different',vec_plain='=unpublished' WHERE n=1")
        personal._copy_assets(db, "second", dict(key="first", owned=False))
        assert not db.execute("SELECT 1 FROM galpi_skill_vectors").fetchone()
    passage_index.schedule(store, "reader", skill="second")
    worker = Worker(store)
    while worker.process():
        assert not worker.errors
    assert len(encoded) == 4 and "요약" in encoded and "unpublished" not in str(encoded)
    assert retrieve(store, q, "second") == (2, 444) and len(encoded) == 4


def test_embedded_worker_backfills_existing_links_and_preserves_tie_order(tmp_path, vectors, monkeypatch):
    from contextlib import closing
    from dataclasses import replace
    from galpi.backend import embeddings
    from galpi.core.indexing import HistoryIndex
    from tests.core.test_indexing import drain

    q, encoded = vectors
    store = Store(tmp_path)
    # Exercise the same scheduler without initializing the real encoder.
    contract = replace(nemotron.CONTRACT, model="local-synthetic")
    token = embeddings.local_backend.set((contract, lambda: None))
    try:
        setup(store, q)
        with closing(HistoryIndex(store, recover=True)) as index:
            store.history_index = index
            drain(index)
            assert index.errors == 0 and len(encoded) == 3
            assert retrieve(store, q, "first") == (2, 444) and len(encoded) == 3
        # Partial coverage must keep the earlier window first on a tie.
        with store.db() as db:
            db.execute("DELETE FROM galpi_skill_vectors WHERE fingerprint=?", (digest(("가"*440).encode()),))
        monkeypatch.setattr(materials, "embed", lambda texts, role: [q*.95 for _ in texts])
        store.history_index = None
        assert retrieve(store, q, "first") == (2, 0)

        def offline(*args):
            raise embeddings.EmbeddingError("offline")

        monkeypatch.setattr(materials, "embed", offline)
        assert retrieve(store, q, "first") == (2, 444)
    finally:
        embeddings.local_backend.reset(token)
