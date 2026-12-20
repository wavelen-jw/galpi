"""Opt-in only. Use a disposable local DB with pg_trgm and vector installed."""

import os
from uuid import uuid4
import pytest

from galpi.pg_transfer import postgres, transfer, roundtrip, ident
from galpi.backend.store import Store
from tests.galpi.test_teams import browsers, site, group, upload
from tests.galpi.test_accounts import example_data

pytestmark = pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="requires isolated PostgreSQL"
)


def test_postgres_roundtrip(browsers, tmp_path):
    user, editor, reader, path = group(browsers)
    cid, doc = example_data(user)
    assert upload(editor, path, "협업문서 올리기").is_success
    original = user.web.work.state.store
    ns = "pilot_" + uuid4().hex
    dest = tmp_path / "reverse"
    with postgres() as pg:
        info = transfer(original.root, pg, ns)
        print("table count", len(info), "row count", sum(r[0] for r in info.values()))
        assert info["galpi_accounts"][0] == 3 and info["team_members"][0] == 3
        assert (
            pg.execute(
                f"SELECT source FROM {ident(ns)}.blocks WHERE body ILIKE '%orchard%'"
            ).fetchone()[0]
            == doc
        )
        pg.commit()
        try:
            roundtrip(original.root, dest, pg, ns)
        finally:
            pg.rollback()
            pg.execute(f"DROP SCHEMA {ident(ns)} CASCADE")
    store = Store(dest)
    with store.db() as db:
        assert db.execute("SELECT head FROM chats WHERE id=?", (cid,)).fetchone()[0]
        assert (
            db.execute("SELECT count(*) FROM team_members WHERE joined=1").fetchone()[0]
            == 3
        )
        assert db.execute("SELECT count(*) FROM memories").fetchone()[0]
        assert db.execute("SELECT rowid FROM idx WHERE idx MATCH 'orchard'").fetchone()
        assert (
            store.file_dir
            / db.execute("SELECT hash FROM sources WHERE id=?", (doc,)).fetchone()[0]
        ).read_bytes() == b"orchard upstream sentences"


def test_pgvector_recall_and_fallback(tmp_path, monkeypatch):
    import numpy as np
    import time
    from galpi import pg_search
    from galpi.core.nemotron import CONTRACT

    store = Store(tmp_path / "vectors")
    ns = "index_" + uuid4().hex
    rng = np.random.default_rng(14)
    vec = rng.normal(size=(640, 2, 2048)).astype(np.float32)
    vec /= np.linalg.norm(vec, axis=2, keepdims=True)
    with store.db() as db:
        db.execute(
            "INSERT INTO sources(id,owner,name,hash,approved) VALUES('d','u','test','h',1)"
        )
        db.executemany(
            "INSERT INTO blocks(id,source,n,body,vec,vec_contract) VALUES(?,'d',?,'검증문단',?,?)",
            ((i + 1, i + 1, v.tobytes(), CONTRACT.key) for i, v in enumerate(vec)),
        )
    with postgres() as pg:
        assert pg_search.build(store, pg, ns) == len(vec)
        pg.commit()
        try:
            elapsed = []
            overlap = []
            pg.execute("SET LOCAL enable_seqscan=off")
            pg.execute("SET LOCAL enable_sort=off")  # Exercise ANN even for this tiny sample.
            plan = pg.execute(
                f"""EXPLAIN SELECT block FROM {ns}.candidates WHERE owner='u' AND view_no=0
              ORDER BY {pg_search.PROJECTION} <=> %s::public.vector(2000) LIMIT 120""",
                (str(vec[0, 0, :2000].tolist()),),
            ).fetchall()
            print([x[0][:80] for x in plan])
            assert "Index Scan" in str(plan) and "Order By" in str(plan)
            for q in vec[:10, 0]:
                t = time.monotonic()
                chosen = pg_search.shortlist(pg, ns, "u", q)
                elapsed.append(1000 * (time.monotonic() - t))
                for j in (0, 1):
                    top = np.argsort(vec[:, j] @ q)[-60:] + 1
                    overlap.append(len(set(top) & set(chosen)) / 60)
            print(
                "synthetic mean recall@60",
                np.mean(overlap),
                "median warm ms",
                np.median(elapsed),
            )
            assert np.mean(overlap) > 0.95
            monkeypatch.setenv("GALPI_PG_SEARCH", ns)
            with store.db() as db:
                assert pg_search.candidates(db, "u", vec[0, 0])
                assert not pg_search.candidates(db, "other", vec[0, 0])
                db.execute("UPDATE sources SET approved=0")
                assert not pg_search.candidates(db, "u", vec[0, 0])
        finally:
            pg.rollback()
            pg.execute(f"DROP SCHEMA {ident(ns)} CASCADE")
