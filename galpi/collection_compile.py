"""Build an ordered HWPX locally and publish only if the exact application set is still current."""

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import re

from fastapi import HTTPException

from .collection_files import Busy, ingest, shutting_down
from .backend.extraction import MAX_UPLOAD
from .backend.store import dump, now, uid
from .onedit import weekly
from .document_workers import Batch, DocumentWorkers

log = logging.getLogger(__name__)

REASONS = {
    "media": "그림이나 내장 개체를 확인할 수 없습니다. 문서에 포함된 PNG·JPEG 그림을 사용하세요.",
    "page_number": "쪽 번호가 포함되어 병합할 수 없습니다.",
    "structure": "구역·머리말 등 원본의 문서 구조를 그대로 합칠 수 없습니다.",
    "sections": "구역을 합치면서 원문과 쪽 배치가 유지되는지 확인할 수 없습니다.",
    "reopen": "저장한 전체취합본을 온편집에서 다시 열어 확인할 수 없습니다.",
    "export": "온편집에서 전체취합본을 HWPX로 저장할 수 없습니다.",
    "open": "온편집에서 원본을 열 수 없습니다.",
    "paper": "첫 반영본과 용지 또는 여백이 다릅니다.",
    "pagination": "원본의 쪽 수 또는 쪽 나눔이 달라졌습니다.",
    "spacing": "원본의 문단 간격이 달라졌습니다.",
    "render": "다시 연 문서의 조판이 원본과 다릅니다.",
    "editor_weekly_size": "전체취합본의 크기가 처리 한도를 넘습니다.",
    "editor_weekly_changed": "저장된 원본 파일을 확인할 수 없습니다.",
    "editor_weekly_runtime": "온편집 병합 실행 환경을 확인하세요.",
    "editor_weekly_worker": "온편집 병합 작업을 완료하지 못했습니다.",
    "missing": "반영 파일을 읽을 수 없습니다.",
}


def describe(db, job):
    run = db.execute("SELECT * FROM collection_runs WHERE job=?", (job,)).fetchone()
    if not run:
        return None
    result = db.execute(
        "SELECT * FROM collection_results WHERE job=? ORDER BY generation DESC LIMIT 1", (job,)
    ).fetchone()
    return dict(
        status=run["state"],
        requested=run["requested"],
        failed=run["failed"] or "",
        error=run["problem"] or "",
        source=result["source"] if result else None,
        time=result["requested"] if result else None,
        pages=result["pages"] if result else None,
        names=[m["name"] for m in json.loads(result["manifest"])] if result else [],
    )


def manifest(db, job):
    # Left joins deliberately retain a broken application; never silently skip a recipient.
    rows = db.execute(
        """SELECT t.id AS target,t.name,t.applied,h.source,s.hash FROM hwpx_targets t
        JOIN hwpx_collections c ON c.id=t.collection
        LEFT JOIN hwpx_submissions h ON h.id=t.applied AND h.target=t.id
        LEFT JOIN sources s ON s.id=h.source AND s.owner=('@account-' || c.manager)
        WHERE t.collection=? AND t.applied IS NOT NULL ORDER BY t.ordinal""",
        (job,),
    )
    return [dict(r) for r in rows]


class Superseded(Exception):
    pass


def claim(store, job):
    key = uid("C")
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            """UPDATE collection_runs SET lease=?,expires=? WHERE job=? AND state='pending'
                         AND (lease IS NULL OR expires<=?)""",
            (key, now() + 150, job, now()),
        ).rowcount:
            return None
        task = db.execute(
            """SELECT r.*,c.manager,c.title FROM collection_runs r
                       JOIN hwpx_collections c ON c.id=r.job WHERE r.job=?""",
            (job,),
        ).fetchone()
        return dict(task), manifest(db, job)


def compile_ordered(bridge, items, *, cover=False, mode=None):
    for i, entry in enumerate(items):
        if (
            not re.fullmatch(r"[0-9a-f]{64}", entry["hash"] or "")
            or not (bridge.store.file_dir / entry["hash"]).is_file()
        ):
            return dict(error="missing", failed=i)
    if not items:
        return dict(error="missing")
    if not weekly._SLOTS.acquire(blocking=False):
        return dict(error="busy")
    try:
        hashes = [entry["hash"] for entry in items]
        if mode:
            return weekly.combine_sources(bridge, hashes, collection=True, guide=(mode, [r["name"] for r in items]))
        return weekly.combine_sources(bridge, hashes, collection=True, cover=cover)
    finally:
        weekly._SLOTS.release()


def publish(store, task, items, report):
    job = task["job"]

    def reserve(db, sid, status):
        if status not in ("extracted", "partial", "empty"):
            raise ValueError("invalid output")
        if not db.execute(
            """UPDATE collection_runs SET state='ready',lease=NULL,expires=NULL,
                         problem=NULL,failed=NULL WHERE job=? AND generation=? AND lease=?""",
            (job, task["generation"], task["lease"]),
        ).rowcount or items != manifest(db, job):
            raise Superseded
        first = db.execute(
            "SELECT source FROM collection_results WHERE job=? ORDER BY generation LIMIT 1", (job,)
        ).fetchone()
        db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, first[0] if first else sid, ""))
        db.execute(
            """INSERT INTO collection_results(source,job,generation,manifest,requested,created,pages)
                   VALUES(?,?,?,?,?,?,?)""",
            (sid, job, task["generation"], dump(items), task["requested"], now(), report["pages"]),
        )

    name = re.sub(r"[\\/\x00-\x1f]", "_", task["title"])[:174] + " 전체취합본.hwpx"
    ingest(
        store,
        "@account-" + task["manager"],
        name,
        report["hwpx"],
        reserve_version=reserve,
        defer_vectors=True,
        allow_empty_hwpx=True,
        upload_limit=MAX_UPLOAD,
    )


def build(bridge, job, *, stop=None):
    store = bridge.store
    work = claim(store, job)
    if not work:
        return
    task, items = work
    failure = position = None
    detail = None
    try:
        if stop and stop.is_set():
            return
        report = compile_ordered(bridge, items)
        detail = report.get("difference")
        if not report.get("error"):
            publish(store, task, items, report)
            return
        if report["error"] != "busy":
            failure, position = report["error"], report.get("failed")
    except (Superseded, Busy):
        # Keep the run pending on parser contention. No receipt is replayed.
        pass
    except HTTPException as exc:
        failure = exc.detail
    except Exception as exc:
        if shutting_down(exc):
            return
        log.warning("Collection compilation failed (%s)", type(exc).__name__)
        failure = "integrity"
    finally:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if failure:
                agency = (
                    items[position]["name"]
                    if isinstance(position, int) and 0 <= position < len(items)
                    else ""
                )
                reason = REASONS.get(str(failure), "병합 결과를 원본과 대조하지 못했습니다. 다시 시도하세요.")
                if failure == "render":
                    if isinstance(detail, dict) and detail.get("page") and detail.get("mergedPage"):
                        reason += f" 원본 {detail['page']}쪽 · 병합본 {detail['mergedPage']}쪽."
                    reason += " 해당 제출본의 표와 쪽 나눔을 확인하세요. 개별 제출본은 열 수 있습니다."
                db.execute(
                    """UPDATE collection_runs SET state='failed',failed=?,problem=?
                           WHERE job=? AND generation=? AND lease=?""",
                    (agency, reason, job, task["generation"], task["lease"]),
                )
            db.execute(
                "UPDATE collection_runs SET lease=NULL,expires=NULL WHERE job=? AND lease=?",
                (job, task["lease"]),
            )


def backfill(store):
    # Jobs submitted before this upgrade also get an initial compilation.
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT OR IGNORE INTO collection_runs(job,generation,requested,state)
            SELECT DISTINCT collection,1,?,'pending' FROM hwpx_targets WHERE applied IS NOT NULL""",
            (now(),),
        )


def due(store, *, settle=0, batch=None):
    batch = batch or Batch()
    with store.db() as db:
        rows = db.execute(
            """SELECT job,requested,rowid FROM collection_runs
               WHERE state='pending' AND (lease IS NULL OR expires<=?) AND requested<=?
               AND (requested,rowid)>(?,?) ORDER BY requested,rowid LIMIT ?""",
            (now(), *batch.params(now()-settle)),
        ).fetchall()
    batch.advance(rows)
    return [row[0] for row in rows]


@asynccontextmanager
async def attached(bridge, *, limits=None):
    limits = limits or DocumentWorkers()
    if "compile" not in limits.queues:
        yield
        return
    batch = Batch(limits.batch)
    stop = asyncio.Event()
    await asyncio.to_thread(backfill, bridge.store)

    async def poll():
        from .form_trial import clean
        last_clean=0
        while not stop.is_set() and not limits.draining():
            if now() - last_clean >= 60:
                last_clean = now()
                try:
                    await asyncio.to_thread(clean, bridge.store)
                except Exception as exc:
                    log.warning("Form exercise cleanup deferred (%s)", type(exc).__name__)
            try:
                for job in await asyncio.to_thread(due, bridge.store, settle=2, batch=batch):
                    async with limits.slot(stop) as allowed:
                        if not allowed:
                            return
                        await asyncio.to_thread(build, bridge, job, stop=stop)
            except Exception as exc:
                log.warning("Collection compilation retry delayed (%s)", type(exc).__name__)
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except TimeoutError:
                pass

    task = asyncio.create_task(poll())
    try:
        yield
    finally:
        stop.set()
        await task
