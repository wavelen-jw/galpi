"""Repeatable, offline 100k-file test. Only use a disposable directory."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from threading import Barrier
from time import perf_counter
from types import SimpleNamespace

from scripts import bench_storage as b
from galpi.backend.store import Store
from galpi import sidebar


def measure(s, workers, repeats, mixed):
    barrier = Barrier(workers)
    lookup = getattr(s, "file_db", s.db) if not a.fifo else s.db
    models = {"solar": SimpleNamespace(key="test")}

    def batch(i):
        results = []
        for k in range(repeats):
            user = (i + k * workers) % b.ACCOUNTS
            key = str(user + 1000 * ((i + k * 13) % 100))
            owner = b.owner(user)
            if not k:
                barrier.wait(timeout=60)
            t = [perf_counter()]
            if mixed:
                page = sidebar.sidebar(
                    s.db, b.session(user), "", b.account(user), models, pages="1"
                )
                assert len(page["chats"]) == 30
                t.append(perf_counter())
                nxt = sidebar.sidebar(
                    s.db,
                    b.session(user),
                    "",
                    b.account(user),
                    models,
                    pages="2",
                    previous=page["cursor"],
                )
                assert nxt["append"] and len(nxt["chats"]) == 30
                assert (
                    len(
                        {
                            r["id"]
                            for r in page["chats"] + nxt["chats"]
                            if int(r["id"]) % 1000 == user
                        }
                    )
                    == 60
                )
            else:
                t.append(t[0])
            t.append(perf_counter())
            with lookup() as db:
                t.append(perf_counter())
                sha = db.execute(
                    "SELECT * FROM sources WHERE id=? AND owner=?", (key, owner)
                ).fetchone()["hash"]
                t.append(perf_counter())
            t.append(perf_counter())
            data = (s.file_dir / sha).read_bytes()
            t.append(perf_counter())
            assert (
                hashlib.sha256(data).hexdigest() == sha
                and f"L{int(key):06d}".encode() in data
            )
            t.append(perf_counter())
            results.append(
                [1000 * (y - x) for x, y in zip(t, t[1:])] + [1000 * (t[-1] - t[2])]
            )
        return results

    with ThreadPoolExecutor(workers) as ex:
        start = perf_counter()
        samples = [item for rows in ex.map(batch, range(workers)) for item in rows]
    elapsed = perf_counter() - start
    print(
        json.dumps(
            dict(
                workers=workers,
                mixed=mixed,
                n=len(samples),
                seconds=round(elapsed, 3),
                per_second=round(len(samples) / elapsed, 1),
                ms={
                    key: {
                        **b.stats(list(values)),
                        "mean": round(sum(values) / len(values), 3),
                    }
                    for key, values in zip(
                        "first next enter query exit bytes sha file".split(),
                        zip(*samples),
                    )
                },
            )
        ),
        flush=True,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path)
    ap.add_argument("--seed", action="store_true")
    ap.add_argument("--workers", type=int, nargs="+", default=[1, 20, 100])
    ap.add_argument("--repeats", type=int, default=4)
    ap.add_argument("--fifo", action="store_true")
    a = ap.parse_args()
    from scripts.galpi_eval_store import isolated_host, provision
    isolated_host()
    b.ACCOUNTS = 1000
    b.CHATS = 100000
    b.DOCUMENTS = 0
    if a.seed:
        if a.root.exists():
            ap.error("new test path required")
        s = Store(provision(a.root))
        b.seed(s)
        with s.db() as db:
            db.execute(
                "UPDATE settings SET value=substr(value,1,33)||'2100000000' WHERE name LIKE 'work.account-session.%'"
            )
            for i in range(100000):
                body = f"합성 업무 문서 {i} 현장 운영 현황 및 개선방안 추진일정 확정 자료 코드 L{i:06d}"
                content = (body + "\n").encode().ljust(4096, b" ")
                key = hashlib.sha256(content).hexdigest()
                (s.file_dir / key).write_bytes(content)
                db.execute(
                    "INSERT INTO sources VALUES(?,?,?, ?,1,1,'extracted','[]',?)",
                    (str(i), b.owner(i), f"문서{i}.txt", key, i),
                )
                db.execute(
                    "INSERT INTO blocks(source,n,body) VALUES(?,1,?)", (str(i), body)
                )
                if i % 5000 == 4999:
                    db.commit()
    else:
        if not (a.root / ".galpi-primary").exists():
            ap.error("synthetic corpus missing")
        s = Store(a.root)
    with s.db() as db:
        assert db.execute("SELECT count(*) FROM sources").fetchone()[0] == 100000
        assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 1000
    for count in a.workers:
        for mixed in (False, True):
            measure(s, count, max(50 if count == 1 else 5, a.repeats), mixed)
