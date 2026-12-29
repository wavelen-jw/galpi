"""Compare published receipts across weekly rounds. Never follow an unsent edit."""

from collections import defaultdict
import json

from .backend.store import dump


def _inputs(db, job):
    if not job:
        return "[]"
    return dump(sorted(r[0] for r in db.execute(
        "SELECT applied FROM hwpx_targets WHERE collection=? AND applied IS NOT NULL", (job,)
    )))


def record(db, sender, source, job, receipt):
    # A one-off delivery is a receipt too. It is not a recurring grant.
    db.execute("""INSERT INTO weekly_deliveries(receipt,sender,source,input_job,inputs)
                  VALUES(?,?,?,?,?)""", (receipt, sender, source, job, _inputs(db, job)))


def acknowledge(db, sender, job, source):
    # Keeping the exact sent edition after review needs no new submission.
    # An identical re-save in the same family is also a duplicate on send.
    # Never clear an alert for a private edit with different content.
    db.execute("""UPDATE weekly_deliveries SET inputs=?
                  WHERE sender=? AND input_job=? AND source IN (
                    SELECT sent.source FROM galpi_editions sent
                    JOIN galpi_editions review ON review.series=sent.series
                    JOIN sources a ON a.id=sent.source JOIN sources b ON b.id=review.source
                    WHERE review.source=? AND a.owner=b.owner AND a.hash=b.hash
                  )""", (_inputs(db, job), sender, job, source))


def waiting(db, jobs):
    """Return only the caller's immediate roster names with a pending deeper change.

    The caller has already checked management of the root jobs. Batch each
    level and follow only active deliveries between rounds of the same week.
    A renamed draft, a pending invalid correction or a private save is invisible.
    """
    roots = set(jobs)
    todo, seen = roots, set()
    edges, actual = defaultdict(list), defaultdict(set)
    while todo:
        seen.update(todo)
        following = set()
        for row in db.execute(
            """SELECT t.collection,t.name,t.applied,d.inputs,c.id AS child
               FROM hwpx_targets t JOIN weekly_rounds w ON w.job=t.collection
               LEFT JOIN weekly_deliveries d ON d.receipt=t.applied AND d.input_job<>''
               LEFT JOIN weekly_rounds r ON r.job=d.input_job AND r.week=w.week
               LEFT JOIN hwpx_collections c ON c.id=r.job AND c.manager=d.sender
               WHERE t.collection IN (SELECT value FROM json_each(?)) AND t.applied IS NOT NULL
               ORDER BY t.collection,t.ordinal""", (dump(sorted(todo)),)
        ):
            job, child = row["collection"], row["child"]
            actual[job].add(row["applied"])
            if child:
                following.add(child)
                edges[job].append((row["name"], child, set(json.loads(row["inputs"]))))
        todo = following - seen

    # Propagate only through the matching branch. A second copy of the same
    # plan may already have been updated for a different recipient.
    dirty = set()
    while True:
        more = {job for job, links in edges.items() if job not in dirty and any(
            child in dirty or actual[child] != inputs for _, child, inputs in links)}
        if not more:
            break
        dirty.update(more)
    return {job: [name for name, child, inputs in edges[job]
                  if child in dirty or actual[child] != inputs] for job in roots & dirty}
