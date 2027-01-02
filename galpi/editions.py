"""Workspace-local histories of immutable files. No renumbering of citation sources."""
from collections import defaultdict
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .backend.store import digest, dump, now, uid
from .shared import Member, inherit, spellings


SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_edition_marks(
 source TEXT PRIMARY KEY, is_final INTEGER NOT NULL DEFAULT 0, restored_from TEXT);
CREATE TRIGGER IF NOT EXISTS galpi_remove_mark AFTER DELETE ON sources BEGIN
 DELETE FROM galpi_edition_marks WHERE source=old.id;
 UPDATE galpi_edition_marks SET restored_from=NULL WHERE restored_from=old.id;
END;
"""


def families(db, owner, anchor=None, *, approved=False, anchors=None):
    """Newest first, through the caller's sources view (also for model reads).

    A pre-migration series can span workspaces. Never associate ambiguous
    branch-only files. Neither a filename nor a per-name counter identifies a family.
    """
    return _families(db, owner, anchor, approved, anchors)


def _families(db, owner, anchor, approved, anchors, *, editor_check=False):
    query = """
        SELECT s.id,s.name,s.version,s.created,s.approved,s.status,e.series,e.origin,
               CASE WHEN f.source IS NULL THEN '' ELSE nullif(f.workspace,'') END workspace,
               coalesce(m.is_final,0) is_final,m.restored_from,l.turn,l.source AS editor
        FROM sources s LEFT JOIN galpi_editions e ON e.source=s.id
        LEFT JOIN galpi_work_files f ON f.source=s.id
        LEFT JOIN galpi_edition_marks m ON m.source=s.id
        LEFT JOIN galpi_file_links l ON l.source=s.id
        WHERE s.owner=:owner AND (:approved=0 OR s.approved=1)"""
    if anchor is not None or anchors is not None:
        query += """ AND s.id IN (SELECT value FROM json_each(:ids) UNION ALL
            SELECT v.source FROM galpi_editions v WHERE v.series IN (
              SELECT a.series FROM json_each(:ids) j CROSS JOIN galpi_editions a ON a.source=j.value))"""
    query += " ORDER BY s.created DESC,s.rowid DESC"
    if editor_check:
        # A turn's temporary sources view is a retrieval allowlist. An open
        # document need not be attached. Check its lineage in this transaction
        # without granting the model a file, hash, block or search result.
        from .pg_transfer import ident
        query = ("WITH sources AS (SELECT rowid,id,owner,name,version,created,approved,status FROM "
                 + ident(db.namespace) + ".sources WHERE owner=:owner) " + query)
    rows = db.execute(query, dict(owner=owner, ids=dump(anchors if anchors is not None else [anchor]), approved=approved))
    groups = defaultdict(list)
    for row in rows:
        key = row["series"] if row["workspace"] is not None else None
        groups[key or row["id"], row["workspace"]].append(row)
    return groups.values()


def editor_source_current(db, owner, source, base, name):
    """Validate a previously authorized source without returning its metadata."""
    if not base:
        # Older editions and HWP start a separate HWPX lineage.
        from .pg_transfer import statement
        return db.pg.execute(statement("""
            SELECT EXISTS (SELECT 1 FROM {}.sources WHERE owner=%s AND id=%s
                           AND (approved=1 OR approved IS NULL))
               AND NOT EXISTS (SELECT 1 FROM {}.sources WHERE owner=%s AND name=%s)
        """, db.namespace, db.namespace), (str(owner), source, str(owner), name)).fetchone()[0]
    for group in _families(db, owner, source, False, None, editor_check=True):
        if group[0]["id"] == source:
            return source == base and group[0]["approved"] in (1, None)
    return False


def family(db, owner, sid, *, approved=False):
    for group in families(db, owner, sid, approved=approved):
        if any(r["id"] == sid for r in group):
            return group
    raise HTTPException(404, "file_unavailable")


def next_number(db, owner, sid, name, *, series=None):
    """Allocate inside the write transaction, after the host reserves a series."""
    from .backend.materials import next_file_version, file_version_key
    if series is None and not str(owner).startswith('@account-'):
        return next_file_version(db, owner, name)
    if series is None:
        row = db.execute("SELECT series FROM galpi_editions WHERE source=?", (sid,)).fetchone()
        if not row:
            return next_file_version(db, owner, name)
        series = row[0]
    # A rename must not reset vN. Never renumber historical citations or
    # recycle numbers after a version has been discarded.
    key = "galpi.series-number." + digest(dump([owner,series]).encode())
    maximum, count = db.execute("""SELECT max(s.version),count(*) FROM galpi_editions e JOIN sources s
                            ON s.id=e.source WHERE e.series=? AND s.owner=?""",(series,owner)).fetchone()
    mark = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    last = max(maximum or 0, count, int(mark[0]) if mark else 0)
    if not last:
        removed=db.execute("SELECT value FROM settings WHERE name=?",(file_version_key(owner,name),)).fetchone()
        if removed:
            last=int(removed[0])
    number=last+1
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,str(number)))
    return number


def stamp(group):
    # Detect edits, moves and other-device changes before mutating a history.
    return digest(dump([(r["id"],r["series"],r["workspace"],r["is_final"]) for r in group]).encode())


def annotate(db, owner, docs):
    if not isinstance(owner, Member):
        return docs
    by_id = {d["id"]: d for d in docs}
    for group in families(db, owner):
        revision = stamp(group)
        confirmed = next((v["id"] for v in group if v["is_final"]),None)
        for row in group:
            by_id[row["id"]].update(editions=len(group),confirmed=confirmed,newest=group[0]["id"], historyToken=revision,
                final=bool(row["is_final"]), restored=bool(row["restored_from"]),
                saved=bool(row["editor"]))
    return docs


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["confirm", "unconfirm", "restore", "split", "merge", "preview_merge"]
    token: str = Field(max_length=64)
    others: dict[str, str] = Field(default_factory=dict)


def checked(db, owner, sid, token):
    if not isinstance(owner, Member):
        raise HTTPException(404, "file_unavailable")
    group = family(db, owner, sid)
    if stamp(group) != token:
        raise HTTPException(409, "history_changed")
    if group[0]["workspace"] is None:
        raise HTTPException(409, "history_scope")
    return group


def reassign(db, rows, group_id):
    db.executemany("""INSERT INTO galpi_editions VALUES(?,?,?)
        ON CONFLICT(source) DO UPDATE SET series=excluded.series""",
        [(r["id"],group_id,r["origin"] or "") for r in rows])


def guard_drafts(db, owner, ids, *, deleting=False):
    if deleting:
        from .sharing import guard
        guard(db,ids)
    # A recovery slot must remain openable until its owner saves the draft.
    if not db.execute("SELECT 1 WHERE to_regclass('galpi_desk') IS NOT NULL").fetchone():
        return
    if db.execute("""SELECT 1 FROM galpi_desk WHERE owner=:owner AND head IS NOT NULL
                   AND (base IN (SELECT value FROM json_each(:ids))
                     OR (:deleting AND source IN (SELECT value FROM json_each(:ids)))) LIMIT 1""",
                  dict(owner=owner,ids=dump(ids),deleting=deleting)).fetchone():
        raise HTTPException(409,"history_draft")


def restore(store, db, owner, group, row):
    """An explicit new source, with the original grants, bytes and extraction.
    Never overwrite a file, advance a conversation pointer or approve a draft.
    """
    sid = row["id"]
    if sid == group[0]["id"]:
        raise HTTPException(409, "history_changed")
    guard_drafts(db,owner,[group[0]["id"]])
    src = db.execute("SELECT * FROM sources WHERE owner=? AND id=?", (owner,sid)).fetchone()
    path = store.file_dir/src["hash"]
    if not path.is_file() or digest(path.read_bytes()) != src["hash"]:
        raise HTTPException(409, "original_unavailable")
    new = uid("D")
    db.execute("""INSERT INTO sources(id,owner,name,hash,version,approved,status,warnings,created)
        SELECT ?,owner,name,hash,?,
        approved,status,warnings,? FROM sources WHERE id=? AND owner=?""",
        (new,next_number(db,owner,new,src["name"],series=row["series"]),now(),sid,owner))
    db.execute("""INSERT INTO blocks(source,n,loc,body,structure,vec,vec_contract,vec_digest,vec_plain)
        SELECT ?,n,loc,body,structure,vec,vec_contract,vec_digest,vec_plain FROM blocks WHERE source=?""",(new,sid))
    db.execute("""INSERT INTO source_media SELECT ?,name,loc,mime,data
        FROM source_media WHERE source=?""",(new,sid))
    db.execute("INSERT INTO galpi_editions VALUES(?,?,?)",(new,row["series"],row["origin"]))
    db.execute("INSERT INTO galpi_edition_marks(source,restored_from) VALUES(?,?)",(new,sid))
    if row["workspace"]:
        db.execute("INSERT INTO galpi_work_files VALUES(?,?)",(new,row["workspace"]))
    store.index_file(db,new,src["name"])
    inherit(db,owner,new,(sid,))
    return new


def change(store, owner, sid, op):
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        group = checked(db, owner, sid, op.token)
        row = next(r for r in group if r["id"] == sid)
        from .sharing import guard
        if op.action == "restore":
            return {"id": restore(store, db, owner, group, row)}
        if op.action == "split":
            if len(group) < 2:
                raise HTTPException(409, "history_changed")
            guard(db,[r["id"] for r in group])
            reassign(db,[row],uid("G"))
        elif op.action in ("merge", "preview_merge"):
            if not op.others:
                raise HTTPException(422, "history_target")
            combined = list(group)
            seen = {group[0]["id"]}
            for target, token in op.others.items():
                other = checked(db,owner,target,token)
                if group[0]["workspace"] != other[0]["workspace"]:
                    raise HTTPException(409, "history_scope")
                if other[0]["id"] in seen:
                    raise HTTPException(409, "history_changed")
                seen.add(other[0]["id"])
                combined.extend(other)
            if sum(r["is_final"] for r in combined)>1:
                raise HTTPException(409, "two_finals")
            guard_drafts(db,owner,list(seen))
            guard(db,list(seen))
            if op.action == "preview_merge":
                # Use the same order as _families, including simultaneous uploads.
                ids = dump([r["id"] for r in combined])
                return {"versions": [dict(item) for item in db.execute(
                    """SELECT name,version,created FROM sources WHERE owner=?
                       AND id IN (SELECT value FROM json_each(?))
                       ORDER BY created DESC,rowid DESC""", (owner, ids))]}
            reassign(db,combined,group[0]["series"] or group[0]["id"])
        else:
            if db.execute("SELECT 1 WHERE to_regclass('galpi_shares') IS NOT NULL").fetchone():
                db.execute("""UPDATE team_docs SET final=(SELECT source FROM team_versions
                    WHERE doc=team_docs.id AND source=?) WHERE head=?""",
                    (sid if op.action=="confirm" else "",group[0]["id"]))
                if op.action=="confirm" and not row["is_final"]:
                    from .work_review import notify
                    for team,doc in db.execute("SELECT team,id FROM team_docs WHERE final=? AND head=?",(sid,group[0]["id"])).fetchall():
                        db.execute("DELETE FROM settings WHERE name=? AND value=?",("galpi.review."+doc,sid))
                        notify(db,team,doc,sid,owner.removeprefix("@account-"),"문서 확정")
            if op.action=="unconfirm" and not row["is_final"]:
                raise HTTPException(409,"history_changed")
            db.executemany("UPDATE galpi_edition_marks SET is_final=0 WHERE source=?",
                           [(r["id"],) for r in group if r["is_final"]])
            if op.action == "confirm":
                db.execute("""INSERT INTO galpi_edition_marks(source,is_final) VALUES(?,1)
                    ON CONFLICT(source) DO UPDATE SET is_final=1""",(sid,))
        return {"id":sid}


def identical(db, owner, name, fingerprint, workspace, rows):
    """Reuse exact bytes within the selected family, or same name and workspace.
    An old copy can be attached, but re-uploading it is not a restore operation.
    """
    if rows:
        found = db.execute("""SELECT id FROM sources WHERE owner=? AND hash=?
          AND id IN (SELECT value FROM json_each(?)) ORDER BY rowid DESC LIMIT 1""",
          (owner,fingerprint,dump([r["id"] for r in rows]))).fetchone()
    else:
        found = db.execute("""SELECT s.id FROM sources s LEFT JOIN galpi_work_files w ON w.source=s.id
            WHERE s.owner=? AND s.name IN (?,?,?) AND s.hash=?
            AND (CASE WHEN w.source IS NULL THEN '' ELSE nullif(w.workspace,'') END)=?
            ORDER BY s.rowid DESC LIMIT 1""",(owner,*spellings(name),fingerprint,workspace)).fetchone()
    return found[0] if found else None


def guard_upload(db, owner, sid, workspace):
    # reserve_version runs before the new sources row exists.
    rows = db.execute("""SELECT s.id FROM galpi_editions e CROSS JOIN sources s ON e.source=s.id
        LEFT JOIN galpi_work_files f ON f.source=s.id
        WHERE e.series=(SELECT series FROM galpi_editions WHERE source=?) AND s.owner=?
          AND (CASE WHEN f.source IS NULL THEN '' ELSE nullif(f.workspace,'') END)=?""",
        (sid,owner,workspace))
    guard_drafts(db,owner,[r[0] for r in rows])


def signals(group, sid):
    """Only expose the editions visible in this model request."""
    final = next((r["id"] for r in group if r["is_final"]), None)
    if not final and len(group)==1:
        return {}
    latest = group[0]["id"]
    data = dict(latest_source=latest, latest_available=sid==latest)
    if final:
        data.update(confirmed_source=final, confirmed_edition=final==sid)
    return data


def diversify(db, owner, order, exact):
    """Within a matching family, promote the confirmed and latest hits.

    Preserve the best hit of each family before repeated historical copies.
    Exact phrases keep priority; an unmatched edition never replaces a hit.
    """
    rows = db.execute("""SELECT b.id,s.id sid,e.series,f.workspace,f.source,
                          m.is_final,s.created,s.rowid
       FROM json_each(?) k CROSS JOIN blocks b ON b.id=k.value
       CROSS JOIN sources s ON b.source=s.id
       LEFT JOIN galpi_editions e ON e.source=s.id
       LEFT JOIN galpi_work_files f ON f.source=s.id
       LEFT JOIN galpi_edition_marks m ON m.source=s.id
       WHERE s.owner=? AND s.approved=1 ORDER BY k.key""", (dump(order),owner))
    buckets = defaultdict(list)
    for r in rows:
        series = r["series"] if not r["source"] or r["workspace"] else None
        buckets[r["id"] not in exact,series or r["sid"],r["workspace"]].append(r)
    # Preserve hybrid ranking for independent documents and within an edition.
    positions = {key:i for i,key in enumerate(order)}
    ranked = []
    for (inexact,_,_), hits in buckets.items():
        if len({r["sid"] for r in hits})==1:
            ranked.extend((inexact,0,positions[r["id"]],0,r["id"]) for r in hits)
            continue
        best = positions[hits[0]["id"]]
        current = max(hits, key=lambda r:(r["created"],r["rowid"]))["sid"]
        # Show one passage of each lead edition together; retain every other
        # address in its original relevance order after the leading results.
        seen = set()
        for r in hits:
            key = r["sid"]
            if (r["is_final"] or key==current) and key not in seen:
                ranked.append((inexact,0,best,int(not r["is_final"]),r["id"]))
            else:
                ranked.append((inexact,1,positions[r["id"]],0,r["id"]))
            seen.add(key)
    return [item[-1] for item in sorted(ranked)]
