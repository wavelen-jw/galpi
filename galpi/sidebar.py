"""Account navigation only. Sections (legacy project ids) never change a chat's ACL or search scope."""

import base64
import hashlib
import json
import secrets
import unicodedata

from starlette.exceptions import HTTPException

from . import shared, web_access
from .backend import runs

PINNED = "pinned"
RECENT = "recent"


def _name(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or any(unicodedata.category(c) in ("Cc", "Cs") for c in value)
    ):
        raise HTTPException(400)
    return value.strip()


def _insert(ids, item, anchor, after):
    if item in ids:
        ids.remove(item)
    if anchor is None:
        ids.insert(0, item)
    elif anchor in ids:
        ids.insert(ids.index(anchor) + int(after), item)
    else:
        raise HTTPException(409)


STEP = 1 << 32


def _layout(db, state, owners):
    # Convert legacy JSON exactly once, under the same lock as the settings change.
    for chat, section in state.pop("members", {}).items():
        db.execute(
            "UPDATE chat_nav SET section=? WHERE chat=? AND owner IN (SELECT value FROM json_each(?))",
            (section, chat, owners),
        )
    order = state.pop("order", {})
    state["manual"] = list(order)
    for col, groups in (("manual", order.values()), ("pin", [state.pop("pinned", [])])):
        for group in groups:
            db.executemany(
                "UPDATE chat_nav SET pin=? WHERE chat=? AND owner IN (SELECT value FROM json_each(?))"
                if col == "pin"
                else "UPDATE chat_nav SET manual=? WHERE chat=? AND owner IN (SELECT value FROM json_each(?))",
                ((i * STEP, c, owners) for i, c in enumerate(group, 1)),
            )


def _rank(db, owners, group, item, anchor, after):
    args = (owners, group, item)
    for _ in range(2):
        start = db.execute(
            "SELECT min(pos) FROM chat_nav WHERE owner IN (SELECT value FROM json_each(?)) AND bucket=? AND chat<>?",
            args,
        ).fetchone()[0]
        if start is None:
            if anchor:
                raise HTTPException(409)
            return STEP
        if start > 0:
            if not anchor:
                if start > 1:
                    return start // 2
            else:
                row = db.execute(
                    "SELECT pos FROM chat_nav WHERE owner IN (SELECT value FROM json_each(?)) AND bucket=? AND chat<>? AND chat=?",
                    (*args, anchor),
                ).fetchone()
                if not row:
                    raise HTTPException(409)
                pos = row[0]
                neighbor = db.execute(
                    "SELECT min(pos) FROM chat_nav WHERE owner IN (SELECT value FROM json_each(?)) AND bucket=? AND chat<>? AND pos>?"
                    if after
                    else "SELECT max(pos) FROM chat_nav WHERE owner IN (SELECT value FROM json_each(?)) AND bucket=? AND chat<>? AND pos<?",
                    (*args, pos),
                ).fetchone()[0]
                if neighbor is None:
                    neighbor = pos + 2 * STEP if after else 0
                if abs(pos - neighbor) > 1:
                    return (pos + neighbor) // 2
        # First manual sort, or exhausted integer gap. Freeze order only in this group.
        db.execute(
            """WITH ordered AS MATERIALIZED (SELECT chat,row_number() OVER
              (ORDER BY pos,tie,chat)*? AS r FROM chat_nav WHERE owner IN (SELECT value FROM json_each(?)) AND bucket=? AND chat<>?)
              UPDATE chat_nav SET pin=CASE WHEN ?<>0 THEN ordered.r ELSE pin END,
              manual=CASE WHEN ?<>0 THEN manual ELSE ordered.r END
              FROM ordered WHERE chat_nav.chat=ordered.chat""",
            (STEP, *args, group == PINNED, group == PINNED),
        )
    raise HTTPException(409)


def _change(db, state, owners, op):
    if not isinstance(op, dict) or type(op.get("version")) is not int:
        raise HTTPException(400)
    if op["version"] != state["version"]:
        raise HTTPException(409)
    action, item = op.get("action"), op.get("id")
    projects = state["projects"]
    names = {p["id"]: p for p in projects}
    manual = state["manual"]
    if action == "addProject":
        project = {"id": "P" + secrets.token_hex(10), "title": _name(op.get("title"))}
        projects.append(project)
        if "id" not in op:
            return
        names[project["id"]] = project
        action, op = "move", {"to": project["id"]}
    if not isinstance(item, str):
        raise HTTPException(400)
    if action in (
        "collapseProject",
        "renameProject",
        "deleteProject",
        "moveProject",
        "resetOrder",
    ):
        if item not in names and not (item == RECENT and action == "resetOrder"):
            raise HTTPException(404)
        if action == "collapseProject":
            if type(op.get("collapsed")) is not bool:
                raise HTTPException(400)
            names[item]["collapsed"] = op["collapsed"]
        elif action == "renameProject":
            names[item]["title"] = _name(op.get("title"))
        elif action == "moveProject":
            ids = list(names)
            _insert(ids, item, op.get("anchor"), op.get("after") is True)
            projects[:] = [names[i] for i in ids]
        else:
            if item in manual:
                manual.remove(item)
            dest = item
            if action == "deleteProject":
                projects.remove(names[item])
                dest = RECENT
            db.execute(
                """UPDATE chat_nav SET section=?,manual=NULL WHERE section=?
                       AND owner IN (SELECT value FROM json_each(?))""",
                (dest, item, owners),
            )
        return

    def visible(cid):
        return (
            isinstance(cid, str)
            and db.execute(
                """SELECT 1 FROM active_chats WHERE id=?
                    AND (title<>'' OR head IS NOT NULL) AND owner IN (SELECT value FROM json_each(?))""",
                (cid, owners),
            ).fetchone()
        )

    if not visible(item):
        raise HTTPException(404)
    if action == "rename":
        db.execute(
            "UPDATE chats SET title=? WHERE id=?", (_name(op.get("title")), item)
        )
        return
    if action == "unpin":
        db.execute("UPDATE chat_nav SET pin=NULL WHERE chat=?", (item,))
        return
    if action != "move":
        raise HTTPException(400)
    group, anchor = op.get("to"), op.get("anchor")
    if not isinstance(group, str) or (
        group not in (RECENT, PINNED) and group not in names
    ):
        raise HTTPException(404)
    if anchor is not None and (anchor == item or not visible(anchor)):
        raise HTTPException(404)
    rank = None
    if group == PINNED or anchor or group in manual:
        rank = _rank(db, owners, group, item, anchor, op.get("after") is True)
    if group == PINNED:
        db.execute("UPDATE chat_nav SET pin=? WHERE chat=?", (rank, item))
        return
    if group in names:
        names[group].pop("collapsed", None)
    if rank and group not in manual:
        manual.append(group)
    db.execute(
        "UPDATE chat_nav SET section=?,manual=?,pin=NULL WHERE chat=?",
        (group, rank, item),
    )


_ROWS = """SELECT c.id,c.owner,c.title,c.updated,c.head,t.provider AS last,t.status AS head_status,t.created AS started,
        n.bucket,n.section,n.pos,n.tie FROM chat_nav n CROSS JOIN active_chats c
        LEFT JOIN turns t ON t.id=c.head AND t.owner=c.owner
        WHERE c.id=n.chat AND c.owner=n.owner AND (c.title<>'' OR c.head IS NOT NULL) """


def sidebar(
    store,
    session,
    browser,
    expected,
    models,
    op=None,
    pages=None,
    focus=None,
    previous=None,
):
    if pages is not None and (
        not pages.isascii()
        or not pages.isdecimal()
        or not 1 <= len(pages) <= 8
        or int(pages) < 1
    ):
        raise HTTPException(400)
    with store() as db:
        key = web_access.key("sidebar", expected or "")
        old = db.execute(
            "SELECT 1 FROM settings WHERE name=? AND instr(value,'\"members\"')>0",
            (key,),
        ).fetchone()
        db.execute("BEGIN IMMEDIATE" if op is not None or old else "BEGIN")
        uid = web_access.owner(db, session, browser)
        if not uid or uid != expected:
            raise HTTPException(401)
        member = session.startswith("work.account-session.")
        owners = {
            (shared.library(uid, m) if member else m + "-" + uid): m for m in models
        }
        allowed = json.dumps(list(owners))
        destinations = (
            {p.key: k for k, p in models.items() if k in shared.ACCOUNT_MODELS}
            if member
            else {}
        )
        record = db.execute(
            "SELECT value FROM settings WHERE name=?", (key,)
        ).fetchone()
        state: dict = (
            json.loads(record[0]) if record else dict(version=0, projects=[], manual=[])
        )
        legacy = "members" in state
        if legacy:
            _layout(db, state, allowed)
        if op is not None:
            _change(db, state, allowed, op)
            state["version"] += 1
        if op is not None or legacy:
            db.execute(
                "INSERT OR REPLACE INTO settings VALUES (?,?)", (key, json.dumps(state))
            )

        def public(r):
            storage = owners[r["owner"]]
            if storage in shared.ACCOUNT_MODELS:
                storage = destinations.get(
                    (r["last"] or "").partition("/history=")[0], storage
                )
            return dict(
                id=r["id"],
                title=r["title"],
                updated=r["updated"],
                head=r["head"],
                head_status=r["head_status"],
                storage=storage,
                pinned=r["bucket"] == PINNED,
                project=None if r["section"] == RECENT else r["section"],
            )

        rev = list(
            map(
                tuple,
                db.execute(
                    """SELECT * FROM nav_revision WHERE owner IN
                         (SELECT value FROM json_each(?)) ORDER BY owner""",
                    (allowed,),
                ),
            )
        )
        stamp = hashlib.sha256(
            json.dumps([allowed, rev, state["version"]]).encode()
        ).hexdigest()
        page = int(pages or 1)
        bookmarks = None
        if previous and page > 1:
            try:
                ver, index, marks = json.loads(base64.urlsafe_b64decode(previous))
                if (
                    ver == stamp
                    and index == page - 1
                    and isinstance(marks, dict)
                    and all(
                        isinstance(x, list)
                        and len(x) == 3
                        and all(type(i) is int and abs(i) < 2**63 for i in x[:2])
                        and isinstance(x[2], str)
                        for x in marks.values()
                    )
                ):
                    bookmarks = marks
            except (ValueError, TypeError, RecursionError):
                pass
        limit = 30 if bookmarks is not None else (30 * page if pages else -1)
        rows = []
        more = {}
        for group in [PINNED, RECENT] + [
            p["id"] for p in state["projects"] if not pages or not p.get("collapsed")
        ]:
            if bookmarks is not None and group not in bookmarks:
                continue
            mark = bookmarks[group] if bookmarks else []
            clause = "AND (n.pos,n.tie,n.chat)>(?,?,?)" if mark else ""
            batch = []
            for owner in owners:
                batch.extend(
                    # Constant query fragments; pagination and filters are bound.
                    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                    db.execute(
                        _ROWS
                        + " AND n.owner=? AND n.bucket=? "
                        + clause
                        + " ORDER BY n.pos,n.tie,n.chat LIMIT ?",
                        (owner, group, *mark, limit + 1 if pages else -1),
                    )
                )
            batch.sort(key=lambda r: (r["pos"], r["tie"], r["id"]))
            if pages and len(batch) > limit:
                batch = batch[:limit]
                more[group] = [batch[-1][k] for k in ("pos", "tie", "id")]
            rows.extend(map(public, batch))
        if not pages:
            return dict(state, chats=rows)
        focused = None
        if focus and not any(r["id"] == focus for r in rows):
            f = next(
                (
                    hit
                    for owner in owners
                    if (
                        # Constant query fragments; pagination and filters are bound.
                        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                        hit := db.execute(
                            _ROWS + " AND n.chat=? AND n.owner=?", (focus, owner)
                        ).fetchone()
                    )
                ),
                None,
            )
            focused = public(f) if f else None
        cursor = base64.urlsafe_b64encode(
            json.dumps([stamp, page, more]).encode()
        ).decode()
        running = db.execute(
            """SELECT 1 FROM turns t JOIN active_chats c ON t.id=c.head AND c.owner=t.owner
                  WHERE t.status='running' AND t.owner IN (SELECT value FROM json_each(?)) LIMIT 1""",
            (allowed,),
        ).fetchone()
        activity = []
        if member:
            owner = shared.library(uid, "solar")
            entries = runs.pending(db, owner) if owner in owners else {}
            if entries:
                # Constant query fragments; pagination and filters are bound.
                # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                hits = db.execute(
                    _ROWS + " AND n.owner=? AND n.chat IN (SELECT value FROM json_each(?))",
                    (owner, json.dumps(list(entries))),
                )
                current = {r["id"]: r for r in hits}
                for cid, (turn, kind) in reversed(entries.items()):
                    if (row := current.get(cid)) and row["head"] == turn and row["head_status"]:
                        activity.append(dict(public(row), kind=kind, started=row["started"]))
        return dict(
            state,
            chats=rows,
            activity=activity,
            append=bookmarks is not None,
            cursor=cursor,
            more=sorted(more),
            running=bool(running),
            focused=focused,
        )
