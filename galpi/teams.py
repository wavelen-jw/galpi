"""Account teams. Only explicitly published, immutable sources belong to a team."""

import asyncio
import json
import secrets
import unicodedata
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote, unquote

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.datastructures import UploadFile

from .web_access import identify
from . import work_review
from . import document_memos, edition_review, shared, sharing
from .backend.extraction import MAX_UPLOAD, hwpx_edge_spaces
from .backend.materials import ingest
from .backend.store import digest, now, uid
from .storage import checksum

TEAM_SCHEMA = """
CREATE TABLE IF NOT EXISTS weekly_manager_schedules(
 series TEXT PRIMARY KEY, manager TEXT NOT NULL, level TEXT NOT NULL, version TEXT NOT NULL, config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS weekly_manager_runs(
 job TEXT PRIMARY KEY, series TEXT NOT NULL REFERENCES weekly_manager_schedules(series) ON DELETE CASCADE,
 level TEXT NOT NULL, version TEXT NOT NULL, token TEXT NOT NULL, kind TEXT NOT NULL, state TEXT NOT NULL,
 fingerprint TEXT NOT NULL, started INTEGER NOT NULL, source TEXT NOT NULL DEFAULT '',
 problem TEXT NOT NULL DEFAULT '', questions TEXT NOT NULL DEFAULT '[]');
CREATE INDEX IF NOT EXISTS weekly_manager_series ON weekly_manager_runs(series);
CREATE TABLE IF NOT EXISTS weekly_plan_schedules(
 manager TEXT NOT NULL, space TEXT NOT NULL, version TEXT NOT NULL,
 weekday INTEGER NOT NULL, clock TEXT NOT NULL, next_due TEXT NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
 config TEXT NOT NULL, PRIMARY KEY(manager,space));
CREATE INDEX IF NOT EXISTS weekly_plan_due ON weekly_plan_schedules(paused,next_due);
CREATE TABLE IF NOT EXISTS weekly_plan_runs(
 manager TEXT NOT NULL, space TEXT NOT NULL, week TEXT NOT NULL, state TEXT NOT NULL,
 token TEXT NOT NULL, started INTEGER NOT NULL, source TEXT NOT NULL DEFAULT '', problem TEXT NOT NULL DEFAULT '',
 PRIMARY KEY(manager,space,week),
 FOREIGN KEY(manager,space) REFERENCES weekly_plan_schedules(manager,space) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS weekly_plan_claims ON weekly_plan_runs(state,started);
CREATE TABLE IF NOT EXISTS weekly_routes(
 id TEXT PRIMARY KEY, sender TEXT NOT NULL, series TEXT NOT NULL, origin TEXT NOT NULL,
 level TEXT NOT NULL, input_series TEXT NOT NULL, space TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 0,
 receipt TEXT NOT NULL, submitted_source TEXT NOT NULL, input_level TEXT NOT NULL DEFAULT '',
 UNIQUE(series,origin,sender));
CREATE INDEX IF NOT EXISTS weekly_routes_sender ON weekly_routes(sender);
CREATE TABLE IF NOT EXISTS weekly_deliveries(
 receipt TEXT PRIMARY KEY REFERENCES hwpx_submissions(id) ON DELETE CASCADE,
 sender TEXT NOT NULL, source TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
 input_job TEXT NOT NULL DEFAULT '', inputs TEXT NOT NULL DEFAULT '[]');
CREATE INDEX IF NOT EXISTS weekly_deliveries_sender ON weekly_deliveries(sender,source);
CREATE TABLE IF NOT EXISTS weekly_department_plans(
 source TEXT PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
 job TEXT NOT NULL, space TEXT NOT NULL, week TEXT NOT NULL, request TEXT NOT NULL UNIQUE, plan TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS weekly_department_history ON weekly_department_plans(job,space);
CREATE TABLE IF NOT EXISTS weekly_plans(
 source TEXT PRIMARY KEY REFERENCES sources(id) ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED,
 space TEXT NOT NULL, week TEXT NOT NULL, request TEXT NOT NULL UNIQUE, plan TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS weekly_departments(
 target TEXT PRIMARY KEY, origin TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS weekly_comparisons(
 job TEXT PRIMARY KEY, baseline TEXT, links TEXT NOT NULL DEFAULT '{}',
 revision INTEGER NOT NULL DEFAULT 1, destination TEXT NOT NULL DEFAULT '',
 generation INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'off',
 lease TEXT, expires INTEGER, signature TEXT, result TEXT, problem TEXT);
CREATE INDEX IF NOT EXISTS weekly_checks ON weekly_comparisons(state,expires);
CREATE TABLE IF NOT EXISTS weekly_series(
 id TEXT PRIMARY KEY, manager TEXT NOT NULL, base_job TEXT NOT NULL, title TEXT NOT NULL,
 weekday INTEGER NOT NULL, clock TEXT NOT NULL, next_week TEXT NOT NULL, once_due TEXT, once_clock TEXT,
 paused INTEGER NOT NULL DEFAULT 0, version INTEGER NOT NULL DEFAULT 1, problem TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS weekly_due ON weekly_series(paused,next_week);
CREATE INDEX IF NOT EXISTS weekly_owner ON weekly_series(manager);
CREATE TABLE IF NOT EXISTS weekly_rounds(
 series TEXT NOT NULL, week TEXT NOT NULL, job TEXT UNIQUE, state TEXT NOT NULL,
 deadline TEXT NOT NULL, clock TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(series,week));
CREATE TABLE IF NOT EXISTS collection_closures(job TEXT PRIMARY KEY, closed INTEGER NOT NULL, receipt TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collection_dispatch(
 job TEXT NOT NULL, destination TEXT NOT NULL, kind TEXT NOT NULL, attempt TEXT UNIQUE NOT NULL,
 state TEXT NOT NULL, stamp INTEGER NOT NULL,
 PRIMARY KEY(destination,kind));
CREATE TABLE IF NOT EXISTS collection_contacts(job TEXT PRIMARY KEY, contacts TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS collection_mail(
 job TEXT PRIMARY KEY, spec TEXT NOT NULL, validity TEXT NOT NULL DEFAULT '', cursor_uid INTEGER NOT NULL DEFAULT 0,
 started INTEGER, success INTEGER, checked INTEGER, ignored INTEGER NOT NULL DEFAULT 0,
 lease TEXT, expires INTEGER, error TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS collection_mail_queue(
 job TEXT NOT NULL, validity TEXT NOT NULL, message_uid INTEGER NOT NULL, subject TEXT,
 PRIMARY KEY(job,validity,message_uid));
CREATE TABLE IF NOT EXISTS collection_mail_items(
 id TEXT PRIMARY KEY, job TEXT NOT NULL, origin TEXT NOT NULL, target TEXT, source TEXT NOT NULL,
 submission TEXT, sender TEXT NOT NULL, subject TEXT NOT NULL, stamp INTEGER NOT NULL,
 state TEXT NOT NULL, reason TEXT NOT NULL, filename TEXT NOT NULL, UNIQUE(job,origin));
CREATE TABLE IF NOT EXISTS collection_points(
 submission TEXT NOT NULL, target TEXT NOT NULL, request_id TEXT NOT NULL,
 room TEXT NOT NULL, point INTEGER NOT NULL, revision INTEGER NOT NULL,
 source TEXT NOT NULL, number INTEGER NOT NULL, submitted INTEGER NOT NULL,
 UNIQUE(target,request_id), UNIQUE(target,room,point));
CREATE TABLE IF NOT EXISTS collection_reviews(
 source TEXT PRIMARY KEY, issues TEXT NOT NULL, state TEXT NOT NULL, resolved INTEGER);
CREATE TABLE IF NOT EXISTS collection_runs(
 job TEXT PRIMARY KEY, generation INTEGER NOT NULL, requested INTEGER NOT NULL,
 state TEXT NOT NULL, lease TEXT, expires INTEGER, failed TEXT, problem TEXT);
CREATE TABLE IF NOT EXISTS collection_report_runs(
 job TEXT PRIMARY KEY, version INTEGER NOT NULL, generation INTEGER NOT NULL, requested INTEGER NOT NULL,
 state TEXT NOT NULL, lease TEXT, expires INTEGER, problem TEXT, instruction TEXT NOT NULL DEFAULT '',
 edits TEXT NOT NULL DEFAULT '{}', destination TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS collection_reports(
 source TEXT PRIMARY KEY, job TEXT NOT NULL, version INTEGER NOT NULL, generation INTEGER NOT NULL,
 manifest TEXT NOT NULL, requested INTEGER NOT NULL, created INTEGER NOT NULL, pages INTEGER NOT NULL,
 confirmed INTEGER, lines TEXT NOT NULL, ai_used INTEGER NOT NULL, UNIQUE(job,version));
CREATE TABLE IF NOT EXISTS collection_report_facts(
 job TEXT NOT NULL, target TEXT NOT NULL, applied TEXT NOT NULL, hash TEXT NOT NULL, facts TEXT NOT NULL,
 PRIMARY KEY(job,target,applied));
CREATE TABLE IF NOT EXISTS collection_results(
 source TEXT PRIMARY KEY, job TEXT NOT NULL, generation INTEGER NOT NULL, manifest TEXT NOT NULL,
 requested INTEGER NOT NULL, created INTEGER NOT NULL, pages INTEGER NOT NULL, UNIQUE(job,generation));
CREATE TABLE IF NOT EXISTS collection_works_state(
 ticket TEXT PRIMARY KEY, workspace TEXT NOT NULL, environment TEXT NOT NULL, login TEXT NOT NULL,
 expires INTEGER NOT NULL, pending TEXT, UNIQUE(workspace,environment));
CREATE TABLE IF NOT EXISTS collection_works_grants(
 workspace TEXT NOT NULL, environment TEXT NOT NULL, generation TEXT NOT NULL, sealed TEXT,
 retry_at INTEGER NOT NULL DEFAULT 0, renewal TEXT, renew_by INTEGER,
 PRIMARY KEY(workspace,environment));
CREATE TABLE IF NOT EXISTS collection_works_queue(
 job TEXT NOT NULL, mail_id TEXT NOT NULL, subject TEXT NOT NULL, stamp INTEGER NOT NULL,
 threaded INTEGER NOT NULL, done INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(job,mail_id));
CREATE TABLE IF NOT EXISTS hwpx_collections(
 id TEXT PRIMARY KEY, manager TEXT NOT NULL, title TEXT NOT NULL, deadline TEXT NOT NULL,
 template TEXT NOT NULL UNIQUE, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
 UNIQUE(manager,request_id));
CREATE TABLE IF NOT EXISTS hwpx_targets(
 id TEXT PRIMARY KEY, collection TEXT NOT NULL, ordinal INTEGER NOT NULL, name TEXT NOT NULL,
 team TEXT UNIQUE, doc TEXT UNIQUE, link_seed TEXT, applied TEXT, dirty INTEGER NOT NULL DEFAULT 0,
 UNIQUE(collection,ordinal));
CREATE TABLE IF NOT EXISTS hwpx_submissions(
 id TEXT PRIMARY KEY, target TEXT NOT NULL, channel TEXT NOT NULL, request_id TEXT NOT NULL,
 source TEXT NOT NULL, number INTEGER NOT NULL, submitted INTEGER NOT NULL, previous TEXT,
 room TEXT, point INTEGER, revision INTEGER,
 UNIQUE(target,channel,request_id), UNIQUE(target,source));
CREATE TABLE IF NOT EXISTS teams(id TEXT PRIMARY KEY,title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS team_members(
 team TEXT, account TEXT, role TEXT NOT NULL, joined INTEGER NOT NULL, grant_id TEXT UNIQUE,
 PRIMARY KEY(team,account));
CREATE INDEX IF NOT EXISTS team_access ON team_members(account,team);
CREATE TABLE IF NOT EXISTS team_docs(
 id TEXT PRIMARY KEY, team TEXT NOT NULL, name TEXT NOT NULL, head TEXT NOT NULL, final TEXT);
CREATE INDEX IF NOT EXISTS team_space ON team_docs(team);
CREATE TABLE IF NOT EXISTS team_versions(
 source TEXT PRIMARY KEY, doc TEXT NOT NULL, number INTEGER, author TEXT, restored TEXT,
 room TEXT, point INTEGER, UNIQUE(doc,number), UNIQUE(room,point));
CREATE TABLE IF NOT EXISTS team_notes(
 id TEXT PRIMARY KEY, doc TEXT, source TEXT, author TEXT, body TEXT, created INTEGER, done INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS team_thread ON team_notes(doc);
CREATE TABLE IF NOT EXISTS team_memo_events(
 id TEXT PRIMARY KEY, doc TEXT NOT NULL, source TEXT NOT NULL, memo TEXT NOT NULL,
 author TEXT NOT NULL, action TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS team_memo_thread ON team_memo_events(doc,source,memo);
CREATE TABLE IF NOT EXISTS team_rooms(
 doc TEXT PRIMARY KEY, base TEXT NOT NULL, room TEXT UNIQUE, owner_key TEXT, invite TEXT, opened INTEGER,
 reservation TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS team_seats(
 id TEXT PRIMARY KEY, room TEXT, grant_id TEXT, identity TEXT, UNIQUE(room,grant_id));
CREATE TABLE IF NOT EXISTS team_room_access(
 room TEXT NOT NULL, account TEXT NOT NULL, grant_id TEXT NOT NULL, kind TEXT NOT NULL,
 PRIMARY KEY(room,account), UNIQUE(room,grant_id));
CREATE INDEX IF NOT EXISTS team_room_account ON team_room_access(account,kind);
CREATE TRIGGER IF NOT EXISTS team_room_remove AFTER DELETE ON team_members WHEN old.joined=1 BEGIN
 UPDATE team_room_access SET kind='removed' WHERE account=old.account AND room IN
   (SELECT r.room FROM team_rooms r JOIN team_docs d ON d.id=r.doc WHERE d.team=old.team);
 INSERT OR IGNORE INTO team_room_access(room,account,grant_id,kind)
   SELECT r.room,old.account,old.grant_id,'removed' FROM team_rooms r
   JOIN team_docs d ON d.id=r.doc WHERE d.team=old.team AND r.room IS NOT NULL;
 END;
CREATE TRIGGER IF NOT EXISTS team_room_end AFTER DELETE ON team_rooms WHEN old.room IS NOT NULL BEGIN
 DELETE FROM settings WHERE name=('galpi.guest.' || old.doc);
 DELETE FROM settings WHERE name IN
   (SELECT 'galpi.edit.' || grant_id || '.' || old.doc FROM team_room_access WHERE room=old.room AND kind<>'starter');
 DELETE FROM team_room_access WHERE room=old.room; END;
CREATE TRIGGER IF NOT EXISTS team_seat_revoke AFTER DELETE ON team_members BEGIN
 DELETE FROM team_seats WHERE grant_id=old.grant_id; END;
CREATE TRIGGER IF NOT EXISTS team_seat_end AFTER DELETE ON team_rooms BEGIN
 DELETE FROM team_seats WHERE room=old.room; END;
"""

SCHEMA = sharing.SCHEMA + TEAM_SCHEMA


class Title(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)


class MemberSearch(BaseModel):
    query: str = Field(max_length=80)


def matching_people(db, user, query):
    term = unicodedata.normalize("NFC", query.strip())
    if not term:
        return
    rows = db.execute("""SELECT a.workspace,a.display_name,a.email FROM galpi_accounts a
        WHERE a.workspace<>? AND a.first_login IS NOT NULL AND instr(lower(a.display_name),lower(?))>0
        AND NOT EXISTS (SELECT 1 FROM settings s WHERE s.name=('work.suspended.' || a.workspace) AND s.value='1')
        ORDER BY CASE WHEN lower(a.display_name)=lower(?) THEN 0
                      WHEN instr(lower(a.display_name),lower(?))=1 THEN 1 ELSE 2 END,
                 a.display_name,a.workspace LIMIT 10""",(user,term,term,term))
    for workspace,name,email in rows:
        local,_,domain=email.partition("@")
        hint=local[:min(2,max(1,len(local)-2))]+"***@"+domain
        # Avoid returning account IDs and complete addresses in the directory.
        key=digest(json.dumps([user,workspace,"invite"]).encode())
        yield workspace,dict(name=name,hint=hint,key=key)


class Invitation(BaseModel):
    email: str = Field(default="",max_length=254)
    person: str = Field(default="",max_length=64)
    query: str = Field(default="",max_length=80)
    role: Literal["edit", "view"] = "edit"


class LinkStatus(BaseModel):
    token: str = Field(default="", max_length=64)


class GuestLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: str | None = Field(default=None, min_length=6, max_length=64)


class QuickDocument(Title):
    invitation: Invitation | None = None
    guest: GuestLink | None = None


class ShareRequest(sharing.Bind):
    invitation: Invitation | None = None
    linkRole: Literal["edit", "view"] | None = None


class InviteRole(BaseModel):
    role: Literal["edit", "view"] = "edit"


class Redeem(BaseModel):
    team: str = Field(pattern=r"^W[a-f0-9]{16}$")
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    accept: bool = Field(strict=True)


class Change(BaseModel):
    action: Literal["accept", "remove", "edit", "view", "transfer"]


class Publish(BaseModel):
    source: str
    doc: str = ""
    base: str = ""


class Version(BaseModel):
    action: Literal["confirm", "restore"]
    source: str
    base: str
    final: str | None


class Note(BaseModel):
    mention: str = ""
    source: str
    body: str = Field(min_length=1, max_length=4000)


class MemoAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["reply", "resolve", "reopen"]
    body: str = Field(default="", max_length=4000)


def require(ok, status=404):
    if not ok:
        raise HTTPException(
            status, "team_changed" if status == 409 else "team_unavailable"
        )


def member(db, team, account, roles=("owner", "edit", "read", "view")):
    row = db.execute(
        "SELECT * FROM team_members WHERE team=? AND account=? AND joined=1",
        (team, account),
    ).fetchone()
    require(row)
    require(row["role"] in roles, 403)
    return row


def panel_member(db, team, doc, account, roles=("owner", "edit", "read", "view")):
    """A link participant may only act inside the room they joined."""
    explicit = db.execute(
        "SELECT * FROM team_members WHERE team=? AND account=? AND joined=1",
        (team, account),
    ).fetchone()
    if explicit:
        require(explicit["role"] in roles, 403)
        return explicit
    row = db.execute(
        """SELECT a.grant_id,a.account,d.team,'edit' AS role,0 AS joined FROM team_room_access a
           JOIN team_rooms r ON r.room=a.room JOIN team_docs d ON d.id=r.doc
           WHERE d.team=? AND d.id=? AND a.account=? AND a.kind='participant'""",
        (team, doc, account),
    ).fetchone()
    require(row)
    require("edit" in roles, 403)
    return row


def panel_hint(db, panel, team, doc, account, *, creating_status=None):
    """Metadata for opening one just-created or accepted document.

    Do not return a roster, a room credential or a source body. The regular
    panel join still verifies the current login, grant and exact document head.
    """
    if not isinstance(panel, dict) or not panel.get("origin"):
        return {}
    grant = panel_member(db, team, doc, account)
    # For a new document the reservation runs immediately before the sources
    # insert, in the same transaction. No hint leaves the server until commit.
    row = db.execute(
        """SELECT d.id,d.name,d.head,d.final,v.number,coalesce(s.status,?) AS status,r.opened,
                  r.reservation AS generation,
                  (SELECT count(*) FROM team_notes n WHERE n.doc=d.id AND NOT n.done) AS notes,
                  EXISTS(SELECT 1 FROM team_room_access a WHERE a.room=r.room
                         AND a.kind='starter' AND a.account=? AND a.grant_id=?) AS starter
           FROM team_docs d JOIN team_versions v ON v.doc=d.id AND v.source=d.head
           LEFT JOIN sources s ON s.id=d.head LEFT JOIN team_rooms r ON r.doc=d.id
           WHERE d.team=? AND d.id=?""", (creating_status, account, grant["grant_id"], team, doc)
    ).fetchone()
    if not row or row["status"] is None:
        return {}
    owner = grant["role"] == "owner"
    item = dict(row)
    item["canEnd"] = bool(item.pop("starter") or owner)
    return {"panelTarget": dict(panel, team=team, doc=item, owner=owner, allowPrint=True)}


def end_authority(db, team, doc, user):
    grant = member(db, team, user, ("owner", "edit"))
    if grant["role"] != "owner":
        require(db.execute(
            """SELECT 1 FROM team_room_access a JOIN team_rooms r ON r.room=a.room
               WHERE r.doc=? AND a.kind='starter' AND a.account=? AND a.grant_id=?""",
            (doc, user, grant["grant_id"]),
        ).fetchone(), 403)
    return grant


def document(db, team, doc):
    row = db.execute(
        "SELECT * FROM team_docs WHERE team=? AND id=?", (team, doc)
    ).fetchone()
    require(row)
    return row


def source_row(db, doc, source):
    row = db.execute(
        """SELECT v.number,s.* FROM team_versions v JOIN sources s ON v.source=s.id
                         WHERE v.doc=? AND v.source=?""",
        (doc, source),
    ).fetchone()
    require(row)
    return row


def _original_path(store, row):
    path = store.file_dir / row["hash"]
    require(path.is_file(), 409)
    return path


def verify_original(store, row):
    """Check a saved version without retaining its full contents."""
    require(checksum(_original_path(store, row)) == row["hash"], 409)


def original(store, row):
    data = _original_path(store, row).read_bytes()
    require(digest(data) == row["hash"], 409)
    return data


def compare_spaces(before, after):
    if before is None or after is None or len(before) != len(after):
        return None
    counts = dict(lines=0, before=0, after=0)
    for (text, left, right), (other, start, end) in zip(before, after, strict=True):
        if text != other:
            return None
        if left != start or right != end:
            counts["lines"] += 1
            counts["before"] += len(left) + len(right)
            counts["after"] += len(start) + len(end)
    return counts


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
    with store.db() as db:
        link = sharing.binding(db, team)
        if link:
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
    return {"doc": key, "source": sid}


def install(app, routes):
    store = app.state.store
    with store.db() as db:
        db.executescript(SCHEMA)
        # Merge legacy reviewers, including pending invitations and direct grants
        # temporarily shadowed by a workspace membership.
        db.execute("UPDATE team_members SET role='edit' WHERE role='read'")
        db.execute("UPDATE galpi_inherited SET direct='edit' WHERE direct='read'")
    auth = Depends(app.state.identity)

    def account(o: Annotated[str, auth]):
        require(isinstance(o, shared.Member) and o.startswith("@account-"), 403)
        return o.removeprefix("@account-")

    user_auth = Depends(account)
    from . import collection
    collection.install(app, routes, user_auth)
    work_review.install(routes,store,user_auth)

    @routes.post("/teams/member-search")
    def member_search(search:MemberSearch,user:Annotated[str,user_auth]):
        with store.db() as db:
            return [person for _,person in matching_people(db,user,search.query)]

    def issue(db, team, user, role):
        owner = member(db, team, user, ("owner",))
        token = secrets.token_hex(32)
        record = dict(hash=digest(token.encode()), role=role, expires=now()+86400,
                      grant=owner["grant_id"])
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                   ("galpi.invite."+team, json.dumps(record)))
        return dict(team=team, token=token)

    def link_state(db, team, user, key, change):
        owner = member(db, team, user, ("owner",))
        row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
        item = json.loads(row[0]) if row else {}
        expiry = item.get("expires", 0)
        active = item.get("grant") == owner["grant_id"] and (
            expiry is None if key.startswith("galpi.guest.") else type(expiry) is int and expiry > now()
        )
        return dict(active=active, matches=active and item.get("hash") == digest(change.token.encode()))

    @routes.post("/teams/{team}/invite-status")
    def invite_status(team: str, user: Annotated[str, user_auth], change: LinkStatus):
        with store.db() as db:
            return link_state(db, team, user, "galpi.invite."+team, change)

    @routes.post("/teams/{team}/docs/{doc}/guest-status")
    def guest_status(team: str, doc: str, user: Annotated[str, user_auth], change: LinkStatus):
        with store.db() as db:
            member(db, team, user, ("owner",))
            document(db, team, doc)
            from .guest_edit import participants
            return dict(link_state(db, team, user, "galpi.guest."+doc, change),
                        participants=participants(db, doc))

    @routes.delete("/teams/{team}/docs/{doc}/participants/{grant}")
    async def exclude(team: str, doc: str, grant: str, user: Annotated[str, user_auth]):
        from .guest_edit import exclude_participant
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner",))
            document(db, team, doc)
            revoked = exclude_participant(db, doc, grant)
        link = getattr(app.state, "team_link", None)
        if revoked and link:
            await link.revoke(revoked)
        return {}

    @routes.get("/teams/link-documents")
    def link_documents(user: Annotated[str, user_auth]):
        from .guest_edit import targets
        panel = getattr(getattr(app.state, "team_link", None), "panel", None)
        with store.db() as db:
            return dict(items=targets(db, panel, user) if panel else [])

    @routes.post("/teams/{team}/invite-link")
    def issue_link(team: str, user: Annotated[str, user_auth], change: InviteRole):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return issue(db, team, user, change.role)

    @routes.delete("/teams/{team}/invite-link")
    def revoke_link(team: str, user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner",))
            db.execute("DELETE FROM settings WHERE name=?", ("galpi.invite."+team,))
        return {}

    @routes.post("/teams/redeem-link")
    def redeem(user: Annotated[str, user_auth], change: Redeem):
        team = change.team
        key = "galpi.invite."+team
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
            require(row, 410)
            record = json.loads(row[0])
            require(record["expires"] > now() and secrets.compare_digest(
                record["hash"], digest(change.token.encode())), 410)
            target = db.execute("""SELECT t.title, m.account, b.doc FROM teams t
                JOIN team_members m ON m.team=t.id AND m.role='owner' AND m.joined=1
                LEFT JOIN galpi_shares b ON b.team=t.id
                WHERE t.id=? AND m.grant_id=?""", (team, record["grant"])).fetchone()
            require(target, 410)
            require(not db.execute("SELECT 1 FROM team_members WHERE team=? AND account=?",
                                   (team, user)).fetchone(), 409)
            if change.accept:
                require(db.execute("DELETE FROM settings WHERE name=? AND value=?",
                                   (key, row[0])).rowcount == 1, 410)
                db.execute("INSERT INTO team_members VALUES(?,?,?,1,?)",
                           (team, user, record["role"], uid()))
                if not target["doc"]:
                    sharing.propagate(db, team, user)
            return dict(title=target["title"], role=record["role"], file=bool(target["doc"]))

    @routes.post("/teams/bind")
    def bind(user: Annotated[str, user_auth], change: ShareRequest):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            team = sharing.bind(db, "@account-" + user, change)
            if change.linkRole:
                require(not change.invitation, 422)
                return issue(db, team, user, change.linkRole)
            if change.invitation:
                add_member(db, team, user, change.invitation)
            return {"team": team}

    @routes.delete("/teams/{team}/binding")
    def end_share(team: str,user: Annotated[str,user_auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db,team,user,("owner",))
            link=sharing.binding(db,team)
            require(link)
            db.execute("DELETE FROM settings WHERE name=?", ("galpi.invite."+team,))
            sharing.end(db,store,link)
        return {}

    @routes.put("/teams/{team}/ai")
    def share_ai(team: str, change: sharing.Use, o: Annotated[str, auth]):
        user=account(o)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            m=member(db,team,user)
            link=sharing.binding(db,team)
            require(link and link["doc"] and document(db,team,link["doc"])["head"]==change.source,409)
            if change.enabled:
                require(source_row(db,link["doc"],change.source)["approved"],409)
                require(not db.execute("""SELECT 1 FROM galpi_originals WHERE record=?
                    UNION ALL SELECT 1 FROM galpi_live_use WHERE record=?""",(change.source,change.source)).fetchone(),403)
                db.execute("INSERT OR IGNORE INTO galpi_share_ai VALUES(?,?,?,?)",
                           (m["grant_id"],change.source,sharing.destination(o),uid()))
            else:
                sharing.clear_ai(db,store,change.source,None if m["role"]=="owner" else m["grant_id"])
        return {}

    @routes.get("/teams")
    def teams(user: Annotated[str, user_auth], invitation_count: bool = False):
        with store.db() as db:
            if invitation_count:
                # Use the same membership and creator visibility as the directory.
                count = db.execute("""SELECT count(*) FROM team_members m
                    JOIN teams t ON t.id=m.team
                    JOIN team_members creator ON creator.team=t.id AND creator.role='owner'
                    JOIN galpi_accounts a ON a.workspace=creator.account
                    WHERE m.account=? AND m.joined=0""", (user,)).fetchone()[0]
                return {"count": count}
            return [
                dict(r)
                for r in db.execute(
                    """SELECT t.id,t.title,m.role,m.joined,m.grant_id AS grantId,
                 CASE WHEN b.doc IS NOT NULL THEN 'file' WHEN b.team IS NOT NULL THEN 'workspace' END AS kind,
                 pm.team AS parent, b.doc,
                 CASE WHEN m.role='owner' AND b.doc IS NOT NULL
                      THEN coalesce(w.title,nullif(b.space,''),'미분류') END AS location,
                 coalesce(nullif(a.display_name,''),a.email) AS creator FROM teams t
                 JOIN team_members m ON m.team=t.id JOIN team_members creator ON creator.team=t.id
                 JOIN galpi_accounts a ON creator.account=a.workspace
                 LEFT JOIN galpi_shares b ON b.team=t.id
                 LEFT JOIN galpi_workspaces w ON w.owner=b.owner AND w.name=b.space
                 LEFT JOIN team_members pm ON pm.team=b.parent AND pm.account=m.account AND pm.joined=1
                 WHERE m.account=? AND creator.role='owner' ORDER BY t.rowid DESC""",
                    (user,),
                )
            ]

    @routes.get("/teams/recent-documents")
    def recent_documents(user: Annotated[str, user_auth], focus: str = "", before: int | None = None, key: str = ""):
        from .recent_documents import history_page, rows
        with store.db() as db:
            items = rows(db, user)
            if before is not None:
                return history_page(items, (before, key))
            return [dict(d, recent=i < 50, more=i == 49 and len(items) > 50) for i,d in enumerate(items)
                    if i < 50 or d["pinned"] or d["bucket"] not in (None,"recent") or focus in d["chats"]]

    @routes.put("/teams/recent-documents/{key}")
    def pin_document(key: str, user: Annotated[str, user_auth], pinned: bool):
        from .recent_documents import rows
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            items = rows(db,user)
            require(any(d["key"]==key for d in items),404)
            pins = [d["key"] for d in items if (pinned if d["key"]==key else d["pinned"])]
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                       ("galpi.docpins."+user,json.dumps(pins)))
        return {}

    @routes.get("/teams/shortcuts")
    def shortcuts(user: Annotated[str, user_auth]):
        with store.db() as db:
            return [dict(r) for r in db.execute(
                """SELECT t.id,t.title FROM teams t JOIN team_members m ON m.team=t.id
                   JOIN settings s ON s.name=('galpi.shortcut.' || m.grant_id)
                   WHERE m.account=? AND m.joined=1 AND m.role!='owner'
                   ORDER BY t.title,t.id""", (user,))]

    @routes.put("/teams/{team}/shortcut")
    @routes.delete("/teams/{team}/shortcut")
    def shortcut(team: str, request: Request, user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            grant = member(db, team, user, ("edit", "view", "read"))
            key = "galpi.shortcut." + grant["grant_id"]
            if request.method == "PUT":
                require(not db.execute("SELECT 1 FROM galpi_shares WHERE team=? AND doc IS NOT NULL", (team,)).fetchone(), 422)
                db.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key, "1"))
            else:
                db.execute("DELETE FROM settings WHERE name=?", (key,))
        return {}

    @routes.post("/teams")
    def create(user: Annotated[str, user_auth], change: Title):
        key = uid("W")
        with store.db() as db:
            db.execute("INSERT INTO teams VALUES(?,?)", (key, change.title))
            db.execute(
                "INSERT INTO team_members VALUES(?,?,'owner',1,?)", (key, user, uid())
            )
        return {"id": key}

    @routes.put("/teams/{team}")
    def rename(team: str, user: Annotated[str, user_auth], change: Title):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner",))
            require(not sharing.binding(db,team),409)
            db.execute("UPDATE teams SET title=? WHERE id=?", (change.title, team))
        return {}

    def add_member(db, team, user, change):
        member(db, team, user, ("owner",))
        if change.person:
            require(not change.email,422)
            dest=next((account for account,person in matching_people(db,user,change.query)
                       if person["key"]==change.person),None)
        else:
            row=db.execute("SELECT workspace FROM galpi_accounts WHERE email=?",
                           (change.email.strip().lower(),)).fetchone()
            dest=row[0] if row else None
        require(dest)
        require(
            db.execute(
                "INSERT OR IGNORE INTO team_members VALUES(?,?,?,0,?)",
                (team, dest, change.role, uid()),
            ).rowcount,
            409,
        )

    @routes.post("/teams/{team}/members")
    def invite(team: str, user: Annotated[str, user_auth], change: Invitation):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            add_member(db, team, user, change)
        return {}

    @routes.put("/teams/{team}/members/{grant}")
    async def update(
        team: str, grant: str, user: Annotated[str, user_auth], change: Change
    ):
        link = getattr(app.state, "team_link", None)
        revoked = []
        viewer_grant = None
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            target = db.execute(
                "SELECT * FROM team_members WHERE team=? AND grant_id=?", (team, grant)
            ).fetchone()
            require(target and target["role"] != "owner")
            binding = sharing.binding(db,team)
            require(not binding or change.action != "transfer",409)
            require(not db.execute("SELECT 1 FROM galpi_inherited WHERE team=? AND account=?",
                                   (team,target["account"])).fetchone(),409)
            if change.action == "accept":
                require(target["account"] == user and not target["joined"], 403)
                db.execute(
                    "UPDATE team_members SET joined=1 WHERE grant_id=?", (grant,)
                )
            else:
                if target["account"] != user or change.action != "remove":
                    member(db, team, user, ("owner",))
                if getattr(link, "panel", False) and change.action != "transfer":
                    revoked = db.execute(
                        """SELECT r.room,r.owner_key,s.identity FROM team_seats s
                           JOIN team_rooms r ON r.room=s.room WHERE s.grant_id=?""",
                        (grant,),
                    ).fetchall()
                if binding and change.action in ("remove", "read", "view"):
                    from . import weekly_routes
                    weekly_routes.revoke(db, binding["doc"], target["account"])
                if change.action == "remove":
                    db.execute("DELETE FROM team_members WHERE grant_id=?", (grant,))
                elif change.action == "transfer":
                    db.execute("DELETE FROM settings WHERE name=?", ("galpi.invite."+team,))
                    require(target["joined"] and target["role"] == "edit", 409)
                    db.execute(
                        "UPDATE team_members SET role='edit' WHERE team=? AND account=?",
                        (team, user),
                    )
                    db.execute(
                        "UPDATE team_members SET role='owner' WHERE grant_id=?",
                        (grant,),
                    )
                else:
                    db.execute("DELETE FROM team_seats WHERE grant_id=?", (grant,))
                    replacement = uid()
                    if (target["role"] == "edit" and change.action in ("read", "view")
                            and revoked and getattr(link, "panel", {}).get("liveSync")):
                        viewer_grant = replacement
                    db.execute(
                        "UPDATE team_members SET role=?,grant_id=? WHERE grant_id=?",
                        (change.action, replacement, grant),
                    )
            if binding and not binding["doc"]:
                revoked.extend(sharing.propagate(db,team,target["account"]))
            if binding and target["joined"]:
                db.execute("DELETE FROM galpi_share_ai WHERE grant_id=?",(grant,))
                if db.execute("SELECT 1 FROM galpi_live_use WHERE owner=? AND connection LIKE 'share:%' LIMIT 1",
                              ("@account-"+target["account"],)).fetchone():
                    store.invalidate(db,"@account-"+target["account"])
        # The local grant and all transport tickets are gone before any network I/O.
        if revoked and link is not None:
            results = await asyncio.gather(*(link.revoke(row) for row in revoked))
            # Preserve only the room-local display identity, never a seat, proof or
            # session. A concurrent rejoin or another role change wins.
            if viewer_grant:
                with store.db() as db:
                    db.execute("BEGIN IMMEDIATE")
                    for row, ok in zip(revoked, results, strict=True):
                        if ok:
                            db.execute(
                                """INSERT OR IGNORE INTO team_seats(id,room,grant_id,identity)
                                SELECT ?,r.room,m.grant_id,? FROM team_rooms r
                                JOIN team_docs d ON d.id=r.doc JOIN team_members m ON m.team=d.team
                                WHERE r.room=? AND d.team=? AND m.account=? AND m.grant_id=?
                                  AND m.joined=1 AND m.role IN ('read','view')""",
                                (secrets.token_hex(18), row["identity"], row["room"], team,
                                 target["account"], viewer_grant),
                            )
        return {}

    @routes.get("/teams/search")
    def search(user: Annotated[str, user_auth], q: str, latest: bool = False, offset: int = 0):
        """Discovery in the library only. Never copy shared bodies into personal recall."""
        require(len(q) <= 256 and offset >= 0, 422)
        matches = []
        with store.db() as db:
            db.execute("BEGIN")
            if q.strip():
                for owner, in db.execute(
                    """SELECT DISTINCT coalesce(b.owner,'@team-' || m.team) FROM team_members m
                    LEFT JOIN galpi_shares b ON b.team=m.team WHERE m.account=? AND m.joined=1""", (user,)
                ).fetchall():
                    matches.extend(shared._matching_files(db, owner, q) or ())
            if not matches:
                return dict(items=[], more=False)
            rows = db.execute(
                """SELECT d.team,t.title AS space,d.id AS doc,d.name,d.head,d.final,v.source,v.number,m.role
                   FROM team_members m JOIN teams t ON t.id=m.team JOIN team_docs d ON d.team=t.id
                   JOIN team_versions v ON v.doc=d.id JOIN sources s ON s.id=v.source
                   WHERE m.account=? AND m.joined=1 AND v.source IN (SELECT value FROM json_each(?))
                   AND (v.source=d.head OR (?=0 AND v.source=d.final))
                   ORDER BY s.created DESC,d.id,v.number DESC LIMIT 13 OFFSET ?""",
                (user, json.dumps(matches), int(latest), offset),
            ).fetchall()
            panel = getattr(getattr(app.state, "team_link", None), "panel", None)
            items = []
            for row in rows[:12]:
                item = dict(row)
                editable = item.pop("role") in ("owner", "edit")
                item["selection"] = bool(
                    panel and panel.get("phase", 0) >= 2 and editable and item["source"] == item["head"]
                    and item["name"].lower().endswith(".hwpx")
                )
                items.append(item)
            return dict(items=items, more=len(rows)>12)

    def document_name(change):
        stem = change.title
        if stem.lower().endswith(".hwpx"):
            stem = stem[:-5].strip()
        require(
            stem.strip(". ")
            and not any(ord(ch) < 32 or ch in '<>:"/\\|?*' for ch in stem),
            422,
        )
        return stem + ".hwpx"

    def blank_file(change):
        # Exact empty useBlank() export from 1.8.0 and 2.0.0. Do not copy a
        # user's open frame, drafts, or other versions into the shared space.
        data = (Path(__file__).parent / "onedit" / "blank-1.8.0.hwpx").read_bytes()
        require(
            digest(data)
            == "2ef577f1c10c0148af1cc9517d0aa72edfcdfe52011b7e499d086782a7ed5027",
            503,
        )
        return document_name(change), data

    @routes.get("/teams/coauthor")
    def recent(user: Annotated[str, user_auth]):
        with store.db() as db:
            return [dict(r) for r in db.execute(
                """SELECT d.team,d.id AS doc,d.name,v.number,t.title AS space
                   FROM team_members m JOIN teams t ON t.id=m.team
                   JOIN team_docs d ON d.team=t.id JOIN sources s ON s.id=d.head
                   JOIN team_versions v ON v.source=d.head
                   WHERE m.account=? AND m.joined=1 AND m.role IN ('owner','edit')
                   AND lower(d.name) LIKE '%.hwpx'
                   ORDER BY s.created DESC,d.rowid DESC LIMIT 5""", (user,))]

    @routes.post("/teams/coauthor")
    def quick(user: Annotated[str, user_auth], change: QuickDocument):
        return make_document(user, change, *blank_file(change))

    @routes.post("/teams/coauthor/upload")
    async def quick_upload(user: Annotated[str, user_auth], request: Request):
        length = request.headers.get("content-length", "")
        require(length.isdecimal() and len(length) < 12 and int(length) <= MAX_UPLOAD + 16384, 413)
        async with request.form(max_files=1, max_fields=2, max_part_size=2048) as form:
            file = form.get("file")
            if not isinstance(file, UploadFile) or not (file.filename or "").lower().endswith(".hwpx"):
                raise HTTPException(422)
            try:
                change = QuickDocument.model_validate({
                    "title": form.get("title"), "guest": {"password": form.get("password")}
                })
            except ValidationError:
                raise HTTPException(422) from None
            data = await file.read(MAX_UPLOAD + 1)
            require(len(data) <= MAX_UPLOAD, 413)
        from .backend.extraction import valid_empty_hwpx
        require(data and await asyncio.to_thread(valid_empty_hwpx, data), 422)
        return await asyncio.to_thread(make_document, user, change, document_name(change), data)

    def make_document(user, change, name, data):
        require(getattr(getattr(app.state, "team_link", None), "panel", None), 503)
        from . import guest_edit
        verifier = guest_edit.password_hash(change.guest.password) if change.guest else None
        owner = "@account-" + user
        result = {}

        def reserve(db, sid, status):
            # A new personal series with file-only sharing, never an existing namesake.
            if db.execute("SELECT 1 FROM sources WHERE owner=? AND name=? LIMIT 1", (owner,name)).fetchone():
                raise HTTPException(409, "filename_taken")
            db.execute("INSERT INTO galpi_editions VALUES(?,?,?)", (sid,sid,""))
            team = sharing.attach(db, owner, dict(workspace="",series=sid,id=sid,name=name,version=1))
            if change.invitation:
                add_member(db, team, user, change.invitation)
            result.update(team=team,doc=sharing.binding(db,team)["doc"])
            if change.guest:
                result.update(guest_edit.issue(db, team, result["doc"], user, verifier))
                result.update(panel_hint(db, app.state.team_link.panel, team, result["doc"], user,
                                         creating_status=status))

        try:
            ingest(store, owner, name, data, reserve_version=reserve, upload_limit=MAX_UPLOAD, defer_vectors=True, allow_empty_hwpx=True)
        except ValueError as exc:
            raise HTTPException(422, "team_file") from exc
        return result

    @routes.post("/teams/{team}/docs/{doc}/guest-link")
    def guest_link(team: str, doc: str, user: Annotated[str, user_auth], change: GuestLink):
        from . import guest_edit
        require(getattr(getattr(app.state, "team_link", None), "panel", None), 503)
        with store.db() as db:
            member(db, team, user, ("owner",))
        verifier = guest_edit.password_hash(change.password)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return guest_edit.issue(db, team, doc, user, verifier)

    @routes.delete("/teams/{team}/docs/{doc}/guest-link")
    def revoke_guest(team: str, doc: str, user: Annotated[str, user_auth]):
        from . import guest_edit
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner",))
            document(db, team, doc)
            guest_edit.revoke(db, doc)
        return {}

    @routes.get("/teams/{team}")
    def library(
        team: str,
        o: Annotated[str, auth],
        q: str = "",
        offset: int = 0,
        focus: str = "",
        roster: bool = False,
    ):
        user=account(o)
        with store.db() as db:
            db.execute("BEGIN")
            if focus and not db.execute(
                "SELECT 1 FROM team_members WHERE team=? AND account=? AND joined=1", (team,user)
            ).fetchone():
                from .guest_edit import targets
                panel = getattr(getattr(app.state, "team_link", None), "panel", None)
                require(panel and not roster and not q and not offset)
                matches = targets(db, panel, user, focus)
                require(matches and matches[0]["team"] == team)
                return dict(members=[], aiEnabled=False, docs=[matches[0]["doc"]],
                            more=False, role="edit", live=True, panel=panel)
            current = member(db, team, user)
            if focus:
                document(db, team, focus)
            members = [
                dict(r)
                for r in db.execute(
                    """SELECT m.grant_id AS grantId,m.role,m.joined,
                       (SELECT count(*) FROM galpi_inherited i WHERE i.team=m.team AND i.account=m.account) AS inherited,
                       (SELECT i.direct FROM galpi_inherited i WHERE i.team=m.team AND i.account=m.account) AS direct,
                       coalesce(nullif(a.display_name,''),a.email) AS name,
                       CASE WHEN ?='owner' THEN a.email END AS email
                       FROM team_members m JOIN galpi_accounts a ON a.workspace=m.account
                       WHERE team=? AND (joined OR ?='owner') ORDER BY m.rowid""",
                    (current["role"], team, current["role"]),
                )
            ]
            if roster:
                return dict(members=members, role=current["role"])
            link = sharing.binding(db,team)
            matches = (
                shared._matching_files(db, link["owner"] if link else "@team-" + team, q) if q.strip() else None
            )
            docs = [
                dict(r)
                for r in db.execute(
                    """SELECT d.id,d.name,d.head,d.final,v.number,s.approved,
                f.number AS confirmed,s.created,s.status,r.opened,r.reservation AS generation,
                EXISTS(SELECT 1 FROM team_room_access a WHERE a.room=r.room AND a.kind='starter'
                       AND a.grant_id=:grant AND a.account=:account) AS starter,
                EXISTS(SELECT 1 FROM settings w WHERE w.name=('galpi.review.' || d.id) AND w.value=d.head) AS reviewing,
                (SELECT count(*) FROM team_notes n WHERE n.doc=d.id AND NOT n.done) AS notes
                FROM team_docs d JOIN sources s ON s.id=d.head JOIN team_versions v ON v.source=d.head
                LEFT JOIN team_versions f ON f.source=d.final LEFT JOIN team_rooms r ON r.doc=d.id
                WHERE team=:team AND (:focus='' OR d.id=:focus)
                AND (:hits IS NULL OR d.head IN (SELECT value FROM json_each(:hits)))
                ORDER BY s.created DESC,d.rowid DESC LIMIT 51 OFFSET :offset""",
                    dict(
                        team=team,
                        grant=current["grant_id"],
                        account=user,
                        focus=focus,
                        hits=None if matches is None else json.dumps(list(matches)),
                        offset=max(offset, 0),
                    ),
                )
            ]
            for item in docs:
                item["canEnd"] = bool(item.pop("starter") or current["role"] == "owner")
            target = link and db.execute(
                """SELECT t.id,t.name,c.id AS job,c.title,c.manager FROM hwpx_targets t
                JOIN hwpx_collections c ON c.id=t.collection WHERE t.team=? AND t.doc=?""",
                (team,link["doc"]),
            ).fetchone()
            info = {}
            if target and target["manager"] == user and docs:
                from . import collection_close, collection_submit
                state = collection_submit.status(db, target["id"])
                def edition(record):
                    return {key:record[key] for key in ("number","time")} if record else None
                info["collectionInfo"] = dict(title=target["title"], agency=target["name"],
                    closed=bool(collection_close.receipt(db,target["job"])),
                    applied=edition(state["current"]), review=edition(state.get("review")))
            return dict(
                members=members,
                collection=bool(target),
                **info,
                aiEnabled=bool(link and docs and sharing.permission(db,team,docs[0]["head"],o)),
                docs=docs[:50],
                more=len(docs) > 50,
                role=current["role"],
                live=bool(getattr(app.state, "team_link", None)),
                panel=getattr(getattr(app.state, "team_link", None), "panel", None),
            )

    @routes.post("/teams/{team}/publish")
    def publish(team: str, user: Annotated[str, user_auth], change: Publish):
        with store.db() as db:
            db.execute("BEGIN")
            member(db, team, user, ("owner", "edit"))
            row = db.execute(
                "SELECT * FROM sources WHERE owner=? AND id=?",
                ("@account-" + user, change.source),
            ).fetchone()
            require(row)
            check_base(db, team, change.doc, change.base, row["name"])
            data = original(store, row)
        return save(
            store,
            user,
            team,
            row["name"],
            data,
            change.doc,
            change.base,
            personal=change.source,
        )

    @routes.post("/teams/{team}/blank")
    def blank(team: str, user: Annotated[str, user_auth], change: Title):
        with store.db() as db:
            member(db, team, user, ("owner", "edit"))
        name, data = blank_file(change)
        return save(store, user, team, name, data)


    @routes.post("/teams/{team}/upload")
    async def upload(
        team: str,
        user: Annotated[str, user_auth],
        request: Request,
        doc: str = "",
        base: str = "",
    ):
        name = unquote(request.headers.get("x-filename", ""))
        with store.db() as db:
            member(db, team, user, ("owner", "edit"))
            check_base(db, team, doc, base, name)
        buf = bytearray()
        async for chunk in request.stream():
            require(len(buf) + len(chunk) <= MAX_UPLOAD, 413)
            buf.extend(chunk)
        require(buf, 422)
        return await asyncio.to_thread(
            save, store, user, team, name, bytes(buf), doc, base
        )

    @routes.get("/teams/{team}/docs/{doc}")
    def detail(team: str, doc: str, user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN")
            member(db, team, user)
            d = document(db, team, doc)
            versions = [
                dict(r)
                for r in db.execute(
                    """SELECT v.source,v.number,v.restored,v.point,s.created,
                   EXISTS(SELECT 1 FROM settings WHERE name=('galpi.recovered.'||v.source)) AS recovered,
                   EXISTS(SELECT 1 FROM galpi_file_links l WHERE l.source=v.source) AS saved,
                   (SELECT value FROM settings WHERE name=('galpi.review.finished.'||v.source)) AS reviewed,
                   coalesce(nullif(a.display_name,''),a.email,'게스트') AS author FROM team_versions v
                   JOIN sources s ON s.id=v.source LEFT JOIN galpi_accounts a ON a.workspace=v.author
                   WHERE v.doc=? ORDER BY v.number DESC""",
                    (doc,),
                )
            ]
            notes = [
                dict(r)
                for r in db.execute(
                    """SELECT n.id,n.body,n.created,n.done,v.number,
                   coalesce(nullif(a.display_name,''),a.email) AS author FROM team_notes n
                   JOIN galpi_accounts a ON a.workspace=n.author JOIN team_versions v ON n.source=v.source
                   WHERE n.doc=? ORDER BY n.rowid""",
                    (doc,),
                )
            ]
            return dict(
                head=d["head"], final=d["final"], versions=versions, notes=notes
            )

    @routes.get("/teams/{team}/docs/{doc}/{source}/compare")
    def compare(team: str, doc: str, source: str, base: str, user: Annotated[str, user_auth]):
        def checked_grant(db):
            grant = member(db, team, user)["grant_id"]
            require(document(db, team, doc)["head"] == base and base != source, 409)
            return grant

        with store.db() as db:
            db.execute("BEGIN")
            grant = checked_grant(db)
            hwpx = document(db, team, doc)["name"].lower().endswith(".hwpx")
            rows = {key: source_row(db, doc, key) for key in (source, base)}
            pair = edition_review.read_pair(db, rows, source, base)
        result = edition_review.difference(pair)
        if (hwpx and result.get("diff") == [] and not result.get("partial")
                and rows[source]["hash"] != rows[base]["hash"]):
            spacing = compare_spaces(*(hwpx_edge_spaces(original(store, rows[k])) for k in (source, base)))
            if spacing is None or spacing["lines"]:
                result = {**result, "spacing": spacing}
        with store.db() as db:
            db.execute("BEGIN")
            require(checked_grant(db) == grant)
        return result

    @routes.get("/teams/{team}/docs/{doc}/{source}/memos")
    def memos(team: str, doc: str, source: str, user: Annotated[str, user_auth]):
        with store.db() as db:
            db.execute("BEGIN")
            grant = member(db, team, user)["grant_id"]
            document(db, team, doc)
            version = source_row(db, doc, source)
            require(version["name"].lower().endswith(".hwpx"), 422)
        page = document_memos.project(doc, version, original(store, version))
        with store.db() as db:
            db.execute("BEGIN")
            require(member(db, team, user)["grant_id"] == grant, 409)
            document(db, team, doc)
            require(source_row(db, doc, source)["number"] == page["number"], 409)
            return document_memos.with_events(db, doc, source, page)

    @routes.post("/teams/{team}/docs/{doc}/{source}/memos/{key}")
    def memo_event(team: str, doc: str, source: str, key: str, user: Annotated[str, user_auth], change: MemoAction):
        reply = change.action == "reply"
        require(reply == bool(change.body), 422)
        roles = ("owner", "edit", "read") if reply else ("owner", "edit")
        with store.db() as db:
            db.execute("BEGIN")
            grant = member(db, team, user, roles)["grant_id"]
            document(db, team, doc)
            version = source_row(db, doc, source)
            require(version["name"].lower().endswith(".hwpx"), 422)
        page = document_memos.project(doc, version, original(store, version))
        require(any(m["key"] == key for m in page["items"]), 409)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(member(db, team, user, roles)["grant_id"] == grant, 409)
            document(db, team, doc)
            require(source_row(db, doc, source)["number"] == page["number"], 409)
            last = db.execute("""SELECT action FROM team_memo_events
                WHERE doc=? AND source=? AND memo=? ORDER BY rowid DESC LIMIT 1""",
                (doc, source, key)).fetchone()
            require(bool(last and last[0] == "resolve") == (change.action == "reopen"), 409)
            db.execute("INSERT INTO team_memo_events VALUES(?,?,?,?,?,?,?,?)",
                       (uid(), doc, source, key, user, change.action, change.body, now()))
            if change.action=="reply":
                for row in db.execute("SELECT DISTINCT author FROM team_memo_events WHERE doc=? AND source=? AND memo=?",(doc,source,key)).fetchall():
                    work_review.notify(db,team,doc,source,user,"메모 답글",recipient=row[0])
        return {}

    @routes.get("/teams/{team}/docs/{doc}/{source}/text")
    def text(
        team: str,
        doc: str,
        source: str,
        user: Annotated[str, user_auth],
        after: int = -1,
    ):
        with store.db() as db:
            db.execute("BEGIN")
            member(db, team, user)
            document(db, team, doc)
            version = source_row(db, doc, source)
            blocks = [
                dict(row)
                for row in db.execute(
                    "SELECT n,loc,body,structure FROM blocks WHERE source=? AND n>? ORDER BY n LIMIT 25",
                    (source, after),
                )
            ]
            for block in blocks:
                document_memos.separate(block)
            return dict(
                number=version["number"], blocks=blocks[:24], more=len(blocks) > 24
            )

    @routes.get("/teams/{team}/docs/{doc}/{source}/download")
    def download(team: str, doc: str, source: str, user: Annotated[str, user_auth]):
        with store.file_db() as db:
            db.execute("BEGIN")
            member(db, team, user)
            d = document(db, team, doc)
            version = source_row(db, doc, source)
        data = original(store, version)
        return Response(
            data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(d["name"], safe="")
            },
        )

    @routes.post("/teams/{team}/docs/{doc}/versions")
    def version(team: str, doc: str, user: Annotated[str, user_auth], change: Version):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner",))
            d = document(db, team, doc)
            require(d["head"] == change.base and d["final"] == change.final, 409)
            row = source_row(db, doc, change.source)
            if change.action == "confirm":
                link = sharing.binding(db,team)
                if link:
                    from . import editions
                    for item in editions.family(db,link["owner"],change.source):
                        if item["is_final"]:
                            db.execute("UPDATE galpi_edition_marks SET is_final=0 WHERE source=?",(item["id"],))
                    if change.source != change.final:
                        db.execute("""INSERT INTO galpi_edition_marks(source,is_final) VALUES(?,1)
                            ON CONFLICT(source) DO UPDATE SET is_final=1""",(change.source,))
                db.execute(
                    "UPDATE team_docs SET final=? WHERE id=?",
                    (change.source if change.source != change.final else None, doc),
                )
                if change.source!=change.final:
                    db.execute("DELETE FROM settings WHERE name=? AND value=?",("galpi.review."+doc,change.source))
                    work_review.notify(db,team,doc,change.source,user,"문서 확정")
                return {}
            check_base(db, team, doc, change.base, d["name"])
            data = original(store, row)
        return save(
            store, user, team, d["name"], data, doc, change.base, restored=change.source
        )

    @routes.post("/teams/{team}/docs/{doc}/notes")
    def note(team: str, doc: str, user: Annotated[str, user_auth], change: Note):
        require(change.body.strip(), 422)
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner", "edit", "read"))
            document(db, team, doc)
            source_row(db, doc, change.source)
            db.execute(
                "INSERT INTO team_notes VALUES(?,?,?,?,?,?,0)",
                (uid(), doc, change.source, user, change.body.strip(), now()),
            )
            if change.mention:
                require(db.execute("SELECT 1 FROM team_members WHERE team=? AND joined=1 AND grant_id=?",(team,change.mention)).fetchone(),409)
                work_review.notify(db,team,doc,change.source,user,"의견에서 지정",grant=change.mention)
        return {}

    @routes.put("/teams/{team}/docs/{doc}/notes/{note_id}")
    def resolve(
        team: str, doc: str, note_id: str, user: Annotated[str, user_auth], done: bool
    ):
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            member(db, team, user, ("owner", "edit"))
            document(db, team, doc)
            require(
                db.execute(
                    "UPDATE team_notes SET done=? WHERE id=? AND doc=?",
                    (done, note_id, doc),
                ).rowcount
            )
        return {}

    @routes.post("/teams/{team}/docs/{doc}/live")
    async def live(
        team: str,
        doc: str,
        base: str,
        user: Annotated[str, user_auth],
        request: Request,
        action: Literal["save", "end"],
        generation: str = "",
    ):
        link = getattr(app.state, "team_link", None)
        if link is None:
            raise HTTPException(503, "link_unavailable")
        return await link.operation(
            team, doc, user, base, action, request.scope["galpi.session"], generation
        )

    @routes.post("/teams/{team}/docs/{doc}/panel/{action}")
    async def panel(
        team: str,
        doc: str,
        action: Literal[
            "join", "leave", "memo-pin", "review", "approve", "lookup", "reconcile", "finalize", "checkpoint"
        ],
        data: dict,
        user: Annotated[str, user_auth],
        request: Request,
    ):
        link = getattr(app.state, "team_link", None)
        if link is None or not getattr(link, "panel", False):
            raise HTTPException(404)
        return await link.command(
            team, doc, user, request.scope["galpi.session"], action, data
        )
