"""Opt-in benchmark for scripts/isolated_postgres.sh, run via pytest -s."""

import time
import statistics
import pytest
import numpy as np
from galpi.backend import materials as m
from galpi.core.nemotron import CONTRACT
from galpi.backend.store import Store, digest
from galpi.vector_pool import migrate, signature
from tests.core.test_context import store as store
from scripts.galpi_eval_store import isolated_host


@pytest.mark.parametrize("unique", [600, 514, 150])
def test_bench(store, unique, monkeypatch):
    isolated_host()
    rng = np.random.default_rng(117)
    dim = CONTRACT.dim
    q = rng.normal(size=dim).astype("<f4")
    monkeypatch.setattr(m, "contract", lambda: CONTRACT)
    with store.db() as db:
        vectors = [
            rng.normal(size=2 * dim).astype("<f4").tobytes() for k in range(unique)
        ]
        for i in range(6):
            db.execute(
                "INSERT INTO sources(id,owner,name,approved,status,version) VALUES(?,'self','report.txt',1,'extracted',?)",
                (str(i), i + 1),
            )
        db.copy_blocks(
            [
                (
                    str(i // 100),
                    i % 100 + 1,
                    "{}",
                    "doc " + str(i % unique),
                    "{}",
                    vectors[i % unique],
                    CONTRACT.key,
                    digest(str(i % unique).encode()),
                    "",
                )
                for i in range(600)
            ]
        )
        rows = [dict(id=str(i), title="test", body=str(i % unique)) for i in range(600)]
        db.executemany(
            "INSERT INTO record_vectors(owner,record,fingerprint,vec,contract) VALUES('self',?,?,?,?)",
            [
                (
                    r["id"],
                    digest(("test " + r["body"]).encode()),
                    vectors[int(r["body"])][: dim * 4],
                    CONTRACT.key,
                )
                for r in rows
            ],
        )

    def measure(s):
        with s.db() as db:
            pg = db.pg
            pg.execute("SET jit=off")
            pg.execute(
                "VACUUM FULL ANALYZE blocks,record_vectors"
                + (",galpi_vector_pool" if db.pooled else "")
            )
            physical = pg.execute("""SELECT sum(pg_total_relation_size(oid)) FROM pg_class
             WHERE relnamespace=current_schema()::regnamespace AND relname in ('blocks','record_vectors','galpi_vector_pool','galpi_vector_pool_id_seq')""").fetchone()[
                0
            ]
            assert len(m.record_vectors(db, "self", 1, rows, cached_only=True)) == 600
            res = []
            print(unique, db.pooled, "disk", physical, flush=True)
            for label, fn in [
                ("docs", lambda: m.ranked(db, "self", "doc", query_vector=q)),
                (
                    "records",
                    lambda: m.record_order(
                        db, "self", 1, "test", rows, query_vector=q, cached_only=True
                    ),
                ),
            ]:
                times = []
                for i in range(17):
                    start = time.perf_counter()
                    data = fn()
                    times.append((time.perf_counter() - start) * 1000)
                assert data
                res.append(data)
                print(
                    label,
                    round(statistics.median(times[2:]), 3),
                    round(sorted(times[2:])[-2], 3),
                    flush=True,
                )
            return res

    first = measure(store)
    with store.db() as db:
        begin = signature(db.pg)
        migrate(db.pg, True)
        assert signature(db.pg) == begin
    second = measure(Store(store.root))
    assert first == second
