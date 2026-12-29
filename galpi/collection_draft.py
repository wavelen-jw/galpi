"""Explicit handoff from an immutable submitted original to the existing live document."""

import asyncio

from .collection import managed
from .collection_close import ensure_open
from .team_access import document, original, require, source_row
from .team_versions import save


async def continue_writing(app, user, job, target, change, login):
    store = app.state.store
    with store.db() as db:
        db.execute("BEGIN")
        managed(db, user, job)
        ensure_open(db,job)
        item = db.execute(
            """SELECT t.*,s.hash,h.source FROM hwpx_targets t JOIN hwpx_submissions h ON h.target=t.id
               JOIN sources s ON s.id=h.source WHERE t.id=? AND t.collection=? AND h.id=?
               AND ((h.channel='weekly' AND h.id=t.applied AND EXISTS(
                     SELECT 1 FROM weekly_rounds w WHERE w.job=t.collection))
                    OR EXISTS(SELECT 1 FROM collection_mail_items i WHERE i.submission=h.id))""",
            (target, job, change.id),
        ).fetchone()
        require(item)
        team, doc = item["team"], item["doc"]
        draft = document(db, team, doc)
        base = draft["head"]
        require(base == change.base and item["applied"] == change.previous, 409)
        room = db.execute("SELECT * FROM team_rooms WHERE doc=?", (doc,)).fetchone()
        if room:
            require(room["room"] and change.stamp, 409)
            sha = source_row(db, doc, room["base"])["hash"]
        elif change.stamp:
            require(False, 409)
        elif source_row(db, doc, base)["hash"] == item["hash"]:
            return
    data = await asyncio.to_thread(original, store, item)
    if room:
        # Onedit rejects a late edit between checkpoint and finish. No source
        # is replaced without a successful save and a matching document head.
        snapshot = await app.state.team_link.snapshot(
            team, doc, user, draft, room, sha, True, login, keep_link=True, expected_stamp=change.stamp
        )
        base = snapshot["source"]
    await asyncio.to_thread(
        save,
        store,
        user,
        team,
        draft["name"],
        data,
        doc,
        base,
        collection_base=(target, change.previous),
    )
