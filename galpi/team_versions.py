"""Publish a team edition for a member, a live panel or a collection handoff.

Callers share the same checks at reservation time, including the final
membership, immutable base edition and live room checks inside the write.
"""
from pathlib import Path

from fastapi import HTTPException

from . import sharing
from .backend.extraction import MAX_UPLOAD
from .backend.materials import ingest
from .backend.store import digest, uid
from .team_access import document, member, panel_member, require, source_row
from .web_access import identify


def check_base(db, team, doc, base, name, room=None):
    if not doc:
        require(not base and not room, 409)
        return
    d = document(db, team, doc)
    active = db.execute("SELECT room FROM team_rooms WHERE doc=?", (doc,)).fetchone()
    if active and not room:
        raise HTTPException(409, "history_live")
    require(
        d["head"] == base
        and (bool(active) == bool(room))
        and (not active or active["room"] == room),
        409,
    )
    require(Path(d["name"]).suffix.lower() == Path(name).suffix.lower(), 422)


def save(
    store,
    account,
    team,
    name,
    data,
    doc="",
    base="",
    *,
    personal="",
    restored="",
    room=None,
    point=None,
    login=None,
    submission=None,
    collection_base=None,
):
    """Extraction outside the write lock. Publish bytes, blocks and head in one transaction."""
    key = doc or uid("T")
    fingerprint = digest(data)
    added = {}

    def authorization(db):
        grant = member(db, team, account, ("owner", "edit"))
        policy = sharing.space_policy(db, team)
        require(grant["role"] == "owner" or policy.contribute, 403)
        return grant["grant_id"], policy.revision

    with store.db() as db:
        link = sharing.binding(db, team)
        adding = bool(link and link["space"] and not link["doc"] and not doc)
        if adding:
            require(not any((base, personal, restored, room, submission, collection_base)), 409)
            permission = authorization(db)
        elif link:
            require(doc and link["doc"] == doc, 409)
            canonical = document(db,team,doc)["name"]
            require(Path(canonical).suffix.lower()==Path(name).suffix.lower(),422)
            name = canonical
    owner = link["owner"] if link else "@team-" + team

    class Reused(Exception):
        pass

    def reserve(db, sid, status):
        if submission:
            require(room and not restored and not personal, 409)
            submission.check(db, team, doc, room)
        elif room and not restored:
            panel_member(db, team, doc, account, ("owner", "edit"))
        else:
            member(db, team, account, ("owner",) if restored else ("owner", "edit"))
        current = sharing.binding(db, team)
        require(bool(current) == bool(link), 409)
        if personal:
            require(
                db.execute(
                    "SELECT 1 FROM sources WHERE id=? AND owner=? AND hash=?",
                    (personal, "@account-" + account, fingerprint),
                ).fetchone()
            )
        if room:
            if not submission:
                require(login and identify(db, login) == account, 403)
            existing = db.execute(
                """SELECT source FROM team_versions
                                     WHERE room=? AND point=? AND doc=?""",
                (room, point, doc),
            ).fetchone()
            if existing:
                raise Reused(existing[0])
        if collection_base:
            require(db.execute(
                "UPDATE hwpx_targets SET dirty=0 WHERE id=? AND applied IS ? AND doc=? AND team=?",
                (*collection_base,doc,team)).rowcount,409)
        check_base(db, team, doc, base, name, room)
        if link:
            from . import editions, workspace
            if adding:
                require(current["space"] == link["space"] and current["owner"] == owner
                        and not current["doc"] and authorization(db) == permission, 409)
                # Never inherit a similarly named personal document's history.
                db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid, sid, ""))
                workspace.connect(db, sid, link["space"])
                row = dict(id=sid, series=sid, name=name, version=1, workspace=link["space"])
                child = sharing.attach(db, owner, row, team)
                db.execute("UPDATE team_versions SET author=? WHERE source=?", (account, sid))
                added.update(team=child, doc=sharing.binding(db, child)["doc"])
                return
            require(current["doc"] == doc,409)
            history = editions.family(db,owner,base)
            require(history[0]["id"] == base and history[0]["workspace"] == link["space"],409)
            editions.guard_drafts(db,owner,[base])
            db.execute("INSERT INTO galpi_editions VALUES(?,?,?)",(sid,link["series"],history[0]["origin"] or ""))
            workspace.connect(db,sid,link["space"])
            sharing.clear_ai(db,store,base)
            if restored:
                db.execute("INSERT INTO galpi_edition_marks(source,restored_from) VALUES(?,?)",(sid,restored))
        if doc:
            prev = source_row(db, doc, base)
            if prev["hash"] == fingerprint and not room:
                raise Reused(base)
            number = prev["number"] + 1
            db.execute("UPDATE team_docs SET head=? WHERE id=?", (sid, key))
        else:
            number = 1
            db.execute(
                "INSERT INTO team_docs VALUES(?,?,?,?,NULL)", (key, team, name, sid)
            )
        db.execute(
            "INSERT INTO team_versions VALUES(?,?,?,?,?,?,?)",
            (sid, key, number, account, restored or None, room, point),
        )
        if submission:
            # A later status check may reject submission after a peer edit.
            # Keep the saved draft usable by already-open member clients.
            require(db.execute(
                """UPDATE team_live_binding SET saved=?,head=?,revision=?
                   WHERE room=? AND generation=? AND edition=?""",
                (sid, point, submission.data.revision, room,
                 submission.data.generation, submission.data.edition),
            ).rowcount, 409)

    try:
        sid = ingest(
            store,
            owner,
            name,
            data,
            reserve_version=reserve,
            upload_limit=MAX_UPLOAD,
            defer_vectors=True,
            allow_empty_hwpx=True,
        )
    except Reused as e:
        sid = e.args[0]
    except ValueError as e:
        raise HTTPException(422, "team_file") from e
    return {"doc": key, "source": sid, **added}
