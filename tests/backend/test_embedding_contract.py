import numpy as np
import pytest
from galpi.backend import materials
from galpi.backend.embeddings import contract, EmbeddingError
from galpi.backend.reindex import index_status, rebuild
from galpi.backend.store import Store


def test_contract_changes_with_model_and_encoding(monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "kanana")
    monkeypatch.setenv("CHATNEXT_EMBED_LENGTH", "512")
    monkeypatch.setenv("CHATNEXT_EMBED_DIM", "512")
    initial = contract().key
    for key, val in [("LENGTH", "1024"), ("DIM", "1280"), ("DTYPE", "float32")]:
        with monkeypatch.context() as m:
            m.setenv("CHATNEXT_EMBED_" + key, val)
            assert contract().key != initial
    monkeypatch.setenv("CHATNEXT_EMBED_DEVICE", "cuda:1")
    assert contract().key == initial
    monkeypatch.setenv("CHATNEXT_EMBED_DIM", "385")
    with pytest.raises(EmbeddingError):
        contract()


def test_legacy_or_incompatible_blob_is_lexical_only(tmp_path, monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    s = Store(tmp_path)
    sid = materials.ingest(s, "test", "example.txt", b"private passage")
    vec = np.ones(512, np.float32)
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "kanana")
    monkeypatch.setattr(materials, "encoder", lambda: True)
    monkeypatch.setattr(materials, "embed", lambda texts, role: [vec for _ in texts])
    with s.db() as db:
        db.execute("update sources set approved=1 where id=?", (sid,))
        for tag, blob in [
            ("", vec.tobytes()),
            ("old", np.tile(vec, 2).tobytes()),
            (contract().key, vec.tobytes()),
        ]:
            db.execute("update blocks set vec=?,vec_contract=?", (blob, tag))
            assert not materials.ranked(db, "test", "unrelated")
            assert index_status(db, "test")["mode"] == "lexical"
            assert materials.ranked(db, "test", "private")[0]["source"] == sid
        db.execute(
            "update blocks set vec=?,vec_contract=?",
            (np.tile(vec, 2).tobytes(), contract().key),
        )
        assert materials.ranked(db, "test", "unrelated")[0]["source"] == sid


def test_reindex_failure_leaves_checkpoint(tmp_path, monkeypatch):
    import galpi.backend.reindex as ri

    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    s = Store(tmp_path)
    s.identity("demo")
    with s.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
    sid = materials.ingest(s, owner, "two.md", b"one\ntwo")
    with s.db() as db:
        db.execute("update sources set approved=1")
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "kanana")
    monkeypatch.setenv("CHATNEXT_EMBED_BATCH", "1")
    monkeypatch.setattr(ri, "encoder", lambda: True)
    calls = []

    def interrupted(_, rows):
        calls.append(rows)
        if len(calls) == 2:
            raise EmbeddingError("injected failure")
        return [bytes(contract().dim * 8)]

    monkeypatch.setattr(ri, "document_vectors", interrupted)
    with pytest.raises(EmbeddingError):
        rebuild(s, owner)
    with s.db() as db:
        assert index_status(db, owner)["ready_blocks"] == 1
    assert (
        rebuild(s, owner)["updated_blocks"] == 1
        and rebuild(s, owner)["updated_blocks"] == 0
    )
    with s.db() as db:
        db.execute("delete from blocks where source=?", (sid,))
        db.execute("delete from sources where id=?", (sid,))
        assert not materials.excerpt(db, sid, 1, 1)
        assert index_status(db, owner)["approved_blocks"] == 0
