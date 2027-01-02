"""Team grants and immutable editions shared by collaboration and collection.

Use member for team-wide actions. A room grant only applies to panel_member
for its own document. Callers retain their transactions and recheck grants
after asynchronous work before committing any changes.
"""

import json
import unicodedata

from fastapi import HTTPException

from .backend.store import digest
from .storage import checksum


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


def require(ok, status=404):
    if not ok:
        raise HTTPException(
            status, "team_changed" if status == 409 else "team_unavailable"
        )


def member_tag(db, team, account):
    row = db.execute("SELECT parent FROM galpi_shares WHERE team=?", (team,)).fetchone()
    group = (row and row[0]) or team
    return digest((group + ":" + account).encode())[:5]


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
        """SELECT a.grant_id,a.account,d.team,CASE WHEN a.kind='viewer' THEN 'view' ELSE 'edit' END AS role,0 AS joined FROM team_room_access a
           JOIN team_rooms r ON r.room=a.room JOIN team_docs d ON d.id=r.doc
           WHERE d.team=? AND d.id=? AND a.account=? AND a.kind IN ('participant','viewer')""",
        (team, doc, account),
    ).fetchone()
    require(row)
    require(row["role"] in roles, 403)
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
