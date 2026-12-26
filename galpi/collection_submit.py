"""Accept a synchronized Onedit checkpoint without granting general save access."""

from dataclasses import dataclass
import json
import secrets

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import guest_edit, team_panel
from .backend.store import digest, now, uid
from .teams import document, require, source_row


class Session(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sessionId: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    room: str = Field(pattern="^[0-9a-f]{36}$")
    credential: str | None = Field(default=None, max_length=64)


class Send(Session):
    requestId: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    previous: str | None = Field(pattern=r"^S[0-9a-f]{16}$")
    generation: int = Field(ge=0, lt=2**53)
    edition: int = Field(ge=0, lt=2**53)
    head: int = Field(ge=0, lt=2**53)
    revision: int = Field(ge=0, lt=2**53)


def current(db, target):
    row = db.execute(
        """SELECT h.id,h.number,h.submitted AS time FROM hwpx_targets t
           JOIN hwpx_submissions h ON h.id=t.applied AND h.target=t.id WHERE t.id=?""",
        (target,),
    ).fetchone()
    return dict(row) if row else None


def admission(db, doc, room) -> dict | None:
    row = db.execute(
        """SELECT t.id,t.name,c.title,c.deadline FROM hwpx_targets t
           JOIN hwpx_collections c ON c.id=t.collection WHERE t.doc=?""", (doc,)
    ).fetchone()
    if row:
        return dict(title=row["title"], name=row["name"], deadline=row["deadline"],
                    room=room, current=current(db, row["id"]))


def register(db, target, channel, request_id, saved, previous, *, room=None, point=None, revision=None):
    """Register one immutable source and advance the applied version under the same write lock."""
    submitted = now()
    key = uid("S")
    db.execute(
        """INSERT INTO hwpx_submissions
           (id,target,channel,request_id,source,number,submitted,previous,room,point,revision)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (key, target, channel, request_id, saved["id"], saved["number"], submitted, previous,
         room, point, revision),
    )
    require(db.execute(
        "UPDATE hwpx_targets SET applied=?,dirty=0 WHERE id=? AND applied IS ?",
        (key, target, previous),
    ).rowcount, 409)
    return dict(id=key, time=submitted, number=saved["number"])


class AlreadySubmitted(Exception):
    """The transaction must exit without another write, even on a concurrent replay."""


def receipt(item, source, point, revision):
    return dict(current=item, source=source, number=item["number"], point=point, revision=revision)


@dataclass(frozen=True)
class Submission:
    data: Send
    target: str
    user: str
    login: str

    def matches(self, point):
        return all(getattr(self.data, k) == point[k] for k in ("generation", "edition", "head", "revision"))

    def check(self, db, team, doc, room):
        data = self.data
        require(data.room == room, 403)
        row = authorize(db, data, self.user, self.login, team, doc)
        require(row["id"] == self.target, 403)
        # A lost acknowledgement is recoverable even after more editing. A
        # superseded receipt can never reapply its source or report it as current.
        old = db.execute(
            """SELECT * FROM hwpx_submissions WHERE target=? AND channel='coauthor'
               AND (request_id=? OR (room=? AND point=?))
               ORDER BY CASE WHEN request_id=? THEN 0 ELSE 1 END LIMIT 1""",
            (self.target, data.requestId, room, data.head, data.requestId),
        ).fetchone()
        if old:
            require(old["id"] == row["applied"] and old["room"] == room
                    and old["point"] == data.head and old["revision"] == data.revision, 409)
            raise AlreadySubmitted(receipt(current(db, self.target), old["source"], data.head, data.revision))
        require(row["applied"] == data.previous, 409)

    def record(self, db, saved):
        data = self.data
        # Opening a fresh room on a previously submitted version and pressing
        # submit without editing must not create a second history entry.
        applied = db.execute(
            "SELECT id FROM hwpx_submissions WHERE target=? AND source=?", (self.target, saved["id"])
        ).fetchone()
        if applied:
            require(applied["id"] == data.previous, 409)
            item = current(db, self.target)
        else:
            item = register(db, self.target, "coauthor", data.requestId, saved, data.previous,
                            room=data.room, point=data.head, revision=data.revision)
        return receipt(item, saved["id"], data.head, data.revision)


def authorize(db, data, user, login, team, doc):
    row = db.execute(
        """SELECT t.id,t.applied,t.team,t.doc FROM hwpx_targets t
           JOIN team_rooms r ON r.doc=t.doc JOIN team_docs d ON d.id=r.doc AND d.team=t.team
           WHERE r.room=?""", (data.room,),
    ).fetchone()
    require(row, 403)
    if user:
        actor = team_panel.active(db, data.sessionId, user)
        require(actor["role"] in team_panel.EDIT and actor["login"] == login
                and actor["room"] == data.room and row["team"] == team == actor["team"]
                and row["doc"] == doc == actor["doc"], 403)
        require(db.execute(
            "SELECT 1 FROM team_connections WHERE seat=? AND session=? AND credential IS NOT NULL",
            (actor["seat"], login),
        ).fetchone(), 403)
    else:
        actor = next((item for key, _, sid, item in guest_edit._sessions(db, data.room)
                      if key == row["doc"] and sid == data.sessionId), None)
        if not actor or not actor.get("ticket") or not actor.get("browser") or not data.credential:
            raise HTTPException(403)
        require(secrets.compare_digest(actor.get("submit", ""), digest(data.credential.encode())), 403)
        require((not doc or doc == row["doc"]) and (not team or team == row["team"]), 403)
    if isinstance(data, Send):
        require(actor["generation"] == data.generation and actor["edition"] == data.edition, 409)
    return row


async def submit(panel, request, *, user="", team="", doc=""):
    require(getattr(panel, "panel", None) and request.method == "POST", 404)
    require(request.headers.get("content-type") == "application/json", 415)
    raw = bytearray()
    async for part in request.stream():
        require(len(raw) + len(part) <= 2048, 413)
        raw.extend(part)
    try:
        body = json.loads(raw)
        require(isinstance(body, dict), 422)
        data = (Send if "requestId" in body else Session).model_validate(body)
    except (ValueError, RecursionError):
        raise HTTPException(422) from None
    login = request.scope["galpi.session"] if user else ""
    try:
        with panel.store.db() as db:
            db.execute("BEGIN")
            row = authorize(db, data, user, login, team, doc)
            if not isinstance(data, Send):
                return dict(current=current(db, row["id"]))
            team, doc = row["team"], row["doc"]
            pending = Submission(data, row["id"], user, login)
            pending.check(db, team, doc, data.room)
            state = db.execute("SELECT * FROM team_rooms WHERE room=?", (data.room,)).fetchone()
            d = document(db, team, doc)
            sha = source_row(db, doc, state["base"])["hash"]
        return await panel.snapshot(team, doc, user or "@guest", d, state, sha, False, login,
                                    submission=pending)
    except AlreadySubmitted as prior:
        return prior.args[0]
    except (httpx.HTTPError, OSError, ValueError) as exc:
        raise HTTPException(503, "link_offline") from exc
