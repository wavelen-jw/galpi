"""Revocable document links. Signed-in participants are scoped to one active room."""

import asyncio
from hashlib import sha256
import json
import re
import secrets
from threading import BoundedSemaphore

import httpx
from fastapi import HTTPException
from starlette.responses import JSONResponse, Response

from .accounts import _matches, _verifier
from .backend.store import digest, now
from .team_access import document, member, panel_hint, require, source_row
from .web_access import identify

_slots = BoundedSemaphore(2)


def password_hash(password):
    if password is None:
        return None
    require(6 <= len(password) <= 64 and password.strip() == password, 422)
    require(_slots.acquire(False), 429)
    try:
        return _verifier(password)
    finally:
        _slots.release()


def collection_token(doc, seed):
    return digest(("collection/" + doc + "/" + seed).encode())


def revoke(db, doc):
    from . import weekly_routes
    from .form_ops import target_event
    weekly_routes.revoke(db, doc)
    target_event(db, "revoke", doc=doc)
    db.execute("DELETE FROM settings WHERE name=?", ("galpi.guest." + doc,))


def valid(record):
    # Finite records from the retired protocol must never become usable again.
    expiry = record.get("expires", 0)
    return bool(record.get("hash")) and (expiry is None or (
        record.get("version") == 2 and type(expiry) is int and expiry > now()
    ))


def deadline(days=7, until=None):
    if until is not None:
        require(type(until) is int and now() < until <= now()+366*86400, 422)
        return until
    require(days in (0, 7, 30, 90), 422)
    return now()+days*86400 if days else None


def records(db, doc):
    row = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.guest."+doc,)).fetchone()
    return json.loads(row[0]) if row else {}


def option(root, role):
    return root.get("viewer", {}) if role == "view" else root


def manage(db, team, doc, account, role, *, remove=False, days=7, until=None, expected=None):
    owner = member(db, team, account, ("owner",))
    document(db, team, doc)
    root = records(db, doc)
    item = option(root, role)
    require(valid(item) and item["grant"] == owner["grant_id"] and
            (expected is None or expected == item.get("id","legacy")), 409)
    if remove:
        if role == "view":
            del root["viewer"]
        elif root.get("viewer"):
            root = {"viewer":root["viewer"]}
        else:
            revoke(db, doc)
            return {}
    else:
        expiry = deadline(days, until)
        require(item.get("version")==2 and (expiry is None or expiry > (item["expires"] or 0)),422)
        item.update(expires=expiry)
    write(db, doc, root)
    return {}


def issue(db, team, doc, account, verifier, *, role="edit", days=7, until=None,
          members=False, download=True):
    from . import weekly_routes
    owner = member(db, team, account, ("owner",))
    require(document(db, team, doc)["name"].lower().endswith(".hwpx"), 422)
    token = secrets.token_hex(32)
    # Only the collection manager can recover a link later. Rotating it in
    # either UI must replace both the manager's seed and the guest sessions.
    root = records(db, doc)
    target = db.execute("SELECT collection FROM hwpx_targets WHERE doc=? AND team=?", (doc,team)).fetchone()
    if target:
        require(role == "edit", 409)
        weekly_routes.revoke(db, doc)
        if db.execute("SELECT 1 FROM weekly_rounds WHERE job=?", (target[0],)).fetchone():
            days, until = 0, None
        db.execute("UPDATE hwpx_targets SET link_seed=? WHERE doc=? AND team=?", (token,doc,team))
        from .form_ops import target_event
        target_event(db, "issue", doc=doc)
        token = collection_token(doc, token)
    record = dict(
        grant=owner["grant_id"], id=secrets.token_hex(12), version=2, role=role,
        hash=digest(token.encode()), expires=deadline(days, until), members=members,
        download=download, verifier=verifier, sessions={},
    )
    if role == "view":
        root["viewer"] = record
    else:
        if root.get("viewer") and not target:
            record["viewer"] = root["viewer"]
        root = record
    db.execute(
        "INSERT OR REPLACE INTO settings VALUES (?,?)",
        ("galpi.guest." + doc, json.dumps(root)),
    )
    return dict(doc=doc, token=token, expires=record["expires"], role=role, members=members, download=download)


def read(db, doc, key):
    row = db.execute(
        """SELECT s.value,d.team,d.head,m.account,m.grant_id,r.room
        FROM settings s JOIN team_docs d ON d.id=?
        JOIN team_members m ON m.team=d.team AND m.role='owner' AND m.joined=1
        LEFT JOIN team_rooms r ON r.doc=d.id WHERE s.name=?""",
        (doc, "galpi.guest." + doc),
    ).fetchone()
    require(row, 410)
    root = json.loads(row["value"])
    record = root if secrets.compare_digest(root.get("hash", ""), key) else root.get("viewer", {})
    require(
        valid(record)
        and record["grant"] == row["grant_id"]
        and secrets.compare_digest(record["hash"], key),
        410,
    )
    return row, record


def write(db, doc, record):
    if record.get("role") == "view":
        root = records(db, doc)
        require(root.get("viewer", {}).get("hash") == record["hash"], 410)
        root["viewer"] = record
        record = root
    db.execute(
        "UPDATE settings SET value=? WHERE name=?",
        (json.dumps(record), "galpi.guest." + doc),
    )


def authorize(store, doc, key, password):
    with store.db() as db:
        row, rec = read(db, doc, key)
    if rec["verifier"]:
        require(rec.get("locked", 0) <= now(), 429)
        require(_slots.acquire(False), 429)
        try:
            ok = _matches(rec["verifier"], password)
        finally:
            _slots.release()
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, rec = read(db, doc, key)
            require(rec.get("locked", 0) <= now(), 429)
            rec["failures"] = 0 if ok else rec.get("failures", 0) + 1
            if rec["failures"] >= 5:
                rec.update(locked=now() + 60, failures=0)
            write(db, doc, rec)
        require(ok, 403)
    return row


def participants(db, doc):
    items = []
    for row in db.execute(
        """SELECT a.grant_id, u.display_name, u.email FROM team_room_access a
           JOIN galpi_accounts u ON u.workspace=a.account JOIN team_rooms r ON r.room=a.room
           JOIN team_docs d ON d.id=r.doc
           WHERE r.doc=? AND a.kind IN ('participant','viewer')
           AND NOT EXISTS (SELECT 1 FROM team_members m WHERE m.team=d.team
                           AND m.account=a.account AND m.joined=1)
           ORDER BY a.rowid""", (doc,)
    ):
        local, _, domain = row["email"].partition("@")
        items.append(dict(grantId=row["grant_id"], name=row["display_name"] or "참여자",
                          hint=local[:min(2, max(1, len(local)-2))]+"***@"+domain))
    return items


def exclude_participant(db, doc, grant):
    row = db.execute(
        """SELECT r.room,r.owner_key,s.identity,a.account FROM team_rooms r
           JOIN team_room_access a ON a.room=r.room
           LEFT JOIN team_seats s ON s.room=r.room AND s.grant_id=a.grant_id
           WHERE r.doc=? AND a.grant_id=? AND a.kind IN ('participant','viewer')""", (doc, grant)
    ).fetchone()
    require(row)
    if row["account"]:
        from . import weekly_routes
        weekly_routes.revoke(db, doc, row["account"])
    db.execute("UPDATE team_room_access SET kind='removed' WHERE room=? AND grant_id=?",
               (row["room"], grant))
    db.execute("DELETE FROM team_seats WHERE room=? AND grant_id=?", (row["room"], grant))
    return row if row["identity"] else None


def targets(db, panel, account, doc=""):
    rows = db.execute(
        """SELECT d.team,d.id,d.name,d.head,d.final,v.number,s.status,
                  r.opened,r.reservation AS generation,u.display_name AS inviter
           FROM team_room_access a JOIN team_rooms r ON r.room=a.room
           JOIN team_docs d ON d.id=r.doc JOIN team_versions v ON v.source=d.head
           JOIN team_members owner ON owner.team=d.team AND owner.role='owner' AND owner.joined=1
           JOIN galpi_accounts u ON u.workspace=owner.account
           JOIN sources s ON s.id=d.head
           WHERE a.account=? AND a.kind IN ('participant','viewer') AND (?='' OR d.id=?)
           AND NOT EXISTS (SELECT 1 FROM team_members m WHERE m.team=d.team
                           AND m.account=a.account AND m.joined=1)
           ORDER BY a.rowid DESC""", (account, doc, doc)
    )
    result = []
    for row in rows:
        item = dict(row, notes=0, canEnd=False)
        team = item.pop("team")
        result.append(dict(panel, team=team, doc=item, inviter=item.pop("inviter") or "관리자",
                           owner=False, allowPrint=True))
    return result


def register(db, doc, key, login, user, room):
    row, rec = read(db, doc, key)
    require(identify(db, login) == user, 401)
    require(room and row["room"] == room, 409)
    direct = db.execute(
        "SELECT role,joined FROM team_members WHERE team=? AND account=?", (row["team"], user)
    ).fetchone()
    if direct and direct["joined"]:
        # In particular, a viewer cannot upgrade their assigned role with a link.
        return
    require(not direct or direct["role"] == "edit", 403)
    viewing = rec.get("role") == "view"
    db.execute(
        """INSERT OR IGNORE INTO team_room_access(room,account,grant_id,kind)
           VALUES(?,?,?,?)""", (room, user, secrets.token_hex(18), 'viewer' if viewing else 'participant')
    )
    if not viewing:
        db.execute("UPDATE team_room_access SET kind='participant',grant_id=? WHERE room=? AND account=? AND kind='viewer'",
                   (secrets.token_hex(18),room,user))
    require(db.execute(
        "SELECT 1 FROM team_room_access WHERE room=? AND account=? AND kind IN ('participant','viewer')",
        (room, user),
    ).fetchone(), 403)


async def entry(panel, req, login=""):
    from .team_panel import position, ms
    from .collection_submit import admission
    from .ops_log import current

    require(getattr(panel, "panel", None) and req.method == "POST", 404)
    require(req.headers.get("content-type") == "application/json", 415)
    raw = bytearray()
    async for part in req.stream():
        require(len(raw) + len(part) <= 2048, 413)
        raw.extend(part)
    try:
        body = json.loads(raw)
        require(isinstance(body, dict), 400)
        doc, token = body.get("doc"), body.get("token")
        require(
            isinstance(doc, str)
            and re.fullmatch("T[a-f0-9]{16}", doc)
            and isinstance(token, str)
            and re.fullmatch("[a-f0-9]{64}", token),
            410,
        )
        key = digest(token.encode())
        with panel.store.db() as db:
            user = identify(db, login) if login else None
            row, rec = read(db, doc, key)
            if "name" not in body and "account" not in body:
                response = dict(password=bool(rec["verifier"]), members=rec.get("members",False),
                                expires=rec["expires"],role=rec.get("role","edit"),download=rec.get("download",False))
                if rec.get("members") and not user:
                    return JSONResponse(response)
                if not rec["verifier"] and panel.panel.get("origin"):
                    response["liveOrigin"] = panel.panel["origin"]
                target = db.execute("""SELECT w.job FROM hwpx_targets t
                            LEFT JOIN weekly_rounds w ON w.job=t.collection WHERE t.doc=?""", (doc,)).fetchone()
                if target:
                    response["collection"] = True
                    if not target[0]:
                        from .form_links import gate
                        limits=gate(db,doc,user,panel.store)
                        if limits is None:
                            raise HTTPException(403)
                        response.update(uploadOnly=bool(limits["uploadOnly"]),replaced=bool(limits["replacement"]))
                        response["form"] = True
                if user:
                    response["account"] = user
                return JSONResponse(response)
            require(user or not rec.get("members"), 403)
            from .form_links import gate
            gate(db,doc,user,panel.store,editor=True)
        require(body.get("account") == user and (user or "account" not in body), 409)
        name, password = body.get("name"), body.get("password", "")
        require(
            (user or (isinstance(name, str) and name.strip() and re.fullmatch(r"[\w .-]{1,10}", name)))
            and isinstance(password, str)
            and len(password) <= 64,
            422,
        )
        row = await asyncio.to_thread(authorize, panel.store, doc, key, password)
        # Only the issuing owner can authorize starting this one room.
        await panel.start(row["team"], doc, row["account"], row["head"], link_key=key)
        with panel.store.db() as db:
            row, rec = read(db, doc, key)
            room = db.execute(
                "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
            ).fetchone()
            require(room, 409)
            sha = source_row(db, doc, room["base"])["hash"]
        status = (await panel.rpc(room, "status")).json()
        state = position(status, room["room"], sha)
        if user:
            with panel.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                register(db, doc, key, login, user, room["room"])
                hint = panel_hint(db, panel.panel, row["team"], doc, user)
            return JSONResponse(dict(team=row["team"], doc=doc, **hint))
        viewer = rec.get("role") == "view"
        credential = secrets.token_hex(32)
        sid = "guest-" + secrets.token_hex(18)
        identity = secrets.token_hex(24)
        label = name.strip()[:8] + "-" + sha256(identity.encode()).hexdigest()[:4]
        expires = ms() + 3600000
        if rec["expires"] is not None:
            expires = min(expires, rec["expires"] * 1000)
        proof = (
            await panel.rpc(
                room,
                "admit",
                userId=identity,
                documentId=doc,
                alias="손님 " + label,
                role="viewer" if viewer else "editor",
                origin=panel.config.host,
                sessionId=sid,
                source=sha,
                generation=state["generation"],
                edition=state["edition"],
                expiresAt=expires,
            )
        ).json()
        with panel.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row, rec = read(db, doc, key)
            require(row["room"] == room["room"], 409)
            db.execute(
                "INSERT OR IGNORE INTO team_live_binding(room,source,generation,edition) VALUES(?,?,?,?)",
                (room["room"], sha, state["generation"], state["edition"]),
            )
            panel.bound(db, room["room"], state)
            rec["sessions"] = {
                k: v
                for k, v in rec["sessions"].items()
                if v["until"] > ms() and v["room"] == room["room"]
            }
            require(len(rec["sessions"]) < 64, 429)
            rec["sessions"][sid] = dict(
                room=room["room"],
                identity=identity, alias=label, viewer=viewer,
                actions=digest(credential.encode()),
                generation=state["generation"],
                edition=state["edition"],
                until=proof["joinUntil"],
                expiry=proof["expiresAt"],
                proof=digest(proof["sessionProof"].encode()),
            )
            filename = document(db, row["team"], doc)["name"]
            collection = admission(db, doc, room["room"])
            db_weekly = bool(collection and db.execute(
                "SELECT 1 FROM weekly_rounds w JOIN hwpx_targets t ON t.collection=w.job WHERE t.doc=?", (doc,)
            ).fetchone())
            if collection:
                require(not viewer,403)
                rec["sessions"][sid]["submit"] = digest(credential.encode())
                from .form_ops import target_event
                target_event(db, "join", doc=doc)
                collection["credential"] = credential
            write(db, doc, rec)
        result: dict[str, str | dict[str, object]] = dict(
            origin=panel.config.editor, sessionId=sid, sessionProof=proof["sessionProof"]
        )
        if rec.get("version") == 2 and not db_weekly:
            result["actions"] = dict(room=room["room"], credential=credential, name=filename,
                                     viewer=viewer, download=rec.get("download", False))
        if collection:
            result["collection"] = collection
        context = current.get()
        if context and context[0].enabled:
            panel.remember_entry(sid)
            result["entryPermit"] = context[0].guest_reports.issue(context[1])
        return JSONResponse(result)
    except (ValueError, RecursionError, UnicodeError):
        raise HTTPException(400) from None
    except (OSError, httpx.HTTPError):
        raise HTTPException(503) from None


def _sessions(db, room):
    from .team_panel import ms

    row = db.execute(
        """SELECT r.doc,s.value,m.grant_id FROM team_rooms r
        JOIN team_docs d ON d.id=r.doc JOIN team_members m ON m.team=d.team
        JOIN settings s ON s.name=('galpi.guest.' || r.doc)
        WHERE r.room=? AND m.joined=1 AND m.role='owner'""",
        (room,),
    ).fetchone()
    require(row, 403)
    root = json.loads(row["value"])
    for rec in (root, root.get("viewer", {})):
        if rec.get("grant") != row["grant_id"] or not valid(rec):
            continue
        for ident, item in rec["sessions"].items():
            if item["room"] == room and item["until"] > ms():
                yield row["doc"], rec, ident, item


def pending(db, room, sid):
    for doc, rec, ident, item in _sessions(db, room):
        if sid == ident and "proof" in item:
            return doc, rec, item
    raise HTTPException(403)


def session(db, room, browser):
    for _, _, ident, item in _sessions(db, room):
        if browser and secrets.compare_digest(item.get("browser", ""), browser):
            return dict(
                room=room,
                sid=ident,
                session=ident,
                seat=browser,
                credential=item["ticket"],
                expires=item["until"],
            )
    raise HTTPException(403)


async def redeem(panel, room, path, token, data, payload):
    sid = data["sessionId"]
    require(data.get("origin") == panel.config.host, 403)
    with panel.store.db() as db:
        doc, _, item = pending(db, room, sid)
        require(
            secrets.compare_digest(
                item["proof"], digest((room + "." + token).encode())
            ),
            403,
        )
    response = await panel.post(
        path, token, payload, relay=True, **{"Content-Type": "application/json"}
    )
    h = response.headers
    require(
        response.is_success
        and h.get("x-ticket")
        and h.get("x-document") == doc
        and h.get("x-role") == ("viewer" if item.get("viewer") else "editor")
        and digest(response.content) == h.get("x-sha")
        and len(response.content) == int(h.get("content-length", "-1")),
        502,
    )
    with panel.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        doc, rec, item = pending(db, room, sid)
        del item["proof"]
        cookie = secrets.token_urlsafe(32)
        item.update(
            browser=digest(cookie.encode()),
            ticket=digest(h["x-ticket"].encode()),
            until=item["expiry"],
        )
        write(db, doc, rec)
    result = Response(
        response.content,
        headers={
            k: v for k, v in h.items() if k == "content-type" or k.startswith("x-")
        },
    )
    result.set_cookie(
        "__Host-galpi-guest-" + room,
        cookie,
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return result
