"""Recycle personal files without copying blobs, editing versions or changing any team grant."""
import json
import os
from itertools import batched
from typing import Annotated

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import edition_pages, editions, file_access, sharing, workspace, work_memo
from .backend.store import dump, now, uid

PREFIX = "galpi.bin."


class Target(BaseModel):
    source: str = ""
    workspace: str = ""


class EmptyBin(BaseModel):
    # Never accept an unqualified "delete everything", even on an empty page.
    items: list[str] = Field(min_length=1)


def available(db, owner, at):
    key_prefix = prefix(owner)
    for key, raw in db.execute("SELECT name,value FROM settings WHERE name LIKE ? ORDER BY rowid DESC",
                               (key_prefix+"%",)):
        if key.startswith(key_prefix) and (item := json.loads(raw))["expires"] > at:
            yield item


def prefix(owner):
    return PREFIX + owner + "."


def _remember_versions(db, owner, source_ids):
    """Reserve the highest version seen for each name, including earlier removals."""
    from .backend.materials import file_version_key
    versions = db.execute("""SELECT name,max(version) FROM sources
        WHERE owner=? AND id IN (SELECT value FROM json_each(?)) GROUP BY name""",(owner,source_ids))
    for batch in batched(versions, 256):
        marks = {file_version_key(owner, name): version for name, version in batch}
        previous = {name:int(value) for name, value in db.execute(
            "SELECT name,value FROM settings WHERE name IN (SELECT value FROM json_each(?))",
            (dump(list(marks)),))}
        changes = [(name,str(v)) for name,v in marks.items() if name not in previous or previous[name]<v]
        if changes:
            db.executemany("INSERT OR REPLACE INTO settings VALUES(?,?)",changes)


def retention_days():
    return max(1, int(os.getenv("GALPI_FILE_TRASH_DAYS", "30")))


def archive(db, owner, target):
    edition_pages.member(owner)
    space = target.workspace
    if bool(space) == bool(target.source):
        raise HTTPException(422)
    folder = None
    parents = {}
    if target.source:
        row = db.execute("""SELECT s.name,k.space,s.version FROM sources s JOIN galpi_file_keys k ON s.id=k.source
                            WHERE s.owner=? AND s.id=?""",(owner,target.source)).fetchone()
        if not row:
            raise HTTPException(404)
        name,space,version = row
        name += " · v"+str(version)
        ids = [target.source]
    catalog = {entry["name"]: entry for entry in workspace.catalog(db,owner)} if space else {}
    if target.workspace:
        folder = catalog.get(space)
        if not folder:
            raise HTTPException(404)
        parents = workspace._parents(db,owner)
        if space in parents.values():
            raise HTTPException(409,"workspace_has_children")
        if (folder.get("shared") or db.execute("""SELECT 1 FROM turns WHERE owner=? AND workspace=?
             UNION ALL SELECT 1 FROM memories WHERE owner=? AND scope=? LIMIT 1""",
             (owner,space,owner,space)).fetchone()):
            raise HTTPException(409,"workspace_not_empty")
        ids = [r[0] for r in db.execute("SELECT source FROM galpi_file_keys WHERE owner=? AND space=?",(owner,space))]
        name = folder.get("title",space)
    original_path = []
    current = space
    while current in catalog:
        entry = catalog.pop(current)
        original_path.insert(0, entry.get("title") or current)
        current = entry.get("parent")
    editions.guard_drafts(db,owner,ids,deleting=True)
    token = uid()
    key = prefix(owner)+token
    if folder:
        db.execute("UPDATE settings SET name=? WHERE name=?", ("galpi.trashed-note."+token,work_memo.key(owner,space)))
        workspace.release_chats(db,owner,space)
        parents.pop(space,None)
        workspace._save_parents(db,owner,parents)
        db.execute("DELETE FROM galpi_workspaces WHERE owner=? AND name=?",(owner,space))
        db.execute("DELETE FROM galpi_discovery WHERE owner=? AND workspace=?",(owner,space))
    if ids:
        source_ids = dump(ids)
        _remember_versions(db,owner,source_ids)
        file_access.revoke_many(db,owner,ids)
        db.execute("UPDATE sources SET owner=? WHERE owner=? AND id IN (SELECT value FROM json_each(?))",
                   (key,owner,source_ids))
    days = retention_days()
    record = dict(id=token,name=name,space=space,originalPath=original_path,folder=folder,count=len(ids),expires=now()+days*86400)
    db.execute("INSERT INTO settings VALUES(?,?)",(key,dump(record)))
    return record


def restore(db,owner,token):
    edition_pages.member(owner)
    key = prefix(owner)+token
    row = db.execute("SELECT value FROM settings WHERE name=?",(key,)).fetchone()
    if not row or (item:=json.loads(row[0]))["expires"]<=now():
        raise HTTPException(404)
    folder, space = item["folder"],item["space"]
    if folder:
        title, entries = workspace.workspace_title(db,owner,item["name"])
        if any(x["name"]==space for x in entries):
            raise HTTPException(409,"workspace_name_exists")
        db.execute("INSERT INTO galpi_workspaces VALUES(?,?,?)",(owner,space,title))
        db.execute("UPDATE settings SET name=? WHERE name=?", (work_memo.key(owner,space),"galpi.trashed-note."+token))
        if folder["discoverable"]:
            db.execute("INSERT INTO galpi_discovery VALUES(?,?)",(owner,space))
        if folder.get("parent") in {x["name"] for x in entries}:
            parents=workspace._parents(db,owner)
            parents[space]=folder["parent"]
            workspace._save_parents(db,owner,parents)
    elif space:
        workspace.require_workspace(db,owner,space)
    if sharing.lookup(db,owner,space or "") or db.execute("""SELECT 1 FROM sources s
            LEFT JOIN galpi_editions e ON e.source=s.id JOIN galpi_shares a ON a.series=coalesce(e.series,s.id)
            WHERE s.owner=? AND a.owner=? AND a.space=? LIMIT 1""",(key,owner,space or "")).fetchone():
        raise HTTPException(409,"shared_history")
    db.execute("UPDATE sources SET owner=? WHERE owner=?",(owner,key))
    db.execute("DELETE FROM settings WHERE name=?",(key,))
    return item


def purge(store):
    from .backend.objects import collect
    with store.db() as db:
        if getattr(getattr(store, "live_sources", None), "registry", None):
            db.execute("DELETE FROM galpi_connector_results WHERE expires<=?", (now(),))
        expired = [r[0] for r in db.execute("SELECT name,value FROM settings WHERE name LIKE ?",(PREFIX+"%",))
                   if json.loads(r[1])["expires"]<=now()]
    for key in expired:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM settings WHERE name=?",(key,)).rowcount:
                continue
            db.execute("DELETE FROM settings WHERE name=?", ("galpi.trashed-note."+key.split(".")[-1],))
            from .backend.scan_jobs import save
            for sid, in db.execute("SELECT id FROM sources WHERE owner=?",(key,)).fetchall():
                save(db,sid,[],[])
                db.execute("DELETE FROM settings WHERE name=?",("galpi.archived."+sid,))
            db.execute("DELETE FROM blocks WHERE source IN (SELECT id FROM sources WHERE owner=?)",(key,))
            db.execute("DELETE FROM sources WHERE owner=?",(key,))
    if expired:
        collect(store)
    if registry := getattr(getattr(store, "live_sources", None), "registry", None):
        from . import connector_logins
        connector_logins.purge(registry)


def install(routes,store,auth):
    @routes.post("/workspace-bin")
    def discard(target:Target,o:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if target.workspace and any(getattr(r,"_scope",())[:2]==(o,target.workspace)
                                        for r in getattr(store,"live_sources",())):
                raise HTTPException(409,"workspace_not_empty")
            return archive(db,o,target)

    @routes.get("/workspace-bin")
    def listing(o:Annotated[str,auth], policy:bool=False):
        edition_pages.member(o)
        with store.db() as db:
            items = list(available(db, o, now()))
            return {"days":retention_days(),"items":items} if policy else items

    @routes.post("/workspace-bin/empty")
    def empty(snapshot:EmptyBin, o:Annotated[str,auth]):
        edition_pages.member(o)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            at = now()
            entries = list(available(db, o, at))
            if len(snapshot.items) != len(entries) or set(snapshot.items) != {i["id"] for i in entries}:
                raise HTTPException(409, "bin_changed")
            # End recovery atomically. Reuse the scheduled purge for physical
            # cleanup so blob sharing, notes and indexing stay consistent.
            db.executemany("UPDATE settings SET value=? WHERE name=?", [
                (dump(dict(i, expires=at)), prefix(o)+i["id"]) for i in entries
            ])
            return {"removed":len(entries)}

    @routes.post("/workspace-bin/{token}/restore")
    def undo(token:str,o:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return restore(db,o,token)
