"""Private workspace overview. Links never grant source access or publish chat content."""
import json
from typing import Annotated
from fastapi import HTTPException
from pydantic import BaseModel
from . import edition_pages, workspace
from .backend.store import dump, digest


class Archive(BaseModel):
    source: str
    enabled: bool


class Link(BaseModel):
    workspace: str
    chat: str = ""
    source: str = ""
    enabled: bool = True


def preference(owner,space):
    return "galpi.hub."+digest(dump([owner,space]).encode())


def read(db,owner,space):
    edition_pages.member(owner)
    if not space:
        raise HTTPException(422)
    workspace.require_workspace(db,owner,space)
    row=db.execute("SELECT value FROM settings WHERE name=?",(preference(owner,space),)).fetchone()
    return json.loads(row[0]) if row else {"chats":[],"pins":[]}


def link(db,owner,op):
    prefs=read(db,owner,op.workspace)
    if bool(op.chat)==bool(op.source):
        raise HTTPException(422)
    if op.chat:
        if not db.execute("""SELECT 1 FROM active_chats c WHERE owner=? AND id=? AND head IS NOT NULL
                          AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)""",
                          (owner,op.chat)).fetchone():
            raise HTTPException(404)
        items,ident=prefs["chats"],op.chat
    else:
        docs=edition_pages.documents(db,owner,[op.source])
        if not docs or docs[0]["workspace"]!=op.workspace:
            raise HTTPException(404)
        items,ident=prefs["pins"],docs[0]["series"]
    if ident in items:
        items.remove(ident)
    if op.enabled:
        items.insert(0,ident)
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(preference(owner,op.workspace),dump(prefs)))
    return {}


def overview(db,owner,space):
    prefs=read(db,owner,space)
    args=dict(o=owner,w=space,folder=workspace.bucket(space),manual=dump(prefs["chats"]),pins=dump(prefs["pins"]))
    chats=db.execute("""SELECT c.id,c.title,c.updated,t.workspace FROM active_chats c
        JOIN turns t ON t.id=c.head AND t.owner=c.owner
        WHERE c.owner=:o AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)
        AND (t.workspace=:w OR c.id IN (SELECT chat FROM chat_nav WHERE owner=:o AND section=:folder) OR c.id IN (SELECT value FROM json_each(:manual))
        OR c.id IN (SELECT l.chat FROM galpi_file_keys k JOIN galpi_file_links l ON k.source=l.source
                    WHERE k.owner=:o AND k.space=:w)
        OR c.id IN (SELECT d.chat FROM galpi_desk d JOIN galpi_file_keys k ON k.source=d.source
                    WHERE d.owner=:o AND k.owner=:o AND k.space=:w))
        ORDER BY c.updated DESC,c.id DESC""",args).fetchall()
    choices=db.execute("""SELECT m.id,m.body,m.source,m.updated FROM active_memories m
        JOIN galpi_decisions d ON d.memory=m.id JOIN turns t ON t.id=m.source AND t.owner=m.owner AND t.workspace=m.scope
        JOIN users u ON u.id=m.owner WHERE m.owner=? AND m.scope=? AND m.confirmed=1 AND m.active=1
        AND d.ended IS NULL AND d.withdrawn IS NULL AND t.status='completed'
        AND (d.side<>'answer' OR t.epoch=u.epoch)
        AND NOT EXISTS(SELECT 1 FROM withheld WHERE owner=m.owner AND turn=m.source)
        ORDER BY m.updated DESC,m.rowid DESC LIMIT 50""",(owner,space)).fetchall()
    # A workspace without pins needs only its confirmed versions. Joining every
    # revision to resolve a series name here is unnecessary for the common case.
    if prefs["pins"]:
        featured_query = """SELECT k.source FROM galpi_file_keys k
            LEFT JOIN galpi_editions e ON e.source=k.source
            LEFT JOIN galpi_edition_marks m ON m.source=k.source
            WHERE k.owner=:o AND k.space=:w AND (coalesce(e.series,k.source) IN (SELECT value FROM json_each(:pins))
            OR m.is_final=1) ORDER BY k.created DESC,k.seq DESC"""
    else:
        featured_query = """SELECT k.source FROM galpi_edition_marks m
            JOIN galpi_file_keys k ON k.source=m.source
            WHERE m.is_final=1 AND k.owner=:o AND k.space=:w ORDER BY k.created DESC,k.seq DESC"""
    ids=[r[0] for r in db.execute(featured_query,args)]
    docs=edition_pages.documents(db,owner,ids,heads=True)
    featured=[d for d in docs if d["id"]==d["newest"] and d["series"] in prefs["pins"]]
    featured.extend(d for d in docs if d["final"] and d not in featured)
    if not featured:
        featured=edition_pages.page(db,owner,edition_pages.Page(workspace=space),limit=3)["docs"]
    reviews=db.execute("""SELECT d.team,d.id AS doc,d.name,d.head AS source,
            (SELECT count(*) FROM team_notes n WHERE n.doc=d.id AND NOT n.done) AS notes,
            EXISTS(SELECT 1 FROM settings w WHERE w.name=('galpi.review.' || d.id) AND w.value=d.head) AS reviewing
        FROM galpi_shares a JOIN team_docs d ON a.doc=d.id JOIN team_members g ON g.team=d.team
        WHERE a.owner=? AND a.space=? AND g.account=? AND g.joined=1
        ORDER BY d.name""",(owner,space,owner.removeprefix("@account-"))).fetchall()
    return dict(reviews=[dict(r) for r in reviews if r["notes"] or r["reviewing"]],chats=[dict(r) for r in chats],decisions=[dict(r) for r in choices],
                documents=featured,pins=prefs["pins"],manual=prefs["chats"])


def chat_counts(db, owner):
    """Count the same distinct conversations as overview without reading message bodies."""
    edition_pages.member(owner)
    names = [item["name"] for item in workspace.catalog(db, owner)]
    if not names:
        return {}
    folders = {workspace.bucket(name): name for name in names}
    keys = {preference(owner, name): name for name in names}
    manual = [(keys[row[0]], chat) for row in db.execute(
        "SELECT name,value FROM settings WHERE name IN (SELECT value FROM json_each(?))",
        (dump(list(keys)),)) for chat in json.loads(row[1])["chats"]]
    pairs = db.execute("""WITH eligible AS (
        SELECT c.id, t.workspace FROM active_chats c JOIN turns t ON t.id=c.head AND t.owner=c.owner
        WHERE c.owner=:o AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)
    )
    SELECT id, workspace, 0 FROM eligible
    UNION ALL SELECT c.id,n.section,1 FROM eligible c JOIN chat_nav n ON c.id=n.chat WHERE n.owner=:o
    UNION ALL SELECT c.id,k.space,0 FROM eligible c JOIN galpi_file_links l ON l.chat=c.id
        JOIN galpi_file_keys k ON k.source=l.source WHERE k.owner=:o
    UNION ALL SELECT c.id,k.space,0 FROM eligible c JOIN galpi_desk d ON d.chat=c.id
        JOIN galpi_file_keys k ON k.source=d.source WHERE d.owner=:o AND k.owner=:o""", {"o": owner})
    by_space = {name: set() for name in names}
    eligible = set()
    for chat, key, nav in pairs:
        eligible.add(chat)
        space = folders.get(key) if nav else key
        if space in by_space:
            by_space[space].add(chat)
    for space, chat in manual:
        if chat in eligible:
            by_space[space].add(chat)
    return {name: len(chats) for name, chats in by_space.items()}


def install(routes,store,auth):
    @routes.put("/workspace-hub/archive")
    def mark(op:Archive,o:Annotated[str,auth]):
        edition_pages.member(o)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sources WHERE id=? AND owner=?",(op.source,o)).fetchone():
                raise HTTPException(404)
            key="galpi.archived."+op.source
            if op.enabled:
                db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,o))
            else:
                db.execute("DELETE FROM settings WHERE name=? AND value=?",(key,o))
            return {}

    @routes.get("/workspace-hub/counts")
    def counts(o:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN")
            return chat_counts(db, o)

    @routes.get("/workspace-hub")
    def summary(workspace:str,o:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN")
            return overview(db,o,workspace)

    @routes.put("/workspace-hub")
    def connect(op:Link,o:Annotated[str,auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return link(db,o,op)
