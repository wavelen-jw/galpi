"""Seal a manager-reviewed edition without deleting links or working copies."""
import json
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel

from .backend.store import dump, now, uid
from .team_access import require


class Change(BaseModel):
    action: Literal["close", "reopen"]
    receipt: str = ""
    report: str = ""
    book: str = ""
    missing: list[str] = []


def receipt(db, job):
    row = db.execute("SELECT receipt FROM collection_closures WHERE job=?", (job,)).fetchone()
    return json.loads(row[0]) if row else None


def ensure_open(db, job):
    if receipt(db, job):
        raise HTTPException(423, "collection_closed")


def change(db, job, data):
    from . import collection_report as reports, collection_compile as books

    closed = receipt(db, job)
    if data.action == "reopen":
        require(closed and closed["id"] == data.receipt, 409)
        db.execute("DELETE FROM collection_closures WHERE job=?", (job,))
        db.execute("UPDATE collection_mail SET checked=NULL WHERE job=?", (job,))
        return
    ensure_open(db, job)
    mail = db.execute("SELECT * FROM collection_mail WHERE job=?", (job,)).fetchone()
    require(not mail or (mail["success"] and not mail["error"] and not mail["lease"]), 409)
    for query in (
        "SELECT 1 FROM collection_mail_items WHERE job=? AND state='candidate'",
        "SELECT 1 FROM collection_dispatch WHERE job=? AND state='pending'",
        "SELECT 1 FROM collection_mail_queue WHERE job=?",
        "SELECT 1 FROM collection_works_queue WHERE job=? AND done=0",
        """SELECT 1 FROM hwpx_targets t JOIN hwpx_submissions h ON h.target=t.id
           JOIN collection_reviews r ON r.source=h.source WHERE t.collection=? AND r.state='pending'""",
    ):
        require(not db.execute(query+" LIMIT 1", (job,)).fetchone(), 409)
    missing = [r[0] for r in db.execute(
        "SELECT id FROM hwpx_targets WHERE collection=? AND applied IS NULL ORDER BY ordinal", (job,)
    )]
    require(missing == data.missing, 409)
    records = books.manifest(db, job)
    prior = reports.latest(db, job)
    run = db.execute("SELECT * FROM collection_report_runs WHERE job=?", (job,)).fetchone()
    book = db.execute(
        """SELECT b.* FROM collection_results b JOIN collection_runs r
           ON b.job=r.job AND b.generation=r.generation WHERE b.job=? AND r.state='ready'""", (job,)
    ).fetchone()
    require(run and prior and prior["source"] == data.report
            and reports.publication(run, prior, records)[0] == "ready", 409)
    require(book and book["source"] == data.book and json.loads(book["manifest"]) == records, 409)
    stamp = now()
    db.execute("UPDATE collection_reports SET confirmed=coalesce(confirmed,?) WHERE source=?", (stamp, data.report))
    seal = dict(id=uid("Z"), time=stamp, report=data.report, book=data.book, count=len(records))
    db.execute("INSERT INTO collection_closures(job,closed,receipt) VALUES(?,?,?)", (job,stamp,dump(seal)))
