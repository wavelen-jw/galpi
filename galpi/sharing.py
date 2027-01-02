"""Personal series stay canonical. Teams provide grants and live rooms, never a copy."""

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import editions
from .backend.store import uid

SCHEMA = """
CREATE TABLE IF NOT EXISTS galpi_closed_versions(
 source TEXT, doc TEXT, number INTEGER, author TEXT, restored TEXT, room TEXT, point INTEGER,
 PRIMARY KEY(doc,source));
CREATE TABLE IF NOT EXISTS galpi_shares(
 team TEXT PRIMARY KEY, owner TEXT NOT NULL, space TEXT NOT NULL,
 series TEXT NOT NULL, doc TEXT UNIQUE, parent TEXT,
 UNIQUE(owner,space,series));
CREATE INDEX IF NOT EXISTS share_children ON galpi_shares(parent);
CREATE TABLE IF NOT EXISTS galpi_share_ai(
 grant_id TEXT, source TEXT, destination TEXT, token TEXT UNIQUE, PRIMARY KEY(grant_id,source,destination));
CREATE INDEX IF NOT EXISTS share_ai_source ON galpi_share_ai(source);
CREATE TABLE IF NOT EXISTS galpi_inherited(
 team TEXT, account TEXT, direct TEXT, accepted INTEGER, PRIMARY KEY(team,account));
"""


class Bind(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(default="", max_length=128)
    workspace: str | None = None


class SpacePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    contribute: bool
    chat: bool
    revision: str = Field(max_length=80)


def space_policy(db, team):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.space.policy." + team,)).fetchone()
    return SpacePolicy.model_validate_json(row[0]) if row else SpacePolicy(contribute=False, chat=False, revision="")


def binding(db, team):
    return db.execute("SELECT * FROM galpi_shares WHERE team=?", (team,)).fetchone()


def lookup(db, owner, space, series=""):
    return db.execute(
        "SELECT * FROM galpi_shares WHERE owner=? AND space=? AND series=?",
        (owner, space, series),
    ).fetchone()


def check(test):
    if not test:
        raise HTTPException(409, "shared_history")


def create(db, owner, title, space, series="", doc=None, parent=None):
    team = uid("W")
    db.execute("INSERT INTO teams VALUES(?,?)", (team, title))
    db.execute(
        "INSERT INTO team_members VALUES(?,?,'owner',1,?)",
        (team, owner.removeprefix("@account-"), uid()),
    )
    db.execute(
        "INSERT INTO galpi_shares(team,owner,space,series,doc,parent) VALUES(?,?,?,?,?,?)",
        (team, owner, space, series, doc, parent),
    )
    return team


def inherit(db, team, account, role):
    """Materialize effective access so every existing ticket/room check stays authoritative."""
    old = db.execute(
        "SELECT * FROM team_members WHERE team=? AND account=?", (team, account)
    ).fetchone()
    shadow = db.execute(
        "SELECT * FROM galpi_inherited WHERE team=? AND account=?", (team, account)
    ).fetchone()
    if not shadow and not role:
        return []
    if not shadow:
        db.execute(
            "INSERT INTO galpi_inherited VALUES(?,?,?,?)",
            (team, account, old and old["role"], old and old["joined"]),
        )
    direct = shadow["direct"] if shadow else old and old["role"]
    joined = shadow["accepted"] if shadow else old and old["joined"]
    if not role:
        db.execute(
            "DELETE FROM galpi_inherited WHERE team=? AND account=?", (team, account)
        )
        effective = direct
    else:
        effective = max(
            (role, direct if joined else role), key=["view", "read", "edit"].index
        )
        joined = 1
    revoked = []
    if old:
        if effective == old["role"] and joined == old["joined"]:
            return []
        revoked = db.execute(
            """SELECT r.room,r.owner_key,s.identity FROM team_seats s
            JOIN team_rooms r ON r.room=s.room WHERE s.grant_id=?""",
            (old["grant_id"],),
        ).fetchall()
        db.execute("DELETE FROM galpi_share_ai WHERE grant_id=?", (old["grant_id"],))
        db.execute("DELETE FROM team_members WHERE grant_id=?", (old["grant_id"],))
    if effective:
        db.execute(
            "INSERT INTO team_members VALUES(?,?,?,?,?)",
            (team, account, effective, joined, uid()),
        )
    return revoked


def propagate(db, parent, account):
    m = db.execute(
        "SELECT role FROM team_members WHERE team=? AND account=? AND joined=1",
        (parent, account),
    ).fetchone()
    revoked = []
    for (child,) in db.execute(
        "SELECT team FROM galpi_shares WHERE parent=?", (parent,)
    ).fetchall():
        revoked.extend(inherit(db, child, account, m and m[0]))
    return revoked


def editor_id(db, series):
    # This identity conveys no access. Admission still requires a fresh seat.
    key = "galpi.editor.id." + series
    row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    return row[0] if row else "T" + series[1:]


def attach(db, owner, row, parent=None):
    space, series = row["workspace"], row["series"] or row["id"]
    check(space is not None)
    existing = lookup(db, owner, space, series)
    if existing:
        team = existing["team"]
        if not parent or existing["parent"] == parent:
            return team
        db.execute("UPDATE galpi_shares SET parent=? WHERE team=?", (parent, team))
    else:
        doc = editor_id(db, series)
        if db.execute("SELECT 1 FROM team_docs WHERE id=?", (doc,)).fetchone():
            doc = uid("T")
            db.execute("""INSERT INTO settings(name,value) VALUES(?,?)
                       ON CONFLICT(name) DO UPDATE SET value=excluded.value""",
                       ("galpi.editor.id." + series, doc))
        team = create(db, owner, row["name"], space, series, doc, parent)
        db.execute(
            "INSERT INTO team_docs VALUES(?,?,?,?,NULL)",
            (doc, team, row["name"], row["id"]),
        )
        db.execute(
            "INSERT INTO team_versions VALUES(?,?,?,?,NULL,NULL,NULL)",
            (row["id"], doc, row["version"], owner.removeprefix("@account-")),
        )
    if parent:
        for account, role in db.execute(
            """SELECT account,role FROM team_members
                WHERE team=? AND joined=1 AND role<>'owner'""",
            (parent,),
        ).fetchall():
            inherit(db, team, account, role)
    return team


def bind(db, owner, request):
    from .workspace import catalog, require_workspace

    if request.source and request.workspace is None:
        head = editions.family(db, owner, request.source)[0]
        check(head["id"] == request.source)
        editions.guard_drafts(db, owner, [request.source])
        return attach(db, owner, head)
    space = request.workspace
    # The default inbox also receives incidental chat attachments. Never share it wholesale.
    if not space or request.source:
        raise HTTPException(422, "named_workspace_required")
    require_workspace(db, owner, space)
    existing = lookup(db, owner, space)
    if existing:
        return existing["team"]
    title = next(
        s.get("title", space) for s in catalog(db, owner) if s["name"] == space
    )
    parent = create(db, owner, title, space)
    ids = [
        r[0]
        for r in db.execute(
            """SELECT f.source FROM galpi_work_files f JOIN sources s
        ON s.id=f.source WHERE s.owner=? AND f.workspace=?""",
            (owner, space),
        )
    ]
    if ids:
        for group in editions.families(db, owner, anchors=ids):
            if group[0]["workspace"] == space:
                attach(db, owner, group[0], parent)
    return parent


def published(db, sid, store):
    """Runs under the same write lock as personal upload, restore or editor save."""
    if not db.execute(
        "SELECT 1 FROM galpi_file_keys WHERE source=? AND owner LIKE '@account-%'",
        (sid,),
    ).fetchone():
        return
    row = db.execute(
        """SELECT s.id,s.owner,s.name,s.version,e.series,
        CASE WHEN f.source IS NULL THEN '' ELSE nullif(f.workspace,'') END workspace
        FROM sources s LEFT JOIN galpi_editions e ON e.source=s.id
        LEFT JOIN galpi_work_files f ON f.source=s.id WHERE s.id=?""",
        (sid,),
    ).fetchone()
    if not row or not row["owner"].startswith("@account-") or row["workspace"] is None:
        return
    owner, space = row["owner"], row["workspace"]
    link = lookup(db, owner, space, row["series"] or sid)
    if not link:
        parent = lookup(db, owner, space)
        if parent:
            attach(db, owner, row, parent["team"])
        return
    doc = link["doc"]
    head = db.execute("SELECT head FROM team_docs WHERE id=?", (doc,)).fetchone()[0]
    if head == sid:
        db.execute(
            "UPDATE team_versions SET number=? WHERE source=?", (row["version"], sid)
        )
        return
    if db.execute("SELECT 1 FROM team_rooms WHERE doc=?", (doc,)).fetchone():
        raise HTTPException(409, "history_live")
    history = editions.family(db, owner, sid)
    check(len(history) > 1 and history[0]["id"] == sid and history[1]["id"] == head)
    clear_ai(db, store, head)
    db.execute("UPDATE team_docs SET head=?,name=? WHERE id=?", (sid, row["name"], doc))
    db.execute("UPDATE teams SET title=? WHERE id=?", (row["name"], link["team"]))
    db.execute(
        "INSERT INTO team_versions VALUES(?,?,?,?,NULL,NULL,NULL)",
        (sid, doc, row["version"], owner.removeprefix("@account-")),
    )


def guard(db, ids):
    if not db.execute(
        "SELECT 1 WHERE to_regclass('galpi_shares') IS NOT NULL"
    ).fetchone():
        return
    from .backend.store import dump

    check(
        not db.execute(
            """SELECT 1 FROM team_versions v JOIN galpi_shares a ON a.doc=v.doc
        WHERE v.source IN (SELECT value FROM json_each(?))
        UNION ALL SELECT 1 FROM collection_mail_items WHERE source IN (SELECT value FROM json_each(?))
        UNION ALL SELECT 1 FROM collection_reports WHERE source IN (SELECT value FROM json_each(?))
        UNION ALL SELECT 1 FROM collection_results WHERE source IN (SELECT value FROM json_each(?)) LIMIT 1""",
            (dump(ids),dump(ids),dump(ids),dump(ids)),
        ).fetchone()
    )


class Use(BaseModel):
    source: str
    enabled: bool


def destination(owner):
    return next(
        key.rsplit("/", 1)[0]
        for key, model in owner.destinations.items()
        if model == owner.model
    )


def permission(db, team, source, owner):
    return (
        db.execute(
            """SELECT 1 FROM galpi_share_ai a JOIN team_members m ON m.grant_id=a.grant_id
        WHERE m.team=? AND m.account=? AND m.joined=1 AND a.source=? AND a.destination=?""",
            (team, owner.removeprefix("@account-"), source, destination(owner)),
        ).fetchone()
        is not None
    )


def clear_ai(db, store, source, grant=None):
    for row in db.execute(
        """SELECT m.role,m.account,m.grant_id FROM team_members m
            JOIN galpi_share_ai a ON m.grant_id=a.grant_id WHERE a.source=?""",
        (source,),
    ).fetchall():
        if row["role"] != "owner" and (not grant or grant == row["grant_id"]):
            store.invalidate(db, "@account-" + row["account"])
    if grant:
        db.execute(
            "DELETE FROM galpi_share_ai WHERE grant_id=? AND source=?", (grant, source)
        )
    else:
        db.execute("DELETE FROM galpi_share_ai WHERE source=?", (source,))


# Both permissions bind the exact immutable version and provider. Changing the
# grant, head or either permission invalidates even previously cited passages.
ACCESS = """ FROM team_members m JOIN galpi_shares a ON a.team=m.team
 JOIN team_docs d ON d.id=a.doc JOIN sources s ON s.id=d.head AND s.owner=a.owner
 JOIN team_members o ON o.team=m.team AND o.role='owner'
 JOIN galpi_share_ai x ON x.grant_id=m.grant_id AND x.source=s.id
 JOIN galpi_share_ai y ON y.grant_id=o.grant_id AND y.source=s.id AND y.destination=x.destination
 WHERE m.account=? AND m.joined=1 AND s.approved=1 AND x.destination=?
 AND NOT EXISTS (SELECT 1 FROM galpi_originals g WHERE g.record=s.id)
 AND NOT EXISTS (SELECT 1 FROM galpi_live_use l WHERE l.record=s.id)"""


def space_proof(db, owner, team, destination):
    from .work_memo import load
    from .backend.store import digest, dump

    if not owner.startswith("@account-"):
        return None
    link = binding(db, team)
    grant = db.execute("""SELECT grant_id FROM team_members WHERE team=? AND account=?
                        AND role IN ('owner','edit') AND joined=1""", (team, owner[9:])).fetchone()
    policy = space_policy(db, team)
    if not (grant and link and link["space"] and not link["doc"] and policy.chat):
        return None
    note = load(db, link["owner"], link["space"])
    return digest(dump([grant[0], policy.revision, note["revision"], destination]).encode())[:24]


def allowed(db, scope):
    if scope.workspace or not scope.owner.startswith("@account-"):
        return []
    if scope.shared_space:
        team, proof = scope.shared_space
        if space_proof(db, scope.owner, team, scope.destination) != proof:
            return []
        return db.execute(
            "SELECT s.id,s.name,s.version,s.created,x.token "
            + ACCESS
            + " AND a.parent=? ORDER BY s.created DESC",
            (scope.owner[9:], scope.destination, team),
        ).fetchall()
    # Constant ACCESS join; owner and destination are bound.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    return db.execute(
        "SELECT s.id,s.name,s.version,s.created,x.token "
        + ACCESS
        + " AND m.role<>'owner' ORDER BY s.created DESC",
        (scope.owner[9:], scope.destination),
    ).fetchall()


class SharedFiles:
    name = "shared_files"
    description = "공유받은 문서 중 양쪽이 현재 모델의 검색을 허용한 최신 저장본"

    def __init__(self, store):
        self.store = store

    def enabled(self, scope):
        if scope.workspace or not scope.owner.startswith("@account-"):
            return False
        with self.store().db() as db:
            if scope.shared_space:
                team, proof = scope.shared_space
                return space_proof(db, scope.owner, team, scope.destination) == proof
            return bool(allowed(db, scope)) or bool(db.execute(
                """SELECT 1 FROM team_members m JOIN galpi_shares a ON m.team=a.team
                   JOIN settings p ON p.name=('galpi.space.policy.' || a.team)
                   WHERE m.account=? AND m.joined=1 AND m.role IN ('edit','owner') AND a.doc IS NULL LIMIT 1""",
                (scope.owner[9:],)).fetchone())

    def search(self, scope, query):
        terms = query.casefold().split()[:12]
        with self.store().db() as db:
            db.execute("BEGIN")
            prefix = ""
            if scope.shared_space:
                from .work_memo import load
                team, proof = scope.shared_space
                if space_proof(db, scope.owner, team, scope.destination) != proof:
                    return
                prefix = team + "-" + proof + "-"
                link = binding(db, team)
                note = load(db, link["owner"], link["space"])
                if note["text"].strip():
                    yield prefix + "memo"
            for doc in allowed(db, scope):
                for n, body in db.execute(
                    "SELECT n,body FROM blocks WHERE source=? ORDER BY n", (doc["id"],)
                ):
                    if not body.strip():
                        continue
                    text = (doc["name"] + " " + body).casefold()
                    if not terms or any(t in text for t in terms):
                        yield prefix + doc["token"] + "_" + str(n)

    def read(self, scope, key):
        from .skills import Record

        from dataclasses import replace
        from .work_memo import load
        with self.store().db() as db:
            db.execute("BEGIN")
            address = key
            if key.startswith("W"):
                team, proof, address = key.split("-", 2) if key.count("-") == 2 else ("", "", "")
                if not proof or scope.workspace or space_proof(db, scope.owner, team, scope.destination) != proof:
                    return None
                if scope.shared_space and scope.shared_space != (team, proof):
                    return None
                scope = replace(scope, shared_space=(team, proof))
                if address == "memo":
                    link = binding(db, team)
                    note = load(db, link["owner"], link["space"])
                    if note["text"].strip():
                        return Record(key, scope.owner, "", "공유 업무 메모", note["revision"], note["text"], 0)
                    return None
            elif scope.shared_space:
                return None
            token, _, index = address.partition("_")
            if not index.isdecimal() or len(index) > 9:
                return None
            for doc in allowed(db, scope):
                if doc["token"] == token:
                    row = db.execute(
                        "SELECT body FROM blocks WHERE source=? AND n=?",
                        (doc["id"], int(index)),
                    ).fetchone()
                    if row and row[0].strip():
                        return Record(
                            key,
                            scope.owner,
                            scope.workspace,
                            doc["name"],
                            "v" + str(doc["version"]),
                            row[0],
                            doc["created"],
                        )
        return None

    def related(self, scope, key):
        token, _, index = key.partition("_")
        if not index.isdecimal() or len(index) > 9:
            return ()
        return (token + "_" + str(n) for n in (int(index) - 1, int(index) + 1) if n > 0)


def end(db, store, link):
    """Stop publishing after all invitations were revoked. Originals remain untouched."""
    team, doc = link["team"], link["doc"]
    check(not link["parent"])
    check(
        not db.execute(
            "SELECT 1 FROM team_members WHERE team=? AND role<>'owner'", (team,)
        ).fetchone()
    )
    if doc:
        check(not db.execute("SELECT 1 FROM team_rooms WHERE doc=?", (doc,)).fetchone())
        head = db.execute("SELECT head FROM team_docs WHERE id=?", (doc,)).fetchone()[0]
        clear_ai(db, store, head)
        from . import guest_edit
        guest_edit.revoke(db, doc)
        # The collection still owns this file's history. End external access
        # without detaching the private series or orphaning its submissions.
        if db.execute("SELECT 1 FROM hwpx_targets WHERE doc=?", (doc,)).fetchone():
            return
        # Archive only the old room/author mapping. Never grant previous reviews
        # or shared history to future guests of a new invitation.
        db.execute(
            """INSERT INTO galpi_closed_versions(source,doc,number,author,restored,room,point)
            SELECT source,doc,number,author,restored,room,point FROM team_versions WHERE doc=?""",
            (doc,),
        )
        db.execute("DELETE FROM team_versions WHERE doc=?", (doc,))
    else:
        children = db.execute(
            "SELECT team FROM galpi_shares WHERE parent=?", (team,)
        ).fetchall()
        db.execute("UPDATE galpi_shares SET parent=NULL WHERE parent=?", (team,))
        for (child,) in children:
            if not db.execute(
                "SELECT 1 FROM team_members WHERE team=? AND role<>'owner'", (child,)
            ).fetchone():
                end(db, store, binding(db, child))
    db.execute("DELETE FROM settings WHERE name=?", ("galpi.space.policy." + team,))
    db.execute("DELETE FROM galpi_shares WHERE team=?", (team,))
    db.execute("DELETE FROM team_members WHERE team=?", (team,))
