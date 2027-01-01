"""Bounded document queue polling against a disposable PostgreSQL server."""
import asyncio
from types import SimpleNamespace

import pytest

from galpi import collection_compile as compilation, collection_report as reports, weekly_comparison
from galpi.backend import scan_jobs
from galpi.backend.store import Store
from galpi.document_workers import Batch, DocumentWorkers
from galpi.node import Node


@pytest.mark.parametrize(("name", "value"), [
    ("GALPI_WORKER_SLOTS", value) for value in ("0", "5", "-1", "1.0")
] + [
    ("GALPI_WORKER_BATCH", value) for value in ("0", "", "257")
] + [
    ("GALPI_WORKER_QUEUES", value) for value in ("", "report,", "OCR", "web")
])
def test_invalid_worker_settings_stop_startup(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        Node(None)


def test_qualified_workers_and_report_opt_out(monkeypatch):
    async def exercise():
        monkeypatch.setenv("GALPI_WORKER_QUEUES", "report")
        monkeypatch.setenv("GALPI_REPORT_WORKER", "0")
        limits = DocumentWorkers()
        # None has no store. Even a startup backfill or a poll would fail.
        async with (compilation.attached(None, limits=limits),
                    reports.attached(None, limits=limits),
                    weekly_comparison.attached(None, limits=limits)):
            await scan_jobs.run(None, limits=limits)

    asyncio.run(exercise())


@pytest.fixture
def store(tmp_path):
    store = Store(tmp_path / "data")
    with store.db() as db:
        db.execute("""INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser,first_login)
                      VALUES ('synthetic@example.org','manager','test',0,'test',1)""")
        db.execute("""INSERT INTO weekly_series(id,manager,base_job,title,weekday,clock,next_week)
                      VALUES ('series','manager','first','synthetic',2,'10:00','2027-02-01')""")
        for job in ("first", "second", "third"):
            db.execute("""INSERT INTO collection_runs(job,generation,requested,state)
                          VALUES (?,1,10,'pending')""", (job,))
            db.execute("""INSERT INTO collection_report_runs(job,version,generation,requested,state)
                          VALUES (?,1,1,10,'pending')""", (job,))
            db.execute("""INSERT INTO weekly_rounds(series,week,job,state,deadline,clock)
                          VALUES ('series',?,?,'active','2027-02-01','10:00')""", (job, job))
            db.execute("""INSERT INTO weekly_comparisons(job,destination,state)
                          VALUES (?,'synthetic','queued')""", (job,))
    return store


@pytest.mark.parametrize("queue", [compilation, reports, weekly_comparison])
def test_window_advances_past_busy_jobs_and_wraps(store, queue):
    def pending(batch):
        rows = queue.due(store, batch=batch)
        return [r[0] if isinstance(r, tuple) else r for r in rows]

    assert sorted(pending(None)) == ["first", "second", "third"]
    cursor = Batch(2)
    # None of the first jobs has finished, and requests share the same second.
    assert pending(cursor) == ["first", "second"]
    assert pending(cursor) == ["third"]
    assert pending(cursor) == ["first", "second"]


def test_batch_excludes_active_leases_retries_and_withdrawn_access(store):
    with store.db() as db:
        db.execute("UPDATE collection_runs SET lease='A',expires=9999999999 WHERE job='first'")
        db.execute("UPDATE collection_report_runs SET problem='pending',expires=9999999999 WHERE job='first'")
        db.execute("INSERT INTO settings VALUES ('work.suspended.manager','1')")
    assert compilation.due(store, batch=Batch(1)) == ["second"]
    assert reports.due(store, batch=Batch(1)) == ["second"]
    assert weekly_comparison.due(store, batch=Batch(1)) == []


def test_ocr_leased_head_and_non_json_settings_do_not_block_other_files(store):
    with store.db() as db:
        db.execute("INSERT INTO settings VALUES ('other-setting','not-json')")
        for sid in ("leased", "free", "other"):
            db.execute("INSERT INTO sources(id,owner,hash,approved) VALUES (?,'manager','synthetic',1)", (sid,))
            scan_jobs.save(db, sid, [1], [], 9999999999 if sid == "leased" else 0)
    assert scan_jobs.claim(store, 1)[0] == "free"
    assert scan_jobs.claim(store, 1)[0] == "other"
    assert scan_jobs.claim(store, 1) is None


def test_four_queues_compete_for_one_slot_without_claiming_ahead(store, monkeypatch):
    from threading import Event, Lock
    monkeypatch.setenv("GALPI_WORKER_SLOTS", "1")
    monkeypatch.setenv("GALPI_WORKER_BATCH", "1")
    limits = DocumentWorkers()
    bridge = SimpleNamespace(store=store)
    busy, completed, lock, release, entered = set(), set(), Lock(), Event(), Event()
    history = []

    def simulate(name):
        with lock:
            busy.add(name)
            history.append((name, len(busy)))
        entered.set()
        try:
            assert release.wait(8)
        finally:
            with lock:
                busy.remove(name)
                completed.add(name)

    # Exercise the actual polling and build paths up to the point where each
    # worker attempts to take a DB lease. No provider or renderer is invoked.
    monkeypatch.setattr(compilation, "claim", lambda *a: simulate("compile"))
    monkeypatch.setattr(reports, "claim", lambda *a: simulate("report"))
    monkeypatch.setattr(weekly_comparison, "claim", lambda *a: simulate("comparison"))
    monkeypatch.setattr(scan_jobs, "claim", lambda *a: simulate("ocr"))

    async def exercise():
        ocr = asyncio.create_task(scan_jobs.run(store, limits=limits))
        try:
            async with (compilation.attached(bridge, limits=limits),
                        reports.attached(bridge, limits=limits),
                        weekly_comparison.attached(store, limits=limits)):
                try:
                    assert await asyncio.to_thread(entered.wait, 5)
                    await asyncio.sleep(.2)
                    assert len(history) == 1
                finally:
                    release.set()
                async with asyncio.timeout(6):
                    while len(completed) < 4:
                        await asyncio.sleep(.02)
        finally:
            ocr.cancel()
            await asyncio.gather(ocr, return_exceptions=True)
        assert all(n == 1 for _, n in history)
        assert completed == {"ocr", "report", "comparison", "compile"}

    asyncio.run(exercise())


def test_draining_blocks_waiter_before_it_can_claim(store, tmp_path, monkeypatch):
    monkeypatch.setenv("GALPI_WORKER_SLOTS", "1")
    marker = tmp_path / "drain"
    monkeypatch.setenv("GALPI_DRAIN_FILE", str(marker))
    server = Node(store)
    claims = []
    monkeypatch.setattr(scan_jobs, "step", lambda *a: claims.append(True))

    async def exercise():
        async with server.documents.slot() as allowed:
            assert allowed
            waiter = asyncio.create_task(scan_jobs.run(store, limits=server.documents))
            await asyncio.sleep(.05)
            assert not waiter.done()
            marker.touch()
        await asyncio.wait_for(waiter, timeout=2)
        assert server.draining() and not claims

    asyncio.run(exercise())


def test_stopped_queue_exits_while_another_still_owns_the_slot(monkeypatch):
    monkeypatch.setenv("GALPI_WORKER_SLOTS", "1")
    limits = DocumentWorkers()

    async def exercise():
        stop = asyncio.Event()

        async def wait():
            async with limits.slot(stop) as allowed:
                assert not allowed

        async with limits.slot():
            task = asyncio.create_task(wait())
            await asyncio.sleep(.02)
            stop.set()
            await asyncio.wait_for(task, timeout=2)
        async with limits.slot() as allowed:
            assert allowed

    asyncio.run(exercise())


def test_revised_job_moves_to_the_next_bounded_pass(store, monkeypatch):
    clock = [100]
    monkeypatch.setattr(compilation, "now", lambda: clock[0])
    cursor = Batch(2)
    assert compilation.due(store, batch=cursor) == ["first", "second"]
    clock[0] = 200
    with store.db() as db:
        # While the worker was busy, this job received a new generation.
        db.execute("UPDATE collection_runs SET requested=150,generation=2 WHERE job='third'")
    assert compilation.due(store, batch=cursor) == []
    assert compilation.due(store, batch=cursor) == ["first", "second"]
    assert compilation.due(store, batch=cursor) == ["third"]
