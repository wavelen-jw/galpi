from tests.core.test_indexing import dense as dense
from galpi.backend.store import Store
from galpi.vector_pool import estimate, migrate, signature, verify
from tests.core.test_context import store as store


def test_pool(store):
    v = bytes(range(256)) * 8
    with store.db() as db:
        db.execute(
            "INSERT INTO sources(id,owner,name,approved) VALUES('d','self','file',1)"
        )
        db.execute(
            "INSERT INTO blocks(source,n,vec,vec_contract) VALUES('d',1,?,'test')", (v,)
        )
        db.commit()
        before = signature(db.pg)
        assert migrate(db.pg, True)
        assert signature(db.pg) == before
        assert not migrate(db.pg, True)
    with Store(store.root).db() as db:
        # Restart the application connection pool after offline migration.
        assert db.pooled
        assert db.execute("select vec from blocks").fetchone()[0] == v
        db.execute(
            "INSERT INTO blocks(source,n,vec,vec_contract) VALUES('d',2,?,'test')", (v,)
        )
        for payload in (v, v[::-1], v):
            db.execute(
                "insert or replace into record_vectors(owner,record,fingerprint,vec,contract) values(?,?,?,?,?)",
                ("self", "r", "hash", payload, "test"),
            )
            assert db.execute("select vec from record_vectors").fetchone()[0] == payload
            verify(db.pg)
        assert (
            db.pg.execute("SELECT count(*) FROM galpi_vector_pool").fetchone()[0] == 1
        )
        db.execute("DELETE FROM blocks WHERE n=2")
        db.execute("DELETE FROM record_vectors")
        db.commit()
        assert migrate(db.pg, False)
        assert signature(db.pg) == before


def test_editions_revoke_reindex_and_restore(store, dense, monkeypatch, tmp_path):
    from galpi.backend import materials, reindex
    from tests.galpi.test_pg_backup import restored_store

    from galpi.models import Destinations
    from galpi.backend.store import digest

    (store.root / ".galpi").write_text(digest(Destinations.key.encode()))
    ids = [
        materials.ingest(store, "self", "data.txt", body, initial_approval=1)
        for body in (b"first document", b"second document")
    ]
    q = dense(["query"], "query")[0]

    def search(db, owner, sid):
        return materials.ranked(db, owner, "unrelated", source=sid, query_vector=q)

    with store.db() as db:
        before = [search(db, "self", sid) for sid in ids]
        assert all(before)
        stats = estimate(db.pg)
        assert stats["unique"] == 1 and stats["duplicate_bytes"] == 2 * q.nbytes
        migrate(db.pg, True)
    active = Store(store.root)
    with active.db() as db:
        assert [search(db, "self", sid) for sid in ids] == before
        assert not search(db, "other", ids[0])
        assert (
            db.pg.execute("SELECT count(*) FROM galpi_vector_pool").fetchone()[0] == 1
        )
        db.execute("UPDATE sources SET approved=0 WHERE id=?", (ids[0],))
        assert not search(db, "self", ids[0])
        assert search(db, "self", ids[1]) == before[1]
        db.execute("UPDATE blocks SET vec=NULL WHERE source=?", (ids[1],))
        assert not search(db, "self", ids[1])
    monkeypatch.setattr(reindex, "encoder", lambda: True)
    reindex.rebuild(active, "self", only_source=ids[1])
    with active.db() as db:
        assert search(db, "self", ids[1]) == before[1]
        assert not search(db, "self", ids[0])
        saved = signature(db.pg)
    with restored_store(active.root, tmp_path, monkeypatch) as recovered:
        with recovered.db() as db:
            assert db.pooled and signature(db.pg) == saved
            assert not search(db, "self", ids[0])
            assert search(db, "self", ids[1]) == before[1]
            db.execute("UPDATE sources SET approved=1 WHERE id=?", (ids[0],))
            assert search(db, "self", ids[0]) == before[0]
            db.execute("UPDATE sources SET owner='other' WHERE id=?", (ids[0],))
            assert not search(db, "self", ids[0])
            assert search(db, "other", ids[0])
            verify(db.pg)
            assert (
                db.pg.execute("SELECT count(*) FROM galpi_vector_pool").fetchone()[0]
                == 2
            )
            for sid in ids:
                db.execute("DELETE FROM blocks WHERE source=?", (sid,))
                db.execute("DELETE FROM sources WHERE id=?", (sid,))
                verify(db.pg)
            assert not db.pg.execute("SELECT 1 FROM galpi_vector_pool").fetchone()


def test_failed_migration_rolls_back(store):
    import pytest

    with store.db() as db:
        original = signature(db.pg)
        with pytest.raises(RuntimeError):
            with db.pg.transaction():
                migrate(db.pg, True)
                raise RuntimeError("interrupted")
        assert not db.pg.execute("SELECT to_regclass('galpi_vector_pool')").fetchone()[
            0
        ]
        assert signature(db.pg) == original


def test_scoped_writer_and_contract(store):
    import pytest
    from uuid import uuid4
    from galpi.pg_transfer import statement

    writer = "test_writer_" + uuid4().hex
    v = bytes(range(256))
    with store.db() as db, db.pg.transaction(force_rollback=True):
        pg = db.pg
        pg.execute(statement("CREATE ROLE {} NOLOGIN", writer))
        pg.execute(statement("GRANT USAGE ON SCHEMA {} TO {}", db.namespace, writer))
        with pytest.raises(ValueError, match="existing_writer_required"):
            migrate(pg, True, role=writer)
        assert not pg.execute("SELECT to_regclass('galpi_vector_pool')").fetchone()[0]
        pg.execute(
            statement(
                "GRANT SELECT, INSERT, DELETE, UPDATE ON sources, blocks, record_vectors TO {}",
                writer,
            )
        )
        pg.execute(
            statement(
                "GRANT USAGE ON ALL SEQUENCES IN SCHEMA {} TO {}", db.namespace, writer
            )
        )
        migrate(pg, True, role=writer)
        pg.execute(statement("SET LOCAL ROLE {}", writer))
        for r, contract in [("a", "first"), ("b", "second"), ("c", "first")]:
            pg.execute(
                "INSERT INTO record_vectors(owner,record,fingerprint,contract,vec) VALUES('self',%s,'hash',%s,%s)",
                (r, contract, v),
            )
        assert pg.execute("SELECT count(*) FROM galpi_vector_pool").fetchone()[0] == 2
        pg.execute("UPDATE record_vectors SET contract='first' WHERE record='b'")
        assert pg.execute("SELECT count(*) FROM galpi_vector_pool").fetchone()[0] == 1
        assert pg.execute("SELECT vec FROM galpi_read_records").fetchall() == [(v,)] * 3
        pg.execute("DELETE FROM record_vectors")
        verify(pg)


def test_cli_and_inline_exceptions(store, monkeypatch, capsys):
    from galpi.vector_pool import main
    from galpi.storage import usage
    from galpi.backend.store import digest

    key = digest(b"fixture")
    (store.file_dir / key).write_bytes(b"fixture")

    with store.db() as db:
        db.execute(
            "INSERT INTO sources(id,owner,name,hash) VALUES('d','self','doc',?)", (key,)
        )
        for n, (data, model) in enumerate(
            [(None, "A"), (b"old", "A"), (bytes(256), ""), (bytes(256), "A")], 1
        ):
            db.execute(
                "INSERT INTO blocks(source,n,vec,vec_contract) VALUES('d',?,?,?)",
                (n, data, model),
            )
        db.commit()
        original = signature(db.pg)
    for command in ("check", "enable", "check", "disable"):
        monkeypatch.setattr("sys.argv", ["vector_pool", str(store.root), command])
        main()
        assert "'eligible': 1" in capsys.readouterr().out
        if command == "enable":
            assert usage(store.root)["owners"]["self"]["unique_embedding_bytes"] == 256
        with Store(store.root).db() as db:
            assert signature(db.pg) == original


def test_existing_projection_rebuild_and_revoke(store):
    import numpy as np
    from galpi import pg_search
    from galpi.core.nemotron import CONTRACT

    vector = np.ones(2 * CONTRACT.dim, dtype=np.float32).tobytes()
    with store.db() as db:
        db.execute(
            "INSERT INTO sources(id,owner,name,approved) VALUES('d','self','doc',1)"
        )
        db.execute(
            "INSERT INTO blocks(source,n,vec,vec_contract) VALUES('d',1,?,?)",
            (vector, CONTRACT.key),
        )
    pg_search.install(store)
    assert pg_search.refresh(store) == 1
    with store.db() as db:
        expected = db.pg.execute(
            "SELECT block,view_no,v::text FROM candidates ORDER BY view_no"
        ).fetchall()
        assert len(expected) == 2
        migrate(db.pg, True)
    active = Store(store.root)
    assert pg_search.refresh(active) == 1
    with active.db() as db:
        assert (
            db.pg.execute(
                "SELECT block,view_no,v::text FROM candidates ORDER BY view_no"
            ).fetchall()
            == expected
        )
        db.execute("UPDATE sources SET approved=0 WHERE id='d'")
        assert not db.pg.execute("SELECT 1 FROM candidates").fetchone()
