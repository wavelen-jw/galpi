"""Separate receipt and application. All transitions use the caller's write transaction."""

import json

from .backend.store import dump, now
from .teams import require


def grant_extract(db, job, source):
    """A new immutable submission only, never its draft or a general file permission."""
    db.execute("""INSERT INTO settings(name,value)
                  SELECT 'collection.extract.'||?,job||':'||destination
                  FROM collection_report_runs WHERE job=? AND destination<>''""", (source, job))


def pending(db, target):
    row = db.execute(
        """SELECT h.id,coalesce(p.submitted,h.submitted) AS time,coalesce(p.number,h.number) AS number,r.issues
        FROM hwpx_submissions h JOIN collection_reviews r ON r.source=h.source
        LEFT JOIN collection_points p ON p.submission=h.id
        WHERE h.target=? AND r.state='pending' ORDER BY p.rowid DESC LIMIT 1""",
        (target,),
    ).fetchone()
    if row:
        return dict(dict(row), issues=json.loads(row["issues"]))


def supersede(db, target):
    db.execute(
        """UPDATE collection_reviews SET state='previous',resolved=? WHERE state='pending'
        AND source IN (SELECT source FROM hwpx_submissions WHERE target=?)""",
        (now(), target),
    )


def flag(db, source, issues, state):
    db.execute(
        "INSERT INTO collection_reviews(source,issues,state) VALUES(?,?,?)", (source, dump(issues), state)
    )


def apply(db, target, key, previous, *, override=False):
    require(
        db.execute(
            """UPDATE hwpx_targets SET applied=?,dirty=0 WHERE id=? AND applied IS ?
        AND EXISTS(SELECT 1 FROM hwpx_submissions WHERE id=? AND target=?)""",
            (key, target, previous, key, target),
        ).rowcount,
        409,
    )
    if override:
        db.execute(
            """UPDATE collection_reviews SET state='overridden',resolved=?
              WHERE source=(SELECT source FROM hwpx_submissions WHERE id=?)""",
            (now(), key),
        )
    supersede(db, target)
    if key != previous:
        db.execute(
            """INSERT OR IGNORE INTO collection_runs(job,generation,requested,state)
            SELECT collection,0,?,'pending' FROM hwpx_targets WHERE id=?""",
            (now(), target),
        )
        db.execute(
            """UPDATE collection_runs SET state='pending',generation=generation+1,requested=?,
            failed=NULL,problem=NULL WHERE job=(SELECT collection FROM hwpx_targets WHERE id=?)""",
            (now(), target),
        )

        # The report and the compilation share one applied-set generation and cut-off.
        db.execute(
            """INSERT INTO collection_report_runs(job,version,generation,requested,state)
               SELECT job,1,generation,requested,'pending' FROM collection_runs
               WHERE job=(SELECT collection FROM hwpx_targets WHERE id=?)
               ON CONFLICT(job) DO UPDATE SET version=collection_report_runs.version+1,
               generation=excluded.generation,requested=excluded.requested,state='pending',problem=NULL""",
            (target,),
        )


def accept(db, job, target, key, previous):
    row = db.execute(
        """SELECT t.applied,r.state FROM hwpx_targets t JOIN hwpx_submissions h ON h.target=t.id
         JOIN collection_reviews r ON r.source=h.source WHERE t.collection=? AND t.id=? AND h.id=?""",
        (job, target, key),
    ).fetchone()
    require(row)
    if row["applied"] == key and row["state"] == "overridden":
        return
    require(row["state"] == "pending" and row["applied"] == previous, 409)
    apply(db, target, key, previous, override=True)


def request_text(title, name, issues):
    reasons = "\n".join(f"- {issue['location']} · {issue['reason']}" for issue in issues)
    return (
        f"{name} 담당자님, ‘{title}’ 제출 자료의 다음 항목을 확인해 주세요.\n{reasons}\n"
        "보완 후 작성 링크에서 수정 제출하거나 정정한 HWPX를 회신해 주세요."
    )
