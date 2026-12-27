"""Database results, owner separation, OCR locations and atomic batch boundaries."""
import os
import sqlite3
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import pytest

from galpi import edition_pages, edition_review, editions, onedit, pg_primary, shared, work_bin, workspace
from galpi.backend import materials, scan_jobs
from galpi.backend.extraction import novel_lines
from galpi.backend.store import Store, dump
from galpi.ops_log import Operations


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "data"
    if os.getenv("GALPI_TEST_PG") == "1":
        with pg_primary.postgres() as pg:
            pg_primary.initialize(root, pg, "galpi_io" + uuid4().hex)
    s = Store(root)
    if not hasattr(s.connections, "marker"):
        with s.db() as db:
            db.executescript(shared.SCHEMA + editions.SCHEMA + workspace.SCHEMA
                             + edition_review.SCHEMA + onedit.LINKS)
    return s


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
    unique = (import_module("psycopg").errors.UniqueViolation if hasattr(store.connections, "marker")
              else sqlite3.IntegrityError)
    with pytest.raises(unique):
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


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="requires disposable PostgreSQL")
def test_ops_bulk_and_daily_atomicity(store):
    ops = Operations(store, "test")
    for i in range(80):
        ops.record("files.upload", status=503 if i < 7 else 200, data={"bytes": i, "text": "discard"})
    batch = [ops.q.get_nowait() for _ in range(80)]
    with ops.connect() as pg:
        ops.flush(pg, batch)
        assert pg.execute("SELECT sum(n),sum(errors) FROM daily").fetchone() == (80,7)
        assert pg.execute("SELECT count(*),sum((metrics->>'bytes')::int) FROM events").fetchone() == (80,3160)
        assert not pg.execute("SELECT 1 FROM events WHERE metrics ? 'text'").fetchone()
        with pytest.raises(import_module("psycopg").errors.InvalidTextRepresentation):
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
