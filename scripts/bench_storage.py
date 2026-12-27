"""Offline synthetic Galpi read load. Run against one checkout at a time."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter
from types import SimpleNamespace

from galpi.backend.store import Store, now
from galpi import sidebar

ACCOUNTS = 100
CONCURRENT = 20
CHATS = 50_000
DOCUMENTS = 10_000


def account(i):
    return f"{i % ACCOUNTS:032x}"


def session(i):
    return "work.account-session." + account(i)


def owner(i):
    return "@account-" + account(i)


def seed(store):
    with store.db() as db:
        db.executemany(
            "INSERT INTO users(id,org,token) VALUES(?,'demo',?)",
            ((owner(i), account(i)) for i in range(ACCOUNTS)),
        )
        db.executemany(
            "INSERT INTO settings VALUES (?,?)",
            (
                (session(i), account(i) + ":" + str(now() + 3600))
                for i in range(ACCOUNTS)
            ),
        )
        db.executemany(
            "INSERT INTO chats VALUES(?,?,'보고서',NULL,?)",
            ((str(i), owner(i), i) for i in range(CHATS)),
        )
        for i in range(DOCUMENTS):
            content = f"합성 문서 문단 {i} 보존".encode()
            key = sha256(content).hexdigest()
            (store.root / "files" / key).write_bytes(content)
            db.execute(
                "INSERT INTO sources VALUES(?,?,?, ?,1,1,'extracted','[]',?)",
                (str(i), owner(i), f"문서{i}.txt", key, i),
            )
            db.execute(
                "INSERT INTO blocks(source,n,body) VALUES(?,1,?)",
                (str(i), content.decode()),
            )


def stats(values):
    return dict(
        p50=round(median(values), 3),
        p95=round(sorted(values)[int(0.95 * len(values)) - 1], 3),
    )


def run(root):
    from scripts.galpi_eval_store import provision
    store = Store(provision(root))
    seed(store)
    models = {"solar": SimpleNamespace(key="test")}

    def page(i, n="1", previous=None):
        t = perf_counter()
        view = sidebar.sidebar(
            store.db, session(i), "", account(i), models, pages=n, previous=previous
        )
        elapsed = (perf_counter() - t) * 1000
        assert len(view["chats"]) == 30 and all(
            int(r["id"]) % ACCOUNTS == i for r in view["chats"]
        )
        return view, elapsed

    barrier = Barrier(CONCURRENT)

    def batch(i):
        times = []
        barrier.wait(timeout=30)
        for _ in range(5):
            view, latency = page(i)
            nxt, second = page(i, "2", view["cursor"])
            assert nxt["append"] and not set(r["id"] for r in view["chats"]) & set(
                r["id"] for r in nxt["chats"]
            )
            t = perf_counter()
            with store.db() as db:
                src = db.execute(
                    """SELECT hash FROM sources WHERE owner=? AND id=?""",
                    (owner(i), str(i)),
                ).fetchone()
                data = (root / "files" / src[0]).read_bytes()
                assert sha256(data).hexdigest() == src[0]
            times.append((latency, second, (perf_counter() - t) * 1000))
        return times

    first = stats([page(0)[1] for _ in range(20)])
    with ThreadPoolExecutor(CONCURRENT) as executor:
        results = [
            item for rows in executor.map(batch, range(CONCURRENT)) for item in rows
        ]
    print(
        json.dumps(
            dict(
                accounts=ACCOUNTS,
                workers=CONCURRENT,
                docs=DOCUMENTS,
                chats=CHATS,
                sequential_ms=first,
                concurrent_ms=dict(
                    zip(("first", "next", "file"), map(stats, zip(*results)))
                ),
            )
        )
    )
    if hasattr(sidebar, "_ROWS"):
        with store.db() as db:
            sql = (
                "EXPLAIN "
                + sidebar._ROWS
                + " AND n.owner=? AND n.bucket=? AND (n.pos,n.tie,n.chat)>(?,?,?) ORDER BY n.pos,n.tie,n.chat LIMIT 31"
            )
            # Fixed benchmark query with bound test values.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            print([r[0] for r in db.execute(sql, (owner(0), "recent", -1, -1, "a"))])


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        run(Path(root) / "work")
