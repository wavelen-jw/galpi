"""Database results, owner separation, OCR locations and atomic batch boundaries."""
import asyncio
from types import SimpleNamespace

import pytest

from galpi import edition_pages, edition_review, editions, shared, work_bin
from galpi.backend import materials, scan_jobs
from galpi.backend.extraction import novel_lines
from galpi.backend.store import Store, dump
from galpi.ops_log import Operations


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data")


def add(db, owner, sid, folder, series, title="test.txt"):
    db.execute("INSERT INTO sources(id,owner,name,created,version,approved) VALUES(?,?,?,1,1,1)",
               (sid, owner, title))
    if series:
        db.execute("INSERT INTO galpi_editions VALUES(?,?,'')", (sid, series))
    if folder != "":
        db.execute("INSERT INTO galpi_work_files VALUES(?,?)", (sid, folder or ""))
    edition_review.index_file(db, sid, title)


def test_page_bounds_owner_scope_and_versions(store):
    o = shared.Member("@account-a", "solar", {})
    with store.db() as db:
        for i in range(50):
            add(db, o, f"D{i}", "docs", f"series-{i}")
        add(db, o, "new", "docs", "series-2")
        add(db, o, "other", "elsewhere", "series-2")
        add(db, "outsider", "private", "docs", "series-2")
        add(db, o, "default", "", None)
        add(db, o, "legacy", None, "series-2")
        add(db, o, "legacy2", None, "series-2")

        def files(**kw):
            return [d["id"] for d in edition_pages.page(db, o, edition_pages.Page(**kw))["docs"]]

        assert files(workspace=None) == ["legacy2", "legacy"]
        assert files(workspace="") == ["default"]
        assert files(workspace="elsewhere") == ["other"]
        assert files()[:5] == ["legacy2", "legacy", "default", "other", "new"]
        page = edition_pages.Page(workspace="docs")
        recent = edition_pages.page(db, o, page)
        few = edition_pages.page(db, o, page, limit=3)
        assert few["docs"] == recent["docs"][:3] and len(recent["docs"]) == 40
        assert recent["docs"][0]["editions"] == 2
        assert files(workspace="docs", before=few["before"])[0] == recent["docs"][3]["id"]
        ids = files(workspace="docs") + files(workspace="docs", before=recent["before"])
        assert len(ids) == len(set(ids)) == 50 and {"private","D2","other"}.isdisjoint(ids)
        assert files(workspace="docs", oldest=True) == ids[-40:][::-1]


def test_copy_utf8_bytea_and_rollback(store):
    from psycopg.errors import UniqueViolation

    text = "가상문서\t\\N\n따옴표 ' 특수 문자 %"
    rows = [("doc", i, f"행 {i}", text, '{"grid":[1]}', b"\x00\xff\t\n\\", "key", "digest", "=원문")
            for i in range(60)]
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        materials.insert_blocks(db, rows)
    with store.db() as db:
        assert [tuple(r) for r in db.execute(
            "SELECT source,n,loc,body,structure,vec,vec_contract,vec_digest,vec_plain FROM blocks ORDER BY n"
        )] == rows
    with pytest.raises(UniqueViolation):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO settings VALUES('test.rollback','x')")
            materials.insert_blocks(db, [("other", *row[1:]) for row in rows] + rows[:1])
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM settings WHERE name='test.rollback'").fetchone()
        assert not db.execute("SELECT 1 FROM blocks WHERE source='other'").fetchone()


def test_novel_lines_retain_coordinates_and_ocr_duplicates():
    text = "\n가 나\n세 번째\n세 번째\n가나다라 마바사아\n가나다\n"
    assert list(novel_lines(text, "가나\n 다 라마\n바사아")) == [
        (3, "세 번째"), (4, "세 번째"), (6, "가나다")]


def test_scan_worker_reports_each_database_outage_once(monkeypatch, caplog):
    from galpi.backend.postgres import StorageUnavailable

    outcomes = iter([False, False, True, False, True])
    pauses = []

    async def step(*_):
        available = next(outcomes, None)
        if available is None:
            raise asyncio.CancelledError
        if not available:
            raise StorageUnavailable("private_driver_details")
        return False

    async def pause(seconds):
        pauses.append(seconds)

    monkeypatch.setattr(scan_jobs, "asyncio", SimpleNamespace(to_thread=step, sleep=pause))
    with caplog.at_level("INFO", logger=scan_jobs.__name__), pytest.raises(asyncio.CancelledError):
        asyncio.run(scan_jobs.run(object()))
    assert pauses == [4]*5
    assert caplog.text.count("PDF scan worker paused") == 2
    assert caplog.text.count("PDF scan worker resumed") == 2
    assert "private_driver_details" not in caplog.text


def test_failed_ocr_page_does_not_schedule_embeddings(store, monkeypatch):
    sid = materials.ingest(store, "owner", "sample.txt", b"one", initial_approval=1, defer_vectors=True)
    with store.db() as db:
        scan_jobs.save(db, sid, [2], [])
    submitted = []
    store.history_index = SimpleNamespace(submit_file=lambda *a: submitted.append(a))
    monkeypatch.setattr(scan_jobs.ScanBudget, "read", lambda *a: "two\nthree")
    monkeypatch.setattr(scan_jobs, "MAX_BLOCKS", 1)
    assert scan_jobs.step(store)
    with store.db() as db:
        assert scan_jobs.info(db, sid)["pages"] == [2]
        assert db.execute("SELECT count(*) FROM blocks WHERE source=?", (sid,)).fetchone()[0] == 1
    assert not submitted


def test_ops_bulk_and_daily_atomicity(store):
    from psycopg.errors import InvalidTextRepresentation

    ops = Operations(store, "test")
    for i in range(80):
        ops.record("files.upload", status=503 if i < 7 else 200, data={"bytes": i, "text": "discard"})
    batch = [ops.q.get_nowait() for _ in range(80)]
    with ops.connect() as pg:
        ops.flush(pg, batch)
        assert pg.execute("SELECT sum(n),sum(errors) FROM daily").fetchone() == (80,7)
        assert pg.execute("SELECT count(*),sum((metrics->>'bytes')::int) FROM events").fetchone() == (80,3160)
        assert not pg.execute("SELECT 1 FROM events WHERE metrics ? 'text'").fetchone()
        with pytest.raises(InvalidTextRepresentation):
            ops.flush(pg, [*batch, (*batch[0][:-1], "{")])
        assert pg.execute("SELECT count(*) FROM events").fetchone() == (80,)
        assert pg.execute("SELECT sum(n) FROM daily").fetchone() == (80,)


def test_suggestions_batch_preserves_order_scope_and_confirmation(store, monkeypatch):
    owner = shared.Member("@account-a", "solar", {})
    calls = []
    def measured(*args, **kwargs):
        calls.append(kwargs["anchors"])
        return editions.families(*args, **kwargs)
    monkeypatch.setattr(edition_review, "families", measured)
    with store.db() as db:
        ids = []
        for i in range(4):
            add(db, owner, f"old{i}", "plan", f"A{i}", f"계획안{i} 초안.hwp")
            add(db, owner, f"new{i}", "plan", f"B{i}", f"계획안{i} v2.hwpx")
            ids.append(f"new{i}")
        for sid in ("old3", "new3"):
            db.execute("INSERT INTO galpi_edition_marks VALUES (?,1,NULL)",(sid,))
        add(db, owner, "extra", "other", "C", "계획안2 v3.hwpx")
        add(db, "outsider", "private", "plan", "D", "계획안2 v4.hwpx")
        for i in range(10):
            add(db, owner, f"x{i}", "plan", "E", "내부점검.txt")
            ids.append(f"x{i}")
        hints = edition_review.suggestions(db, owner, ids+ids)
        assert [(h["id"],h["other"]) for h in hints] == [
            ("new2","old2"), ("new1","old1"), ("new0","old0")]
        assert len(calls) == 2
        for h in hints:
            assert h["token"] == editions.stamp(editions.family(db,owner,h["id"]))
            assert h["otherToken"] == editions.stamp(editions.family(db,owner,h["other"]))


def test_archive_version_reservations_across_batches(store):
    with store.db() as db:
        ids = [f"doc{i}" for i in range(265)]
        for sid in ids:
            db.execute("INSERT INTO sources(id,owner,name,version) VALUES (?,'A',?,3)",(sid,sid))
        db.execute("INSERT INTO sources(id,owner,name,version) VALUES ('secret','B','doc2',9)")
        kept = materials.file_version_key("A", "doc1")
        db.execute("INSERT INTO settings VALUES (?, '7')", (kept,))
        work_bin._remember_versions(db,"A",dump([*ids,"secret"]))
        rows = {r[0]:r[1] for r in db.execute("SELECT name,value FROM settings WHERE name LIKE 'galpi.deleted.version.%'")}
        assert rows == {materials.file_version_key("A",sid):("7" if sid=="doc1" else "3") for sid in ids}


def test_temporary_original_outage_does_not_consume_pending_ocr_page(store, monkeypatch):
    import time

    sid = materials.ingest(store, "owner", "sample.txt", b"one", initial_approval=1, defer_vectors=True)
    with store.db() as db:
        scan_jobs.save(db, sid, [2], [])
    calls = []
    monkeypatch.setattr(scan_jobs.ScanBudget, "read", lambda *a: calls.append(1) or "second page")
    offline = store.file_dir.with_name("offline")
    store.file_dir.rename(offline)
    try:
        scan_jobs.step(store)
        with store.db() as db:
            assert scan_jobs.info(db,sid) == {"remaining":1, "failed":0, "pages":[]}
        assert not calls
    finally:
        offline.rename(store.file_dir)
    monkeypatch.setattr(scan_jobs, "time", SimpleNamespace(time=lambda: time.time()+180, monotonic=time.monotonic))
    assert scan_jobs.step(store)
    assert not scan_jobs.step(store) and calls == [1]
    with store.db() as db:
        assert scan_jobs.info(db,sid) == {"remaining":0,"failed":0,"pages":[]}
        assert db.execute("SELECT count(*) FROM blocks WHERE source=?", (sid,)).fetchone()[0] == 2


def test_ocr_preview_unavailable_preserves_original_reference(store):
    from fastapi import HTTPException

    sid = materials.ingest(store, "owner", "sample.txt", b"one", initial_approval=1, defer_vectors=True)
    location = "page 2/OCR 1"
    with store.db() as db:
        db.execute("UPDATE blocks SET loc=? WHERE source=?", (location, sid))
    offline = store.file_dir.with_name("offline")
    store.file_dir.rename(offline)
    try:
        for owner, status in (("other",404), ("owner",503)):
            with pytest.raises(HTTPException) as blocked:
                scan_jobs.preview(store, owner, sid, location)
            assert blocked.value.status_code == status
    finally:
        offline.rename(store.file_dir)
    with store.db() as db:
        assert db.execute("SELECT loc FROM blocks WHERE source=?", (sid,)).fetchone()[0] == location


def test_recovery_queues_do_not_depend_on_tilde_sorting_last(store):
    from psycopg import sql
    from galpi.model_usage import ModelUsage

    store.model_profiles = [SimpleNamespace(id="luna", matches=lambda key: key == "synthetic")]
    meter = ModelUsage(store)
    owner = "@account-"+"1"*32
    sid = materials.ingest(store, owner, "sample.txt", b"sample", initial_approval=1, defer_vectors=True)
    with store.db() as db:
        # Only this test's disposable schema. English and ICU collations
        # commonly sort punctuation before letters and digits.
        collation = db.pg.execute("""SELECT collname FROM pg_collation
            WHERE collnamespace='pg_catalog'::regnamespace
            AND collname IN ('en_US.utf8', 'und-x-icu', 'en-US-x-icu')
            ORDER BY collname='en_US.utf8' DESC LIMIT 1""").fetchone()
        if not collation:
            pytest.skip("requires an English or ICU collation")
        db.pg.execute(sql.SQL("ALTER TABLE settings ALTER COLUMN name TYPE text COLLATE {}")
                      .format(sql.Identifier("pg_catalog", collation[0])))
        scan_jobs.save(db, sid, [4], [])
        meter.attempts.start(db, owner, SimpleNamespace(key="synthetic"), None, "ended")
    meter.attempts.recover()
    job = scan_jobs.claim(store)
    with store.db() as db:
        counts = db.execute("SELECT count(*),sum(calls),sum(missing_usage) FROM galpi_model_usage").fetchone()
    assert (tuple(counts), job and job[0]) == ((1, 1, 1), sid)
