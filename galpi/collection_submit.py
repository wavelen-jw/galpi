"""Accept a synchronized Onedit checkpoint without granting general save access."""

import asyncio
from dataclasses import dataclass
import json
import secrets

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import guest_edit, team_panel, collection_review, collection_validation, collection_briefing, collection_close
from .backend.store import digest, now, uid
from .team_access import document, require, source_row


class Session(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sessionId: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    room: str = Field(pattern="^[0-9a-f]{36}$")
    credential: str | None = Field(default=None, max_length=64)


class Send(Session):
    acknowledge: bool = False
    reviewId: str | None = Field(default=None, pattern=r"^S[0-9a-f]{16}$")
    requestId: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,96}$")
    previous: str | None = Field(pattern=r"^S[0-9a-f]{16}$")
    generation: int = Field(ge=0, lt=2**53)
    edition: int = Field(ge=0, lt=2**53)
    head: int = Field(ge=0, lt=2**53)
    revision: int = Field(ge=0, lt=2**53)


def current(db, target):
    row = db.execute(
        """SELECT h.id,coalesce(p.number,h.number) AS number,coalesce(p.submitted,h.submitted) AS time
           FROM hwpx_targets t
           JOIN hwpx_submissions h ON h.id=t.applied AND h.target=t.id
           LEFT JOIN collection_points p ON p.submission=h.id
           WHERE t.id=? ORDER BY p.rowid DESC LIMIT 1""",
        (target,),
    ).fetchone()
    return dict(row) if row else None


def status(db, target):
    review = collection_review.pending(db, target)
    result = dict(current=current(db, target))
    if review:
        result["review"] = review
    return result


def admission(db, doc, room) -> dict | None:
    from .collection_weekly import due_label
    row = db.execute(
        """SELECT t.id,t.name,c.title,c.deadline,c.id AS job FROM hwpx_targets t
           JOIN hwpx_collections c ON c.id=t.collection WHERE t.doc=?""",
        (doc,),
    ).fetchone()
    if row:
        return dict(
            closed=bool(collection_close.receipt(db, row["job"])),
            title=row["title"], name=row["name"], deadline=due_label(db, row["job"], row["deadline"]), room=room, **status(db, row["id"])
        )


def register(
    db,
    target,
    channel,
    request_id,
    saved,
    previous,
    *,
    room=None,
    point=None,
    revision=None,
    submitted=None,
    issues=(),
    override=False,
):
    """Record an immutable source even if the previous application must stay in force."""
    submitted = submitted or now()
    key = uid("S")
    db.execute(
        """INSERT INTO hwpx_submissions
           (id,target,channel,request_id,source,number,submitted,previous,room,point,revision)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (
            key,
            target,
            channel,
            request_id,
            saved["id"],
            saved["number"],
            submitted,
            previous,
            room,
            point,
            revision,
        ),
    )
    if issues:
        collection_review.supersede(db, target)
        collection_review.flag(db, saved["id"], issues, "pending")
        job = db.execute("SELECT collection FROM hwpx_targets WHERE id=?", (target,)).fetchone()[0]
        collection_briefing.sync_workload(db, job)
    else:
        collection_review.apply(db, target, key, previous, override=override)
    from .form_ops import target_event
    target_event(db, "submit", target=target)
    return dict(id=key, time=submitted, number=saved["number"])


class AlreadySubmitted(Exception):
    """The transaction must exit without another write, even on a concurrent replay."""


def receipt(db, target, source, number, point, revision):
    return dict(**status(db, target), source=source, number=number, point=point, revision=revision)


@dataclass(frozen=True)
class Submission:
    data: Send
    target: str
    user: str
    login: str
    job: str

    def inspect(self, store, data):
        return collection_validation.inspect(store, self.job, data)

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
        if not old:
            old = db.execute(
                """SELECT p.submission AS id,p.room,p.point,p.revision,p.source,p.number FROM collection_points p
                   JOIN hwpx_submissions h ON h.id=p.submission
                   WHERE p.target=? AND (p.request_id=? OR (p.room=? AND p.point=?)) LIMIT 1""",
                (self.target, data.requestId, room, data.head),
            ).fetchone()
        review = collection_review.pending(db, self.target)
        if old:
            require(
                old["id"] == (review["id"] if review else row["applied"])
                and old["room"] == room
                and old["point"] == data.head
                and old["revision"] == data.revision,
                409,
            )
            raise AlreadySubmitted(
                receipt(db, self.target, old["source"], old["number"], data.head, data.revision)
            )
        # An incomplete correction changes the review without changing the applied id.
        collection_close.ensure_open(db, self.job)
        require(row["applied"] == data.previous and (review["id"] if review else None) == data.reviewId, 409)

    def record(self, db, saved, issues):
        data = self.data
        # Reusing a submitted original in Onedit adds provenance, not a second application.
        review = collection_review.pending(db, self.target)
        prior = db.execute(
            """SELECT h.id FROM hwpx_submissions h JOIN sources s ON s.id=h.source
               WHERE h.target=? AND (h.source=? OR (s.hash=? AND h.channel IN ('mail','weekly','form') AND h.id IN (?,?)))
               ORDER BY h.rowid DESC LIMIT 1""",
            (self.target, saved["id"], saved["hash"], data.previous, review["id"] if review else None),
        ).fetchone()
        if issues and not data.acknowledge and not prior:
            return dict(
                warning=True,
                issues=issues,
                current=current(db, self.target),
                source=saved["id"],
                number=saved["number"],
                point=data.head,
                revision=data.revision,
            )
        if prior:
            require(prior["id"] == data.previous or (review and review["id"] == prior["id"]), 409)
            if review and not issues and prior["id"] == data.previous:
                collection_review.supersede(db, self.target)
                collection_briefing.sync_workload(db, self.job)
            db.execute(
                """INSERT INTO collection_points(submission,target,request_id,room,point,revision,source,number,submitted)
                   VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    prior["id"],
                    self.target,
                    data.requestId,
                    data.room,
                    data.head,
                    data.revision,
                    saved["id"],
                    saved["number"],
                    now(),
                ),
            )
        else:
            register(
                db,
                self.target,
                "coauthor",
                data.requestId,
                saved,
                data.previous,
                room=data.room,
                point=data.head,
                revision=data.revision,
                issues=issues,
            )
        return receipt(db, self.target, saved["id"], saved["number"], data.head, data.revision)


def authorize(db, data, user, login, team, doc):
    row = db.execute(
        """SELECT t.id,t.applied,t.team,t.doc,t.collection FROM hwpx_targets t
           JOIN team_rooms r ON r.doc=t.doc JOIN team_docs d ON d.id=r.doc AND d.team=t.team
           WHERE r.room=?""",
        (data.room,),
    ).fetchone()
    require(row, 403)
    from .form_links import options,lookup
    require(not options(db,row["collection"]).get("uploadOnly")
            and not lookup(db,"edition."+row["id"]),403)
    if user:
        actor = team_panel.active(db, data.sessionId, user)
        require(
            actor["role"] in team_panel.EDIT
            and actor["login"] == login
            and actor["room"] == data.room
            and row["team"] == team == actor["team"]
            and row["doc"] == doc == actor["doc"],
            403,
        )
        require(
            db.execute(
                "SELECT 1 FROM team_connections WHERE seat=? AND session=? AND credential IS NOT NULL",
                (actor["seat"], login),
            ).fetchone(),
            403,
        )
    else:
        actor = next(
            (
                item
                for key, _, sid, item in guest_edit._sessions(db, data.room)
                if key == row["doc"] and sid == data.sessionId
            ),
            None,
        )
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
    audited_doc = ""
    try:
        with panel.store.db() as db:
            db.execute("BEGIN")
            row = authorize(db, data, user, login, team, doc)
            if not isinstance(data, Send):
                result = status(db, row["id"])
                if collection_close.receipt(db, row["collection"]):
                    return {**result, "closed": True}
                return result
            team, doc = row["team"], row["doc"]
            audited_doc = doc
            pending = Submission(data, row["id"], user, login, row["collection"])
            pending.check(db, team, doc, data.room)
            state = db.execute("SELECT * FROM team_rooms WHERE room=?", (data.room,)).fetchone()
            d = document(db, team, doc)
            sha = source_row(db, doc, state["base"])["hash"]
        return await panel.snapshot(
            team, doc, user or "@guest", d, state, sha, False, login, submission=pending
        )
    except AlreadySubmitted as prior:
        return prior.args[0]
    except Exception as exc:
        from .form_ops import submission_failure
        offline = isinstance(exc, (httpx.HTTPError, OSError, ValueError))
        if audited_doc:
            failure_code = exc.status_code if isinstance(exc, HTTPException) else 503 if offline else 500
            await asyncio.to_thread(submission_failure, panel.store, audited_doc, failure_code)
        if offline:
            raise HTTPException(503, "link_offline") from exc
        raise
