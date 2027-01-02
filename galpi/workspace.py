"""Optional links to the existing work label. They never grant a file permission.

One link per immutable file version. Chat/branch scope is still the original
turn.workspace. Cross-work discovery requires both a specific owner opt-in
and history enabled on an otherwise unscoped request to the home model.
"""
import json
from . import shared as accounts, editions, edition_review, edition_pages, memory_import
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_work_files(
    source TEXT PRIMARY KEY, workspace TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS galpi_unlink_file AFTER DELETE ON sources
    BEGIN DELETE FROM galpi_work_files WHERE source=old.id; END;
CREATE TABLE IF NOT EXISTS galpi_discovery(
    owner TEXT, workspace TEXT, PRIMARY KEY(owner,workspace));
CREATE TABLE IF NOT EXISTS galpi_workspaces(
    owner TEXT NOT NULL, name TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(owner,name));
"""


class CatalogQuery(BaseModel):
    model_config=ConfigDict(extra="forbid")
    query: str=Field(default="",max_length=256)


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace: str = Field(max_length=200)
    previous: str | None = Field(max_length=200)


class FileLink(Link):
    historyToken: str | None = None


class ChatLink(Link):
    head: str


class MemoryReconnect(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    confirmation: str = Field(pattern=r"^[0-9a-f]{64}$")


class Automatic(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool


class WorkspaceTitle(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)


class WorkspaceCreate(WorkspaceTitle):
    parent: str | None = Field(default=None, min_length=1, max_length=200)


class WorkspaceKey(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workspace: str = Field(min_length=1, max_length=200)


class WorkspaceMove(WorkspaceKey):
    anchor: str = Field(min_length=1, max_length=200)
    after: bool = Field(strict=True)


class WorkspaceRename(WorkspaceTitle, WorkspaceKey):
    pass


class Discovery(BaseModel):
    descendants: list[str] = Field(default_factory=list, max_length=1000)
    model_config = ConfigDict(extra="forbid", strict=True)
    workspace: str = Field(min_length=1, max_length=200)
    enabled: bool


def label(value):
    return value.strip().casefold()


def linked(db, source):
    row = db.execute("SELECT workspace FROM galpi_work_files WHERE source=?", (source,)).fetchone()
    # Empty link stored only for an ambiguous legacy edition. Preserve
    # existing explicit branches, never rediscover it as an unscoped file.
    return (row[0] or None) if row else ""


def spaces(db, owner, workspace, history):
    if workspace or not history:
        return (workspace,)
    return ("", *(r[0] for r in db.execute(
        "SELECT workspace FROM galpi_discovery g JOIN users u ON u.id=g.owner "
        "WHERE owner=? AND u.personalize=1 ORDER BY workspace", (owner,))))


def connect(db, sid, workspace):
    if workspace:
        db.execute("INSERT INTO galpi_work_files VALUES (?,?)", (sid, workspace))


def check_file(db, sid, allowed):
    current = linked(db, sid)
    if current is None or (current and current not in allowed):
        raise HTTPException(403, "different_work_scope")


def attachment(db, sid, workspace, allowed, pending):
    check_file(db, sid, allowed)
    if pending and workspace and not linked(db, sid):
        connect(db, sid, workspace)


def save_scope(db, chat, owner, source, new_id):
    row = db.execute("""SELECT t.workspace FROM active_chats c JOIN turns t ON c.head=t.id
        WHERE c.id=? AND t.owner=? AND c.owner=?""", (chat, owner, owner)).fetchone()
    target = row[0] if row else ""
    prior = linked(db, source) if source else ""
    if prior is None or (prior and target and prior != target):
        raise HTTPException(409, "editor_save_conflict")
    connect(db, new_id, prior or target)


def visibility(db, owner, turn, home):
    local = accounts.same(owner, turn["provider"].partition("/history=")[0], home)
    history = local and turn["provider"].endswith("/history=1/web=0")
    return local, history, spaces(db, owner, turn["workspace"], history)


def branch_target(db, row, previous):
    """Return just this request's explicit choice. Citations accumulate over the branch."""
    from galpi.core.context import Exchange, _restore_links
    frame = Exchange(row["id"], row["question"], None)
    _restore_links(db, row, {t["id"] for t in previous}, frame)
    # A subsequent send still validates the active provider and current permissions.
    return frame.selected


def reference(db, store, owner, turn, ref, home):
    """Authorize the exact citation again, including old, copied S numbers."""
    src = ref["source"]
    local, history, allowed = visibility(db, owner, turn, home)
    scope = turn["workspace"]

    def lineage():
        return [r for r in store.history(db, owner, turn["id"])
                if r["epoch"] == turn["epoch"] and r["workspace"] == scope]

    if src.startswith("D"):
        name = linked(db, src)
        if local and name in allowed:
            return True
        return name in (None, "", scope) and any(src in json.loads(t["attachments"]) for t in lineage())
    if src.startswith("T"):
        row = db.execute("SELECT workspace,provider FROM turns WHERE id=? AND owner=? AND status<>'trashed'", (src,owner)).fetchone()
        return bool(row and row[0] in allowed and
                    ((history and (accounts.same(owner, row[1].partition("/history=")[0], home)
                                      if isinstance(owner, accounts.Member) else
                                      row[1].partition("/history=")[0].rsplit("/",1)[0] == home.rsplit("/",1)[0]))
                     or any(t["id"] == src for t in lineage())))
    if src.startswith("M"):
        m = db.execute("""SELECT m.scope,m.source FROM active_memories m JOIN users u ON m.owner=u.id
                         WHERE m.id=? AND m.owner=? AND u.personalize=1""",(src,owner)).fetchone()
        if not local or not m or m[0].casefold() not in ("global", *allowed):
            return False
        decision = db.execute("SELECT reusable,applied,ended FROM galpi_decisions WHERE memory=?", (src,)).fetchone()
        if not decision:
            # Unlabelled writing methods are local to their original branch.
            return bool(m[0]) or any(t["id"] == m[1] for t in lineage())
        if decision["ended"] or m[0] not in allowed:
            return False
        if (not history or (not m[0] and not decision["reusable"])) and not any(
                t["id"] == m[1] for t in lineage()):
            return False
        if decision["applied"] and not db.execute(
                "SELECT 1 FROM sources WHERE owner=? AND id=? AND approved=1",
                (owner,decision["applied"])).fetchone():
            return False
        return not db.execute("SELECT 1 FROM withheld WHERE owner=? AND turn=?", (owner,m[1])).fetchone()
    return local


def _save_order(db, owner, names):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
               ("galpi.workspace-order."+owner, json.dumps(names)))


def _parents(db, owner):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.workspace-parents."+owner,)).fetchone()
    return json.loads(row[0]) if row else {}


def _save_parents(db, owner, parents):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
               ("galpi.workspace-parents."+owner, json.dumps(parents)))


def catalog(db, owner):
    titles = dict(db.execute("SELECT name,title FROM galpi_workspaces WHERE owner=?", (owner,)))
    names = db.execute("""SELECT workspace FROM turns WHERE owner=? AND workspace<>''
              UNION SELECT f.workspace FROM galpi_work_files f JOIN sources s ON f.source=s.id
                    WHERE s.owner=? AND f.workspace<>''
              UNION SELECT workspace FROM galpi_discovery WHERE owner=?
              UNION SELECT name FROM galpi_workspaces WHERE owner=? ORDER BY 1""",
                       (owner, owner, owner, owner))
    shared = {r[0] for r in db.execute("SELECT workspace FROM galpi_discovery WHERE owner=?", (owner,))}
    order = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.workspace-order."+owner,)).fetchone()
    positions = {n:i for i,n in enumerate(json.loads(order[0]))} if order else {}
    # Keep old and newly discovered workspaces in their original order after ranked entries.
    ordered = sorted((row[0] for row in names), key=lambda n: positions.get(n, len(positions)))
    invited={r[0] for r in db.execute("SELECT space FROM galpi_shares WHERE owner=? AND series=''",(owner,))}
    parents = _parents(db, owner)
    known = set(ordered)
    return [dict(name=n, discoverable=n in shared,
                 **({"parent":parents[n]} if parents.get(n) in known else {}), **({"shared":True} if n in invited else {}), **({"title":titles[n]} if n in titles else {})) for n in ordered]


def require_workspace(db, owner, name):
    # Older workspaces may exist only through a conversation or a linked source.
    if name and not db.execute("""SELECT 1 FROM galpi_workspaces WHERE owner=:o AND name=:n
         UNION ALL SELECT 1 FROM galpi_discovery WHERE owner=:o AND workspace=:n
         UNION ALL SELECT 1 FROM turns WHERE owner=:o AND workspace=:n
         UNION ALL SELECT 1 FROM galpi_file_keys WHERE owner=:o AND space=:n LIMIT 1""",
         dict(o=owner,n=name)).fetchone():
        raise HTTPException(404, "work_scope_unavailable")


def workspace_title(db, owner, title, *, existing=None):
    value = title.strip()
    if not value or any(ord(c) < 32 for c in value) or label(value) in {"기본 업무공간", "전체 파일", "모든 파일", "미분류", "global"}:
        raise HTTPException(422, "invalid_workspace_title")
    entries = catalog(db, owner)
    if any(s["name"] != existing and label(s.get("title", s["name"])) == label(value) for s in entries):
        raise HTTPException(409, "workspace_name_exists")
    return value, entries



def bucket(space):
    from .backend.store import digest
    return "W" + digest(space.encode())[:32]


def release_chats(db, owner, space):
    # A deleted or archived folder name can be reused by a different assignment.
    if space and owner.startswith("@account-") and db.execute(
        "SELECT 1 WHERE to_regclass('weekly_plan_schedules') IS NOT NULL"
    ).fetchone():
        db.execute("DELETE FROM weekly_plan_schedules WHERE manager=? AND space=?",
                   (owner.removeprefix("@account-"), space))
    if space and owner.startswith("@account-") and db.execute(
        "SELECT 1 WHERE to_regclass('weekly_routes') IS NOT NULL"
    ).fetchone():
        db.execute("DELETE FROM weekly_routes WHERE sender=? AND space=?",
                   (owner.removeprefix("@account-"), space))
    if db.execute("SELECT 1 WHERE to_regclass('galpi_desk_places') IS NOT NULL").fetchone():
        # A newly created workspace can reuse the old spelling. Never relink its drafts.
        db.execute("""UPDATE galpi_desk_places SET place=nullif(place,?),scope=nullif(scope,?)
                      WHERE owner=? AND (place=? OR scope=?)""",(space,space,owner,space,space))
    db.execute("UPDATE chat_nav SET section='recent',manual=NULL WHERE owner=? AND section=?",
               (owner,bucket(space)))


def create_space(db, o, change):
    from .backend.store import uid
    title, entries = workspace_title(db, o, change.title)
    name = label(title)
    if any(s["name"] == name for s in entries):
        name = uid("w")
    db.execute("INSERT INTO galpi_workspaces VALUES (?,?,?)", (o, name, title))
    result = dict(name=name, title=title, discoverable=False)
    if change.parent:
        if not any(s["name"] == change.parent for s in entries):
            raise HTTPException(404, "work_scope_unavailable")
        # Parentage is navigation only. Pin implicit legacy parents too.
        db.execute("INSERT OR IGNORE INTO galpi_workspaces VALUES (?,?,?)",
                   (o, change.parent, change.parent))
        parents = _parents(db, o)
        parents[name] = change.parent
        _save_parents(db, o, parents)
        result["parent"] = change.parent
    return result


def move_space(db, o, change):
    entries = {s["name"]:s for s in catalog(db, o)}
    name, anchor = change.workspace, change.anchor
    if name not in entries or anchor not in entries:
        raise HTTPException(404, "workspace_unavailable")
    if name == anchor or entries[name].get("parent") != entries[anchor].get("parent"):
        raise HTTPException(422, "invalid_workspace_order")
    names = list(entries)
    names.remove(name)
    names.insert(names.index(anchor) + int(change.after), name)
    _save_order(db, o, names)
    return [entries[n] for n in names]


def rename_space(db, o, change):
    from . import sharing
    name = label(change.workspace)
    require_workspace(db, o, name)
    if not name:
        raise HTTPException(422, "invalid_workspace_title")
    title, _ = workspace_title(db, o, change.title, existing=name)
    db.execute("""INSERT INTO galpi_workspaces VALUES (?,?,?)
               ON CONFLICT(owner,name) DO UPDATE SET title=excluded.title""", (o, name, title))
    link = sharing.lookup(db,o,name)
    if link:
        db.execute("UPDATE teams SET title=? WHERE id=?", (title,link["team"]))
    return next(s for s in catalog(db, o) if s["name"] == name)


def delete_space(db, o, change, store):
    from . import sharing
    name = label(change.workspace)
    require_workspace(db, o, name)
    if not name:
        raise HTTPException(422, "invalid_workspace_title")
    parents = _parents(db, o)
    if name in parents.values():
        raise HTTPException(409, "workspace_has_children")
    if (sharing.lookup(db,o,name) or db.execute("SELECT 1 FROM turns WHERE owner=? AND workspace=? LIMIT 1", (o,name)).fetchone()
        or db.execute("SELECT 1 FROM memories WHERE owner=? AND scope=? LIMIT 1", (o,name)).fetchone()
        or db.execute("""SELECT 1 FROM galpi_work_files f JOIN sources s ON s.id=f.source
                     WHERE s.owner=? AND f.workspace=? LIMIT 1""", (o,name)).fetchone()
        or any(getattr(r,"_scope",())[:2] == (o,name) for r in getattr(store,"live_sources",()))):
        raise HTTPException(409, "workspace_not_empty")
    if parents.pop(name, None):
        _save_parents(db, o, parents)
    _save_order(db, o, [s["name"] for s in catalog(db, o) if s["name"] != name])
    db.execute("DELETE FROM galpi_workspaces WHERE owner=? AND name=?", (o,name))
    db.execute("DELETE FROM galpi_discovery WHERE owner=? AND workspace=?", (o,name))
    from . import work_memo
    db.execute("DELETE FROM settings WHERE name=?", (work_memo.key(o,name),))
    release_chats(db, o, name)
    return {"ok":True}


def _derive_work_files(db):
    # Old installations may have no editor link table. Keep each migration
    # statement fixed and require all participants in a link to agree on owner.
    if db.execute("SELECT 1 WHERE to_regclass('galpi_file_links') IS NOT NULL").fetchone():
        db.execute("""INSERT OR IGNORE INTO galpi_work_files
                   SELECT file,CASE WHEN min(workspace)=max(workspace) THEN max(workspace) ELSE '' END
                   FROM (
                       SELECT a.value AS file,t.workspace FROM turns t CROSS JOIN json_each(t.attachments) a
                       JOIN sources s ON s.id=a.value AND s.owner=t.owner
                       UNION SELECT l.source,t.workspace FROM galpi_file_links l
                       JOIN chats c ON l.chat=c.id JOIN turns t ON t.id=c.head
                       JOIN sources s ON s.id=l.source AND s.owner=t.owner AND s.owner=c.owner
                   ) GROUP BY file HAVING max(workspace)<>''""")
    else:
        db.execute("""INSERT OR IGNORE INTO galpi_work_files
                   SELECT a.value,CASE WHEN min(t.workspace)=max(t.workspace) THEN max(t.workspace) ELSE '' END
                   FROM turns t CROSS JOIN json_each(t.attachments) a
                   JOIN sources s ON s.id=a.value AND s.owner=t.owner
                   GROUP BY a.value HAVING max(t.workspace)<>''""")


def install(app):
    from . import decisions, daily
    store = app.state.store
    with store.db() as db:
        # Derive existing explicit links exactly once. Never infer a task from a
        # title. An edition used in multiple scopes remains branch-only.
        db.executescript(SCHEMA + decisions.SCHEMA + editions.SCHEMA + edition_review.SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM settings WHERE name='galpi.links.v1'").fetchone():
            _derive_work_files(db)
            db.execute("INSERT INTO settings VALUES('galpi.links.v1','1')")
    with store.db() as db:
        edition_review.backfill(db)
    from . import sharing
    def index_file(db,sid,name):
        edition_review.index_file(db,sid,name)
        sharing.published(db,sid,store)
    store.index_file = index_file
    store.next_edition_number = editions.next_number
    authenticated = Depends(app.state.identity)
    routes = APIRouter(prefix="/api", dependency_overrides_provider=app)
    from . import collection, team_access, teams, work_review
    teams.prepare(store)

    def team_account(o: Annotated[str, authenticated]):
        team_access.require(isinstance(o, accounts.Member) and o.startswith("@account-"), 403)
        return o.removeprefix("@account-")

    # Static collection and review paths must precede the dynamic /teams/{team} routes.
    user_auth = Depends(team_account)
    from . import experience
    experience.install(routes, store, user_auth)
    collection.install(app, routes, user_auth)
    work_review.install(routes, store, user_auth)
    teams.install(app, routes, authenticated, team_account)
    from . import work_bin
    work_bin.install(routes,store,authenticated)
    from . import work_hub
    work_hub.install(routes,store,authenticated)
    from . import work_memo
    work_memo.install(routes,store,authenticated)
    from . import card_preview
    card_preview.install(app, routes, authenticated)

    @routes.get("/turns/{tid}/origin")
    def origin(tid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            row = db.execute("""WITH RECURSIVE paths(chat,turn) AS (
                SELECT id,head FROM active_chats c WHERE owner=?
                AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head) UNION
                SELECT p.chat,t.parent FROM paths p JOIN turns t ON t.id=p.turn
                WHERE t.owner=? AND t.parent IS NOT NULL)
                SELECT c.id,c.title FROM paths p JOIN active_chats c ON c.id=p.chat
                JOIN turns t ON t.id=p.turn AND c.owner=t.owner
                WHERE t.id=? AND c.owner=? AND t.status='completed'
                AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||t.id)
                AND NOT EXISTS(SELECT 1 FROM withheld WHERE turn=t.id AND owner=c.owner)
                ORDER BY c.updated DESC,c.rowid DESC LIMIT 1""",(o,o,tid,o)).fetchone()
            if not row:
                raise HTTPException(404, "origin_unavailable")
            return dict(row)

    @routes.post("/account/library")
    def account_library(args: CatalogQuery, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN")
            return accounts.catalog(db, o, args.query)

    @routes.post("/account/library/page")
    def library_page(args: edition_pages.Page, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN")
            return edition_pages.page(db,o,args)

    @routes.post("/account/library/lookup")
    def lookup(args: edition_pages.Selection, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN")
            return edition_pages.documents(db,o,args.ids,heads=args.heads)

    @routes.get("/files/{sid}/versions")
    def file_history(sid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN")
            rows = edition_pages.documents(db,o,[sid],history=True)
            if not rows:
                raise HTTPException(404,"file_unavailable")
            return rows

    @routes.get("/files/{sid}/versions/text")
    def version_text(sid: str, o: Annotated[str, authenticated]):
        return edition_review.version_text(store,o,sid)

    @routes.get("/files/{sid}/versions/latest-text")
    def latest_text(sid: str, o: Annotated[str, authenticated]):
        # The client compares locally. Never accept another account's version id.
        with store.db() as db:
            db.execute("BEGIN")
            rows = edition_pages.documents(db, o, [sid], history=True)
            if not rows:
                raise HTTPException(404, "file_unavailable")
            latest = rows[0]
            lines, cut, _ = edition_review._paragraphs(db, latest["id"])
            return dict(id=latest["id"], name=latest["name"], version=latest["version"],
                        lines=lines, partial=cut or latest["status"]!="extracted")

    @routes.get("/files/{sid}/index")
    def file_index(sid: str, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN")
            rows = accounts.catalog(db,o,"",source=sid)
            if not rows:
                raise HTTPException(404,"file_unavailable")
            from .backend.scan_jobs import info
            return {**rows[0],"scan":info(db,sid)}

    @routes.post("/files/{sid}/ocr")
    def retry_scan(sid: str, o: Annotated[str, authenticated]):
        from .backend.scan_jobs import retry
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not accounts.catalog(db,o,"",source=sid) or not retry(db,o,sid):
                raise HTTPException(409,"ocr_not_retryable")
        return {"queued":True}

    @routes.get("/files/{sid}/ocr")
    def scan_preview(sid: str, location: str, o: Annotated[str, authenticated]):
        from .backend.scan_jobs import preview
        with store.db() as db:
            if not accounts.catalog(db,o,"",source=sid):
                raise HTTPException(404)
        return preview(store,o,sid,location)

    @routes.post("/files/{sid}/versions")
    def versions(sid: str, change: editions.Change, o: Annotated[str, authenticated]):
        result = editions.change(store,o,sid,change)
        if change.action=="restore" and getattr(store,"history_index",None):
            store.history_index.submit_file(o,result["id"])
        return result

    @routes.post("/files/{sid}/versions/compare")
    def compare(sid: str, request: edition_review.Compare, o: Annotated[str, authenticated]):
        return edition_review.compare(store,o,sid,request)

    @routes.post("/account/library/suggestions")
    def suggestions(request: edition_review.Recent, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN")
            return edition_review.suggestions(db,o,request.ids)

    @routes.post("/memories/import")
    def import_memories(batch: memory_import.Import, o: Annotated[str, authenticated]):
        if not isinstance(o, accounts.Member):
            raise HTTPException(404)
        return memory_import.save(store, o, batch)

    @routes.put("/account/auto-memory/reconnect")
    def reconnect_memory(control: MemoryReconnect, o: Annotated[str, authenticated]):
        if not isinstance(o, accounts.Member):
            raise HTTPException(404)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            daily.reconnect(db,o,app.state.turn_models.get(o).key,control.confirmation)
            return accounts.options(db,o)

    @routes.put("/account/auto-memory")
    def automatic(control: Automatic, o: Annotated[str, authenticated]):
        if not isinstance(o, accounts.Member):
            raise HTTPException(404)
        from .personal import changed
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            key = accounts.access.key("auto-off", o)
            if control.enabled:
                db.execute("DELETE FROM settings WHERE name=?", (key,))
                if db.execute("SELECT personalize FROM users WHERE id=?", (o,)).fetchone()[0]:
                    daily.bind(db,o,app.state.turn_models.get(o).key)
            else:
                db.execute("INSERT OR REPLACE INTO settings VALUES(?, '1')", (key,))
                db.execute("DELETE FROM galpi_daily WHERE owner=?", (o,))
            changed(db,o)
            return accounts.options(db, o)

    @routes.post("/account/share-previous")
    def share_previous(o: Annotated[str, authenticated]):
        with store.db() as db:
            return accounts.share_existing(db, o)

    @routes.post("/decisions")
    def decide(d: decisions.Decision, o: Annotated[str, authenticated]):
        with store.db() as db:
            result = decisions.mark(db, store, o, app.state.provider_for_owner(o).key, d)
        if index := getattr(store,"history_index",None):
            index.submit_memories(o)
        return result

    @routes.post("/decisions/{mid}/withdraw")
    def withdraw(mid:str, o: Annotated[str, authenticated]):
        with store.db() as db:
            return decisions.remove(db, store, o, mid, erase=False)

    @routes.put("/decisions/{mid}")
    def revise(mid:str, edit: decisions.Revision, o: Annotated[str, authenticated]):
        if not isinstance(o, accounts.Member):
            raise HTTPException(404)
        with store.db() as db:
            result = decisions.revise(db,o,mid,edit)
        if index := getattr(store,"history_index",None):
            index.submit_memories(o)
        return result

    @routes.delete("/decisions/{mid}")
    def erase(mid:str, o: Annotated[str, authenticated]):
        with store.db() as db:
            return decisions.remove(db, store, o, mid, erase=True)

    @routes.get("/workspaces")
    def list_labels(o: Annotated[str, authenticated]):
        with store.db() as db:
            return catalog(db, o)

    @routes.post("/workspaces")
    def create_workspace(change: WorkspaceCreate, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return create_space(db, o, change)

    @routes.put("/workspaces/order")
    def move_workspace(change: WorkspaceMove, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return move_space(db, o, change)

    @routes.put("/workspaces")
    def rename_workspace(change: WorkspaceRename, o: Annotated[str, authenticated]):
        # Display names can change without relabeling any historical turn or
        # document, invalidating a citation, or changing the search scope.
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return rename_space(db, o, change)

    @routes.delete("/workspaces")
    def delete_workspace(change: WorkspaceKey, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return delete_space(db, o, change, store)

    @routes.put("/chats/{cid}/workspace")
    def move_chat(cid: str, change: ChatLink, o: Annotated[str, authenticated]):
        from galpi.backend.store import dump
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT head FROM active_chats c WHERE id=? AND owner=?
                                AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)""", (cid,o)).fetchone()
            if not row:
                raise HTTPException(404, "chat_unavailable")
            if not row[0] or change.head != row[0] or change.previous is None:
                raise HTTPException(409, "work_link_changed")
            turns = store.history(db,o,row[0])
            if not turns or any(t["status"]=="running" or t["workspace"]!=label(change.previous) for t in turns):
                raise HTTPException(409, "work_link_changed")
            target = label(change.workspace)
            ids = dump([t["id"] for t in turns])
            # No implicit move of another branch, a memory, or an attachment.
            if (db.execute("""SELECT 1 FROM chats WHERE owner=? AND id<>? AND
                               head IN (SELECT value FROM json_each(?))""",(o,cid,ids)).fetchone()
                or db.execute("""SELECT 1 FROM turns WHERE owner=? AND parent IN (SELECT value FROM json_each(?))
                                  AND id NOT IN (SELECT value FROM json_each(?))""",(o,ids,ids)).fetchone()
                or db.execute("""SELECT 1 FROM memories WHERE owner=? AND source IN (SELECT value FROM json_each(?))""",
                              (o,ids)).fetchone()
                or db.execute("""SELECT 1 FROM galpi_decisions WHERE proposal IN (SELECT value FROM json_each(?))""",
                              (ids,)).fetchone()):
                raise HTTPException(409, "linked_chat_requires_new_branch")
            # A user can move a chat after explicitly moving its linked editions.
            # The chat operation must never grant access or relabel a file itself.
            files = {sid for t in turns for sid in json.loads(t["attachments"])}
            if hasattr(store, "editor_links"):
                files.update(r[0] for r in db.execute(
                    "SELECT source FROM galpi_file_links WHERE chat=?", (cid,)))
            for sid in files:
                if (not db.execute("SELECT 1 FROM sources WHERE id=? AND owner=?",
                                   (sid, o)).fetchone() or linked(db, sid) != target):
                    raise HTTPException(409, "work_files_need_same_scope")
            if target != turns[-1]["workspace"]:
                db.execute("UPDATE turns SET workspace=? WHERE owner=? AND id IN (SELECT value FROM json_each(?))",
                           (target,o,ids))
                store.invalidate(db,o)
            return {"workspace":target}

    @routes.put("/files/{sid}/workspace")
    def move(sid:str, change: FileLink, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT approved FROM sources WHERE owner=? AND id=?", (o, sid)).fetchone()
            if not row:
                raise HTTPException(404, "file_unavailable")
            target = label(change.workspace)
            old = linked(db, sid)
            if (label(change.previous) if change.previous is not None else None) != old:
                raise HTTPException(409, "work_link_changed")
            if old != target:
                ids = [sid]
                if change.historyToken is not None:
                    require_workspace(db,o,target)
                    ids = [r["id"] for r in editions.checked(db,o,sid,change.historyToken)]
                if isinstance(o, accounts.Member):
                    # Moving a single version must not later join a second family
                    # (or carry two final markers) when a file moves back.
                    rows = editions.family(db,o,sid)
                    sharing.guard(db,[r["id"] for r in rows])
                    editions.reassign(db,[r for r in rows if r["id"] in ids],editions.uid("G"))
                for source in ids:
                    db.execute("DELETE FROM galpi_work_files WHERE source=?", (source,))
                    connect(db, source, target)
                if sharing.lookup(db,o,target):
                    sharing.attach(db,o,editions.family(db,o,sid)[0],sharing.lookup(db,o,target)["team"])
                # Revoke even a pending edition if already visible in a visiting
                # model's branch. The owner's originals are not modified.
                if len(ids)>1 or row[0] or db.execute("""SELECT 1 FROM turns t,json_each(t.attachments) a
                        WHERE t.owner=? AND a.value=? LIMIT 1""", (o,sid)).fetchone():
                    store.invalidate(db, o)
            return {"id":sid, "workspace":target}

    @routes.put("/workspaces/discovery")
    def discover(change: Discovery, o: Annotated[str, authenticated]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            name = label(change.workspace)
            parents = {s["name"]: s.get("parent") for s in catalog(db, o)}
            if not name or name not in parents:
                raise HTTPException(404, "work_scope_unavailable")
            # Only update explicitly selected descendants still in this user's tree.
            targets = {name, *change.descendants}
            for target in targets:
                cursor, seen = target, set()
                while cursor and cursor != name and cursor not in seen:
                    seen.add(cursor)
                    cursor = parents.get(cursor)
                if cursor != name:
                    raise HTTPException(404, "work_scope_unavailable")
            revoked = False
            for target in sorted(targets):
                if change.enabled:
                    db.execute("INSERT OR IGNORE INTO galpi_discovery VALUES(?,?)", (o, target))
                elif db.execute("DELETE FROM galpi_discovery WHERE owner=? AND workspace=?", (o, target)).rowcount:
                    revoked = True
            if revoked:
                store.invalidate(db, o)
            return catalog(db, o)

    # As with the editor, use the same authentication dependency before the SPA mount.
    from starlette.routing import Mount
    idx = next((i for i,r in enumerate(app.router.routes) if isinstance(r,Mount)),len(app.router.routes))
    app.router.routes[idx:idx] = routes.routes


def view(store, db, owner, params, epoch, key, workspace):
    from .web_access import ThreadView
    return ThreadView(store, db, owner, params, epoch, key, workspace, (), False)
