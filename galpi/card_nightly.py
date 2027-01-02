"""Nightly backfill for private document cards. No render on a library request."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime
import logging
import os
from zoneinfo import ZoneInfo

from .backend.objects import valid_key
from .backend.store import now, uid
from .card_preview import render

log = logging.getLogger("galpi.previews")
SEOUL = ZoneInfo("Asia/Seoul")
START = 2**63 - 1


def window(stamp):
    local = datetime.fromtimestamp(stamp, SEOUL)
    minute = local.hour * 60 + local.minute
    return minute < 165 or 210 <= minute < 360


def claim(store, workers, before):
    stamp = now()
    if not window(stamp):
        return [], START
    # Seek by creation order outside the write lock, including pre-upgrade documents.
    with store.file_db() as db:
        rows = db.execute("""SELECT s.id,s.owner,s.hash,s.name,s.rowid FROM sources s
            LEFT JOIN galpi_card_previews p ON p.source=s.id AND p.owner=s.owner AND p.digest=s.hash
            WHERE s.rowid<? AND s.created<=? AND s.owner LIKE '@account-%'
            AND (lower(s.name) LIKE '%.hwpx' OR lower(s.name) LIKE '%.pdf'
                 OR lower(s.name) LIKE '%.png' OR lower(s.name) LIKE '%.jpg'
                 OR lower(s.name) LIKE '%.jpeg' OR lower(s.name) LIKE '%.webp')
            AND (p.source IS NULL OR (p.image IS NULL AND p.retry_at<=?
                AND (p.attempts<3 OR p.lease IS NOT NULL)))
            ORDER BY s.rowid DESC LIMIT ?""", (before,stamp-60,stamp,workers)).fetchall()
    if not rows:
        return [], START
    jobs = []
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        active = db.execute("""SELECT count(*) FROM galpi_card_previews
            WHERE lease IS NOT NULL AND retry_at>?""",(stamp,)).fetchone()[0]
        if active >= workers or not window(now()):
            return [], before
        for sid,owner,key,name,cursor in rows:
            token = uid()
            claimed = db.execute("""INSERT INTO galpi_card_previews
                (source,owner,digest,updated,origin,lease,retry_at,attempts)
                SELECT id,owner,hash,?,'queued',?,?,1 FROM sources WHERE id=? AND owner=? AND hash=?
                ON CONFLICT(source) DO UPDATE SET owner=excluded.owner,digest=excluded.digest,
                updated=excluded.updated,origin='queued',lease=excluded.lease,retry_at=excluded.retry_at,
                image=NULL,attempts=CASE WHEN galpi_card_previews.owner=excluded.owner
                  AND galpi_card_previews.digest=excluded.digest THEN galpi_card_previews.attempts+1 ELSE 1 END
                WHERE galpi_card_previews.owner<>excluded.owner OR galpi_card_previews.digest<>excluded.digest
                  OR (galpi_card_previews.image IS NULL AND galpi_card_previews.retry_at<=?
                  AND (galpi_card_previews.attempts<3 OR galpi_card_previews.lease IS NOT NULL))
                RETURNING source""",(stamp,token,stamp+180,sid,owner,key,stamp)).fetchone()
            if claimed:
                jobs.append((sid,owner,key,token,name.rsplit(".",1)[1].lower()))
            if len(jobs)+active >= workers:
                break
    return jobs, cursor


def generate(store, assets, job):
    sid,owner,key,token,kind = job
    try:
        image = render(store,assets,key,kind) if valid_key(key) else None
        status = "night" if image else "skipped"
    except Exception as exc:
        log.warning("preview render failed kind=%s error=%s",kind,type(exc).__name__)
        image,status = None,"failed"
    stamp = now()
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        updated = db.execute("""UPDATE galpi_card_previews SET image=?,origin=?,lease=NULL,
            updated=?,retry_at=?,attempts=CASE WHEN ?='skipped' THEN 3 ELSE attempts END
            WHERE source=? AND owner=? AND digest=? AND lease=?
            AND EXISTS(SELECT 1 FROM sources WHERE id=? AND owner=? AND hash=?) RETURNING source""",
            (image,status,stamp,stamp+600 if not image else 0,status,sid,owner,key,token,sid,owner,key)).fetchone()
    return status if updated else "superseded"


async def run_batch(work, workers, before=START):
    store = work.state.store
    jobs,cursor = await asyncio.to_thread(claim, store, workers, before)
    if not jobs:
        return [],cursor
    results = await asyncio.gather(*(asyncio.to_thread(generate,store,work.state.onedit.assets,job)
                                     for job in jobs), return_exceptions=True)
    if any(isinstance(result, BaseException) for result in results):
        log.error("preview publication failed, lease recovery scheduled")
    return results,cursor


async def loop(work, workers, stop):
    cursor = START
    while not stop.is_set():
        delay = 60
        if window(now()):
            try:
                results,cursor = await run_batch(work,workers,cursor)
                if results:
                    log.info("nightly previews processed=%d saved=%d",len(results),results.count("night"))
                    delay = 0.1
                elif cursor == START:
                    delay = 300
            except Exception as exc:
                log.error("nightly preview batch failed error=%s",type(exc).__name__)
        else:
            cursor = START
        try:
            await asyncio.wait_for(stop.wait(),delay)
        except asyncio.TimeoutError:
            pass


@asynccontextmanager
async def attached(work, *, enabled):
    workers = min(4,max(0,int(os.getenv("GALPI_PREVIEW_WORKERS","3"))))
    if not enabled or not workers:
        yield
        return
    stop = asyncio.Event()
    task = asyncio.create_task(loop(work,workers,stop))
    try:
        yield
    finally:
        stop.set()
        await task
