"""Measure workspace reads with real immutable test files in a disposable PG cluster.

Run via scripts/isolated_postgres.sh with PYTHONPATH=.:
  .venv/bin/python -m scripts.bench_workspace --checkout ../baseline . . ../baseline
Use only trusted local checkouts. No external provider, accounts or production DB.
The coordinator seeds once and starts a fresh Python process per measured checkout.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import resource
from statistics import median
import subprocess
import sys
import tempfile
from threading import Barrier
from time import perf_counter, process_time
from uuid import uuid4

from galpi import edition_pages, edition_review, pg_primary, shared, work_hub
from galpi.backend.store import Store
from galpi.pg_transfer import postgres

USERS = 20
VERSIONS = 5


def document(i):
    return f"현장 점검 계획 {i}번".encode().ljust(1024, b" ")


def account(i):
    return shared.Member(f"@account-synthetic{i}", "solar", {})


def seed(root, count):
    with postgres() as pg:
        pg_primary.initialize(root, pg, "galpi_perf_" + uuid4().hex)
    s = Store(root)
    with s.db() as db, db.pg.transaction():
        with db.pg.cursor().copy(
            "COPY sources (id,owner,name,hash,version,approved,status,warnings,created) FROM STDIN"
        ) as stream:
            for i in range(count):
                user, group = i % USERS, i // (USERS * VERSIONS)
                version = i // USERS % VERSIONS + 1
                data = document(i)
                key = sha256(data).hexdigest()
                (s.file_dir / key).write_bytes(data)
                stream.write_row((f"D{i}", str(account(user)), f"가상점검{group}.txt", key,
                                  version, 1, "extracted", "[]", 1700000000 + group))
        db.pg.execute("""
            INSERT INTO galpi_editions(source,series,origin)
                SELECT id,owner || name,'' FROM sources;
            INSERT INTO galpi_work_files(source,workspace)
                SELECT id, CASE WHEN created < 1700000003 THEN 'sparse'
                                ELSE 'space' || (created % 4) END FROM sources;
            INSERT INTO galpi_file_keys(source,owner,space,title,created,seq)
                SELECT id,owner,workspace,split_part(name,'.',1),created,s.rowid
                FROM sources s JOIN galpi_work_files f ON f.source=s.id;
            INSERT INTO galpi_workspaces(owner,name,title)
                SELECT DISTINCT owner,space,space FROM galpi_file_keys;
            ANALYZE sources;
            ANALYZE galpi_file_keys;
            ANALYZE galpi_work_files;
            ANALYZE galpi_editions;
            ANALYZE galpi_workspaces
        """)
    assert sum(1 for p in s.file_dir.iterdir() if p.is_file()) == count


def call(s, operation, i, count):
    owner = account(i)
    if operation == "file":
        n = count - USERS + i
        with s.file_db() as db:
            key = db.execute("SELECT hash FROM sources WHERE id=? AND owner=?",
                             (f"D{n}", owner)).fetchone()[0]
        data = (s.file_dir / key).read_bytes()
        assert data == document(n) and sha256(data).hexdigest() == key
        return key
    with s.db() as db:
        db.execute("BEGIN")
        if operation == "overview":
            docs = work_hub.overview(db, owner, "space0")["documents"]
            expected = 3
        elif operation == "suggest":
            ids = [f"D{count - USERS + i - k * USERS * VERSIONS}" for k in range(10)]
            assert edition_review.suggestions(db, owner, ids) == []
            return "no_unrelated_match"
        else:
            req = edition_pages.Page(workspace=operation)
            docs = edition_pages.page(db, owner, req)["docs"]
            expected = 3 if operation == "sparse" else 40
        assert len(docs) == expected
        assert all(int(d["id"][1:]) % USERS == i and d["version"] == d["editions"] == VERSIONS
                   and d["newest"] == d["id"] for d in docs)
        return sha256(json.dumps(docs, sort_keys=True).encode()).hexdigest()


def measure(root, count, workers, repeats):
    if Path(edition_pages.__file__).resolve().parents[1] != Path.cwd():
        raise RuntimeError("wrong benchmark checkout")
    s = Store(root)
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == count
    for concurrency in workers:
        for op in ("file", "sparse", "space0", "overview", "suggest"):
            gate = Barrier(concurrency)
            rounds = max(repeats, ceil((1000 if op == "file" else 30) / concurrency))

            def batch(i):
                expected = call(s, op, i, count)
                gate.wait(timeout=90)
                outcomes = []
                for _ in range(rounds):
                    start = perf_counter()
                    assert call(s, op, i, count) == expected
                    outcomes.append((start, perf_counter()))
                return expected, outcomes

            cpu = process_time()
            with ThreadPoolExecutor(concurrency) as pool:
                rows = list(pool.map(batch, range(concurrency)))
            samples = [x for _, items in rows for x in items]
            ms = sorted((y - x) * 1000 for x, y in samples)
            duration = max(y for _, y in samples) - min(x for x, _ in samples)
            print(json.dumps(dict(
                op=op, workers=concurrency, n=len(ms), p50=round(median(ms), 3),
                p95=round(ms[ceil(.95 * len(ms)) - 1], 3), rps=round(len(ms)/duration, 1),
                appCpuMsWithWarmup=round((process_time()-cpu)*1000, 2),
                peakRssKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                result=sha256("".join(x for x, _ in rows).encode()).hexdigest(),
                checkout=Path.cwd().name, files=count,
            )), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, choices=(20000, 100000), default=100000)
    parser.add_argument("--workers", type=int, nargs="+", choices=range(1, USERS+1), default=[1, 5, 10, 20])
    parser.add_argument("--repeats", type=int, default=4)
    parser.add_argument("--checkout", nargs="+", type=Path, default=[Path.cwd()])
    args = parser.parse_args()
    if (os.getenv("GALPI_TEST_PG") != "1" or os.getenv("PGDATABASE") != "postgres"
            or not os.getenv("PGHOST", "").startswith("/tmp/galpi-check.")
            or os.getenv("PGHOSTADDR") or os.getenv("PGSERVICE") or not __debug__):
        parser.error("requires scripts/isolated_postgres.sh and enabled assertions")
    if args.repeats < 1:
        parser.error("repeats must be positive")
    with tempfile.TemporaryDirectory() as folder:
        fresh = Path(folder) / "test"
        seed(fresh, args.count)
        expected = None
        for checkout in args.checkout:
            paths = [str(checkout.resolve()), str(Path(__file__).resolve().parent),
                     os.getenv("PYTHONPATH", "")]
            run = subprocess.run(
                [sys.executable, "-c",
                 "import sys,json; from pathlib import Path; from bench_workspace import measure; "
                 "measure(Path(sys.argv[1]), *json.loads(sys.argv[2]))",
                 str(fresh), json.dumps([args.count, args.workers, args.repeats])],
                check=True, cwd=checkout, text=True, stdout=subprocess.PIPE,
                env=dict(os.environ, PYTHONPATH=os.pathsep.join(paths)))
            print(run.stdout, end="", flush=True)
            results = [json.loads(line)["result"] for line in run.stdout.splitlines()]
            assert len(results) == 5 * len(args.workers)
            if expected is not None and expected != results:
                raise RuntimeError("benchmark result mismatch")
            expected = results
