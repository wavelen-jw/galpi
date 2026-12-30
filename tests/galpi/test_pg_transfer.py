"""Opt-in only. Use a disposable local DB with pg_trgm and vector installed."""

import os
import pytest

from galpi.pg_transfer import postgres, ident
from galpi.tool_market_store import PUBLISHER
from tests.galpi.test_pg_backup import restored_store
from galpi.backend.store import Store
from tests.galpi.test_teams import browsers, site, group, upload
from tests.galpi.test_accounts import example_data

pytestmark = pytest.mark.skipif(
    os.getenv("GALPI_TEST_PG") != "1", reason="requires isolated PostgreSQL"
)


def test_restored_teams_and_conversations(browsers, tmp_path, monkeypatch):
    user, editor, reader, path = group(browsers)
    cid, doc = example_data(user)
    assert upload(editor, path, "협업문서 올리기").is_success
    original = user.web.work.state.store
    # The service publisher is an account, but must never acquire a team grant.
    roles = {c.headers["X-Galpi-Workspace"]: role for c, role in
             ((user, "owner"), (editor, "edit"), (reader, "view"))}

    assert len(roles) == 3 and PUBLISHER not in roles

    def check_accounts(db):
        accounts = {row[0] for row in db.execute("SELECT workspace FROM galpi_accounts")}
        assert accounts == set(roles) | {PUBLISHER}
        grants = db.execute("SELECT account,role,joined FROM team_members").fetchall()
        assert sorted(tuple(row) for row in grants) == sorted((k, v, 1) for k, v in roles.items())

    with original.db() as db:
        check_accounts(db)
    with restored_store(original.root, tmp_path, monkeypatch) as store, store.db() as db:
        check_accounts(db)
        assert db.execute("SELECT source FROM blocks WHERE body ILIKE ?", ("%orchard%",)).fetchone()[0] == doc
        assert db.execute("SELECT head FROM chats WHERE id=?", (cid,)).fetchone()[0]
        assert db.execute("SELECT count(*) FROM memories").fetchone()[0]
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
    rng = np.random.default_rng(14)
    vec = rng.normal(size=(640, 2, 2048)).astype(np.float32)
    vec /= np.linalg.norm(vec, axis=2, keepdims=True)
    with store.db() as db:
        ns = db.namespace
        db.execute(
            "INSERT INTO sources(id,owner,name,hash,approved) VALUES('d','u','test','h',1)"
        )
        db.executemany(
            "INSERT INTO blocks(id,source,n,body,vec,vec_contract) VALUES(?,'d',?,'검증문단',?,?)",
            ((i + 1, i + 1, v.tobytes(), CONTRACT.key) for i, v in enumerate(vec)),
        )
    pg_search.install(store)
    assert sum(iter(lambda: pg_search.refresh(store), 0)) == len(vec)
    with postgres() as pg:
        elapsed = []
        overlap = []
        pg.execute("SET LOCAL enable_seqscan=off")
        pg.execute("SET LOCAL enable_sort=off")  # Exercise ANN even for this tiny sample.
        plan = pg.execute(
            f"""EXPLAIN SELECT block FROM {ident(ns)}.candidates WHERE owner='u' AND view_no=0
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
        monkeypatch.setenv("GALPI_PG_SEARCH", "primary")
        with store.db() as db:
            assert pg_search.candidates(db, "u", vec[0, 0])
            assert not pg_search.candidates(db, "other", vec[0, 0])
            db.execute("UPDATE sources SET approved=0")
            assert not pg_search.candidates(db, "u", vec[0, 0])
