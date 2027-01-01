"""Resumable PDF recognition. Persist page numbers only, never replace cited blocks."""
import asyncio
import json
import logging
import time
from ..document_workers import DocumentWorkers
from .embeddings import contract
from .extraction import MAX_BLOCKS, MAX_CHARS, novel_lines
from .materials import embedding_input, insert_blocks
from .objects import InvalidOriginal, open_verified
from .ocr import UPLOAD_FORMATS, ScanBudget
from .postgres import StorageUnavailable
from .store import dump

KEY = "ocr.pdf.v1."
FAILED = "ocr.retry.v1."


def save(db, sid, pages, failed, lease=0):
    db.execute("DELETE FROM settings WHERE name IN (?,?)", (KEY+sid, FAILED+sid))
    if pages or failed:
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                   ((KEY if pages else FAILED)+sid, dump([pages, failed, lease])))


def info(db, sid):
    row = db.execute("SELECT value FROM settings WHERE name IN (?,?)", (KEY+sid, FAILED+sid)).fetchone()
    pages, failed, _ = json.loads(row[0]) if row else ([], [], 0)
    return dict(remaining=len(pages), failed=len(failed), pages=failed[:20])


def retry(db, owner, sid):
    row = db.execute("SELECT value FROM settings WHERE name=?", (FAILED+sid,)).fetchone()
    if not row:
        return False
    source = db.execute("SELECT warnings FROM sources WHERE id=? AND owner=? AND approved=1", (sid,owner)).fetchone()
    if not source:
        return False
    pages = json.loads(row[0])[1]
    if not db.execute("DELETE FROM settings WHERE name=? AND value=?", (FAILED+sid,row[0])).rowcount:
        return False
    save(db,sid,pages,[])
    db.execute("UPDATE sources SET status='partial',warnings=? WHERE id=?",
               (dump(sorted(set(json.loads(source[0])) | {"ocr_pending"})),sid))
    return True


def claim(store, batch=None):
    with store.db() as db:
        if batch is None:
            rows = db.execute("SELECT name,value FROM settings WHERE starts_with(name,?) ORDER BY rowid",
                              (KEY,)).fetchall()
        else:
            # A leased first page must not hide every other document. Only
            # OCR queue entries are JSON arrays, unrelated settings can be text.
            rows = db.execute(
                """SELECT name,value FROM settings
                   WHERE CASE WHEN starts_with(name,?) THEN (value::json->>2)::double precision<=? END
                   ORDER BY rowid LIMIT ?""", (KEY, time.time(), batch)
            ).fetchall()
        for key, raw in rows:
            pages, failed, lease = json.loads(raw)
            if lease > time.time():
                continue
            stamp = dump([pages, failed, time.time()+150])
            if not db.execute("UPDATE settings SET value=? WHERE name=? AND value=?", (stamp,key,raw)).rowcount:
                continue
            sid = key[len(KEY):]
            source = db.execute("SELECT owner,hash,approved FROM sources WHERE id=?", (sid,)).fetchone()
            if not source or not source["approved"]:
                save(db,sid,[],failed+pages if source else [])
                continue
            return sid, source["owner"], source["hash"], pages, failed, stamp
    return None


def step(store, batch=None):
    job = claim(store, batch)
    if not job:
        return False
    sid, owner, fingerprint, pages, failed, stamp = job
    page = pages.pop(0)
    started=time.monotonic()
    scans, notes = ScanBudget(), set()
    try:
        with open_verified(store.file_dir / fingerprint, fingerprint) as original:
            data = original.read()
    except OSError:
        # No recognition ran. Keep the page and release only this claim,
        # without reviving deleted jobs or overwriting a newer worker.
        with store.db() as db:
            db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                       (dump([[page, *pages], failed, time.time()+4]), KEY+sid, stamp))
        return False
    try:
        text = scans.read(data, notes, page)
    except OSError:
        text = ""
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("DELETE FROM settings WHERE name=? AND value=?", (KEY+sid,stamp)).rowcount:
            return True
        source = db.execute("SELECT warnings,approved FROM sources WHERE id=? AND owner=? AND hash=?",
                            (sid,owner,fingerprint)).fetchone()
        if not source:
            return True
        if not source["approved"]:
            save(db,sid,[],failed+[page]+pages)
            return True
        marks = set(json.loads(source["warnings"]))
        native = "\n".join(r[0] for r in db.execute(
            "SELECT body FROM blocks WHERE source=? AND loc LIKE ?",(sid,f"page {page}/%")))
        n, size = db.execute("SELECT coalesce(max(n),0),coalesce(sum(length(body)),0) FROM blocks WHERE source=?",
                             (sid,)).fetchone()[:2]
        lines = list(novel_lines(text,native))
        inserted = 0
        refresh_excerpts = False
        if n+len(lines)>MAX_BLOCKS or size+sum(len(line) for _,line in lines)>MAX_CHARS:
            marks.add("ocr_limit")
            failed.append(page)
        elif not text:
            failed.append(page)
            marks.update(notes or {"ocr_failed"})
        else:
            marks.update(notes)
            if lines:
                key = contract().key
                entries = []
                for i,line in lines:
                    meta = {"grid_xywh":scans.cells[i]} if i in scans.cells else {}
                    entries.append((sid,n+len(entries)+1,f"page {page}/OCR {i}",line,dump(meta),None,
                                    key,*embedding_input({"text":line})))
                insert_blocks(db,entries)
                inserted = len(entries)
                # Preserve prior vectors while marking an indexed source for another pass.
                refresh_excerpts = db.execute(
                    "DELETE FROM galpi_skill_vectors WHERE kind='source' AND item=? AND fingerprint=''", (sid,)).rowcount
        if not pages:
            marks.discard("ocr_pending")
        if not failed:
            marks -= {"ocr_failed","ocr_limit","ocr_unavailable","ocr_busy","ocr_empty","no_extractable_text"}
        partial = pages or failed or marks-{"ocr_text","ocr_korean_v5","ocr_grid_fallback","ocr_cpu_fallback"}
        db.execute("UPDATE sources SET status=?,warnings=? WHERE id=?",
                   ("partial" if partial else "extracted",dump(sorted(marks)),sid))
        save(db,sid,pages,failed)
    if (ops:=getattr(store,"ops",None)):
        ops.record("ocr.page",status=422 if page in failed else 200,
                   ms=(time.monotonic()-started)*1000,data={"pages":1,"count":inserted})
    index = getattr(store,"history_index",None)
    if index and inserted:
        index.submit_file(owner,sid)
        if refresh_excerpts:
            index.submit_skill(owner, "source", sid)
    return True


async def run(store, *, limits=None):
    limits = limits or DocumentWorkers()
    if "ocr" not in limits.queues:
        return
    paused = False
    while not limits.draining():
        try:
            async with limits.slot() as allowed:
                if not allowed:
                    return
                more = await asyncio.to_thread(step, store, limits.batch)
        except StorageUnavailable:
            # Repeated driver traces include connection details. Record the
            # outage once and keep the usual cadence for the next claim.
            if not paused:
                logging.getLogger(__name__).warning("PDF scan worker paused, storage unavailable")
            paused = True
            more = False
        except Exception:
            logging.getLogger(__name__).exception("PDF scan worker paused")
            more = False
        else:
            if paused:
                logging.getLogger(__name__).info("PDF scan worker resumed")
            paused = False
        await asyncio.sleep(0.2 if more else 4)


def preview(store,owner,sid,location):
    import base64
    import io
    import re
    from PIL import Image, ImageDraw, ImageOps
    from fastapi import HTTPException
    match = re.fullmatch(r"(?:page ([1-9][0-9]{0,4})|image)/OCR [0-9]+",location)
    if not match:
        raise HTTPException(404)
    with store.db() as db:
        row = db.execute("""SELECT s.hash,b.structure,s.name FROM sources s JOIN blocks b ON b.source=s.id
                            WHERE s.id=? AND s.owner=? AND b.loc=?""",(sid,owner,location)).fetchone()
        if not row:
            raise HTTPException(404)
    try:
        with open_verified(store.file_dir / row[0], row[0]) as stream:
            data = stream.read()
    except InvalidOriginal:
        raise HTTPException(409, "original_file_changed") from None
    except OSError:
        raise HTTPException(503, "attachment_storage_unavailable") from None
    if match[1]:
        budget = ScanBudget()
        budget.deadline = time.monotonic()+12
        data = budget._run("pdftoppm",["-f",match[1],"-l",match[1],"-singlefile","-scale-to","2400","-gray","-"],data)
    formats = ("PPM",) if match[1] else UPLOAD_FORMATS
    with Image.open(io.BytesIO(data), formats=formats) as original:
        if original.width*original.height>24_000_000:
            raise HTTPException(413)
        image = ImageOps.exif_transpose(original).convert("RGB")
    image.thumbnail((3200,3200))
    box = json.loads(row[1] or "{}").get("grid_xywh")
    if box:
        x,y,w,h=box
        ImageDraw.Draw(image).rectangle((x,y,x+w,y+h),outline="#cf4520",width=5)
    image.thumbnail((1440,1800))
    out = io.BytesIO()
    image.save(out,format="JPEG",quality=85)
    return {"image":base64.b64encode(out.getvalue()).decode(),"cell":bool(box)}
