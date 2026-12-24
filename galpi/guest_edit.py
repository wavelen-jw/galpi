"""A revocable document capability. Guests never receive an account or membership."""

import asyncio
import json
import re
import secrets
from threading import BoundedSemaphore

import httpx
from fastapi import HTTPException
from starlette.responses import JSONResponse, Response

from .accounts import _matches, _verifier
from .backend.store import digest, now
from .teams import document, member, require, source_row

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


def issue(db, team, doc, account, verifier):
    owner = member(db, team, account, ("owner",))
    require(document(db, team, doc)["name"].lower().endswith(".hwpx"), 422)
    token = secrets.token_hex(32)
    record = dict(
        grant=owner["grant_id"],
        hash=digest(token.encode()),
        expires=now() + 86400,
        verifier=verifier,
        sessions={},
    )
    db.execute(
        "INSERT OR REPLACE INTO settings VALUES (?,?)",
        ("galpi.guest." + doc, json.dumps(record)),
    )
    return dict(doc=doc, token=token, expires=record["expires"])


def read(db, doc, key):
    row = db.execute(
        """SELECT s.value,d.team,d.head,m.account,m.grant_id,r.room
        FROM settings s JOIN team_docs d ON d.id=?
        JOIN team_members m ON m.team=d.team AND m.role='owner' AND m.joined=1
        LEFT JOIN team_rooms r ON r.doc=d.id WHERE s.name=?""",
        (doc, "galpi.guest." + doc),
    ).fetchone()
    require(row, 410)
    record = json.loads(row["value"])
    require(
        record["expires"] > now()
        and record["grant"] == row["grant_id"]
        and secrets.compare_digest(record["hash"], key),
        410,
    )
    return row, record


def write(db, doc, record):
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


async def entry(panel, req):
    from .team_panel import position, ms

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
        if "name" not in body:
            with panel.store.db() as db:
                _, rec = read(db, doc, key)
            return JSONResponse(dict(password=bool(rec["verifier"])))
        name, password = body["name"], body.get("password", "")
        require(
            isinstance(name, str)
            and name.strip()
            and re.fullmatch(r"[\w .-]{1,10}", name)
            and isinstance(password, str)
            and len(password) <= 64,
            422,
        )
        row = await asyncio.to_thread(authorize, panel.store, doc, key, password)
        # Only the issuing owner can authorize starting this one room.
        await panel.start(row["team"], doc, row["account"], row["head"])
        with panel.store.db() as db:
            row, rec = read(db, doc, key)
            room = db.execute(
                "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
            ).fetchone()
            require(room, 409)
            sha = source_row(db, doc, room["base"])["hash"]
        status = (await panel.rpc(room, "status")).json()
        state = position(status, room["room"], sha)
        sid = "guest-" + secrets.token_hex(18)
        proof = (
            await panel.rpc(
                room,
                "admit",
                userId=secrets.token_hex(24),
                documentId=doc,
                alias="손님 " + name.strip(),
                role="editor",
                origin=panel.config.host,
                sessionId=sid,
                source=sha,
                generation=state["generation"],
                edition=state["edition"],
                expiresAt=min(ms() + 3600000, rec["expires"] * 1000),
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
                until=proof["joinUntil"],
                expiry=proof["expiresAt"],
                proof=digest(proof["sessionProof"].encode()),
            )
            write(db, doc, rec)
        return JSONResponse(
            dict(
                origin=panel.config.editor,
                sessionId=sid,
                sessionProof=proof["sessionProof"],
            )
        )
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
    rec = json.loads(row["value"])
    require(rec["grant"] == row["grant_id"] and rec["expires"] > now(), 403)
    for ident, item in rec["sessions"].items():
        if item["room"] != room or item["until"] <= ms():
            continue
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
        and h.get("x-role") == "editor"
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
        max_age=3600,
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return result
