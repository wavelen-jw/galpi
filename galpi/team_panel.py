"""Galpi's account boundary for the optional Onedit live-embed-v1 kit."""

import asyncio
import json
import logging
from pathlib import Path
import re
import secrets
from uuid import uuid4

import httpx
from starlette.exceptions import HTTPException
from starlette.responses import Response

from .backend.store import digest, now, dump
from .onedit.assets import LIVE_KITS
from .onedit.policy import ms
from .team_link import COOKIE, Link
from .team_access import document, end_authority, original, panel_member, require, source_row, verify_original
from .team_versions import save
from .web_access import identify, session_owner

# Keyed by the exact app + runtime inventory. No generic iframe switch.
APP_2100 = LIVE_KITS["2.1.0"]["app"]
KITS = {
    (pin["app"], pin["inventory"]): (pin["sdkManifest"], 3, version)
    for version, pin in LIVE_KITS.items()
}
ROUTE = re.compile(r"/r/([0-9a-f]{36})/shared/(redeem|preview|apply|operation)")
SCHEMA = """
CREATE TABLE IF NOT EXISTS team_live_binding(
 room TEXT PRIMARY KEY, source TEXT NOT NULL, generation INTEGER NOT NULL, edition INTEGER NOT NULL,
 saved TEXT, revision INTEGER, head INTEGER, finishing TEXT);
CREATE TABLE IF NOT EXISTS team_live_approvals(
 operation TEXT PRIMARY KEY, room TEXT, seat TEXT, identity TEXT, sid TEXT, proposal TEXT,
 preview TEXT, source TEXT, generation INTEGER, edition INTEGER, outcome TEXT, revision INTEGER);
CREATE TRIGGER IF NOT EXISTS team_live_cleanup AFTER DELETE ON team_rooms BEGIN
 DELETE FROM team_live_binding WHERE room=old.room;
 DELETE FROM team_live_approvals WHERE room=old.room; END;
CREATE TABLE IF NOT EXISTS team_unconfirmed(
 seat TEXT PRIMARY KEY, edition INTEGER NOT NULL, operation TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS team_drop_unconfirmed AFTER DELETE ON team_seats BEGIN
 DELETE FROM team_unconfirmed WHERE seat=old.id; END;
CREATE TABLE IF NOT EXISTS team_panels(
 seat TEXT PRIMARY KEY, sid TEXT UNIQUE, login TEXT, expires INTEGER, edition INTEGER, generation INTEGER,
 turn TEXT, target TEXT, original TEXT, format TEXT, until INTEGER, proposal TEXT, preview TEXT,
 operation TEXT, approved INTEGER);
CREATE TRIGGER IF NOT EXISTS team_drop_panel AFTER DELETE ON team_seats BEGIN
 DELETE FROM team_panels WHERE seat=old.id; END;
"""
# The second branch is tied to one room. A workspace ACL always takes precedence.
PANEL_GRANTS = """ JOIN (
    SELECT team,account,grant_id,role,NULL AS live_room FROM team_members WHERE joined=1
    UNION ALL
    SELECT doc.team,a.account,a.grant_id,CASE WHEN a.kind='viewer' THEN 'view' ELSE 'edit' END,a.room
    FROM team_room_access a JOIN team_rooms rr ON rr.room=a.room
    JOIN team_docs doc ON doc.id=rr.doc WHERE a.kind IN ('participant','viewer')
    AND NOT EXISTS (SELECT 1 FROM team_members direct WHERE direct.team=doc.team
                    AND direct.account=a.account AND direct.joined=1)
 ) m ON m.grant_id=s.grant_id AND m.team=d.team AND (m.live_room IS NULL OR m.live_room=s.room) """
PANEL = """SELECT p.*,s.room,s.identity,r.owner_key,r.doc,r.base,d.team,m.role,m.account
 FROM team_panels p JOIN team_seats s ON s.id=p.seat
 JOIN team_rooms r ON r.room=s.room JOIN team_docs d ON d.id=r.doc
 """ + PANEL_GRANTS + " WHERE p.expires>? "
EDIT = ("owner", "edit")
# team_panels.approved used to be a boolean. Legacy 1 may already have
# reached Link, so never treat it as evidence that a write was not sent.
WAITING_FOR_APPLY, RELAYED, RETIRED, COMMITTED, REJECTED = 2, 3, 4, 5, 6
log = logging.getLogger(__name__)


def live_text(value, rich=False):
    if not isinstance(value, str) or "\r" in value:
        return False
    if not rich:
        return 0 < len(value) <= 1024 and "\n" not in value
    return (
        len(value) <= 4000
        and value.count("\n") < 64
        and all(line.strip() for line in value.split("\n"))
    )


def preview_key(proposal, rich):
    if not rich:
        return proposal["previewDigest"]
    layout = proposal.get("layout")
    require(isinstance(layout, dict), 409)
    pages = [layout.get(k) for k in ("beforePages", "afterPages")]
    require(all(type(n) is int and n > 0 for n in pages), 409)
    return digest(
        json.dumps([proposal["previewDigest"], *pages, proposal["expiresAt"]]).encode()
    )


def active(db, sid, account):
    # Constant PANEL query; session and account are bound.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    row = db.execute(
        PANEL + "AND p.sid=? AND m.account=?", (ms(), sid, account)
    ).fetchone()
    require(row and identify(db, row["login"]) == account, 403)
    return row


def position(state, room, sha, *, finished=False):
    require(isinstance(state, dict) and state.get("room") == room and state.get("source") == sha, 409)
    require(state.get("closed") is finished, 410)
    if finished:
        require(state.get("reason") == "finished", 410)
    require(
        state.get("hostOnly") is True
        and state.get("lifetime") == "explicit-close-v1"
        and state.get("expiresAt", 0) is None
        and state.get("recoverUntil", 0) is None
        and state.get("recoverable") is False
        and isinstance(state.get("extensions"), list)
        and "explicit-close-v1" in state["extensions"]
        and "refresh-session-v1" in state["extensions"],
        409,
    )
    point = {
        k: state.get(k) for k in ("source", "generation", "edition", "revision", "head")
    }
    require(
        all(type(v) is int and v >= 0 for k, v in point.items() if k != "source"),
        502,
    )
    return point


def identifier(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", value), 422
    )
    return value


class Panel(Link):
    rich = extended = host_open = True

    def __init__(self, site, state, inventory):
        pin = KITS.get((state["pin"]["app"], inventory))
        if not pin or Path("dist/onedit-live.sha256").read_text().strip() != pin[0]:
            raise ValueError("link_panel_kit_mismatch")
        app = state["pin"]["app"]
        if Path("dist/onedit-live.app").read_text().strip() != app:
            raise ValueError("link_panel_app_mismatch")
        if json.loads(Path("dist/onedit.json").read_bytes()).get("version") != pin[2]:
            raise ValueError("link_personal_editor_mismatch")
        self.phase = pin[1]
        super().__init__(site, state["port"], state["token"])
        kit = LIVE_KITS[pin[2]]
        self.shared_core = kit.get("coreCache") == "shared-sha256-v1"
        self.entry_metrics = kit.get("entryMetrics") == "timing-v1"
        self.parallel_redeem = kit.get("transport") == "parallel-redeem-v1"
        self.native_live_https = kit.get("liveHttps") == "batch-v1"
        self.bundle_prefix = f"assets/{app}-"
        self.panel = dict(origin=self.config.editor, phase=self.phase, hostOpen=True,
                          rich=True, extended=True, handoff=True, liveSync=True)
        with self.store.db() as db:
            db.executescript(SCHEMA)

    async def rpc(self, row, method, **data):
        return await self.post(
            "/r/" + row["room"] + "/shared/" + method,
            row["owner_key"],
            json.dumps(data).encode(),
            relay=False,
            **{"Content-Type": "application/json"},
        )

    async def revoke(self, row):
        try:
            await self.rpc(row, "revoke", userId=row["identity"])
        except (httpx.HTTPError, HTTPException, OSError):
            # A failed notification cannot reinstate any Galpi proxy or model access.
            return False
        return True

    async def resolve_receipt(self, row, operation, finalize):
        with self.store.db() as db:
            recorded = db.execute(
                """SELECT * FROM team_live_approvals WHERE room=? AND seat=?
                  AND identity=? AND edition=? AND generation=? AND operation=?""",
                (
                    row["room"],
                    row["seat"],
                    row["identity"],
                    row["edition"],
                    row["generation"],
                    operation,
                ),
            ).fetchone()
            require(recorded, 409)
            if recorded["outcome"]:
                return dict(status=recorded["outcome"], revision=recorded["revision"])
        args = dict(
            userId=row["identity"], operationId=operation, edition=row["edition"]
        )
        result = (await self.rpc(row, "lookup", **args)).json()
        if finalize and result.get("status") == "unknown":
            status = (await self.rpc(row, "status")).json()
            if not self.supports(status, "resolve-approval-v1"):
                return {"status": "unknown"}
            stamp = {
                k: recorded[k] for k in ("room", "source", "generation", "edition")
            }
            require(all(status.get(k) == v for k, v in stamp.items()), 409)
            with self.store.db() as db:
                require(active(db, row["sid"], row["account"])["role"] in EDIT, 403)
            result = (
                await self.rpc(
                    row,
                    "lookup",
                    **stamp,
                    userId=row["identity"],
                    operationId=operation,
                    finalize=True,
                )
            ).json()
        outcome = result.get("status")
        if outcome == "committed":
            require(type(result.get("revision")) is int, 502)
            self.finish_relay(row["seat"], operation, COMMITTED, result["revision"])
        elif outcome == "cancelled" and finalize:
            self.finish_relay(row["seat"], operation, RETIRED)
        else:
            return {"status": "unknown"}
        return result

    async def handoff(self, team, doc, user, login, sid, base):
        require(self.panel.get("handoff"), 409)

        def validate(db):
            row = active(db, sid, user)
            require(row["login"] == login and row["team"] == team and row["doc"] == doc, 403)
            require(document(db, team, doc)["head"] == base, 409)
            return row

        with self.store.db() as db:
            row = validate(db)
            sha = source_row(db, doc, row["base"])["hash"]
        state = position((await self.rpc(row, "status")).json(), row["room"], sha)
        with self.store.db() as db:
            fresh = validate(db)
            require(all(fresh[k] == row[k] for k in ("seat", "role", "room", "base")), 409)
            require(all(fresh[k] == state[k] for k in ("generation", "edition")), 409)
        return dict(room=row["room"], role="editor" if row["role"] in EDIT else "viewer",
                    version=base, original=row["base"] == base, **state)

    async def command(self, team, doc, user, login, action, data):
        try:
            sid = identifier(data["sessionId"])
            if action == "join":
                return await self.join(
                    team, doc, user, login, sid, identifier(data["base"])
                )
            if action == "checkpoint":
                if data.get("handoff") is True:
                    return await self.handoff(team, doc, user, login, sid, identifier(data["base"]))
                # Peers may observe only a completed Galpi save for this admission.
                with self.store.db() as db:
                    row = active(db, sid, user)
                    require(
                        row["login"] == login and row["team"] == team and row["doc"] == doc,
                        403,
                    )
                    saved = db.execute(
                        """SELECT v.source,v.number,b.head AS point,b.revision
                        FROM team_live_binding b JOIN team_versions v
                          ON v.source=b.saved AND v.room=b.room AND v.point=b.head
                        JOIN team_docs d ON d.id=v.doc AND d.head=v.source
                        WHERE d.id=? AND d.team=? AND b.room=? AND b.generation=? AND b.edition=?""",
                        (doc, team, row["room"], row["generation"], row["edition"]),
                    ).fetchone()
                    return dict(saved) if saved else {}
            if self.extended and action in ("reconcile", "lookup", "finalize"):
                with self.store.db() as db:
                    row = active(db, sid, user)
                    require(
                        row["login"] == login
                        and row["team"] == team
                        and row["doc"] == doc
                        and row["role"] in EDIT,
                        403,
                    )
                return await self.resolve_receipt(
                    row, identifier(data["operationId"]), action == "finalize"
                )
            require(action != "finalize", 409)
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = active(db, sid, user)
                require(
                    row["login"] == login and row["team"] == team and row["doc"] == doc,
                    403,
                )
                if action == "leave":
                    # The user may have closed the panel while its blank frame
                    # was loading, before the single-use ticket was redeemed.
                    db.execute(
                        "DELETE FROM team_entries WHERE seat=? AND session=?",
                        (row["seat"], login),
                    )
                    db.execute("DELETE FROM team_panels WHERE sid=?", (sid,))
                    db.execute(
                        "DELETE FROM team_connections WHERE seat=?", (row["seat"],)
                    )
                else:
                    require(self.phase >= 2 and row["role"] in EDIT, 403)
                    if action == "memo-pin":
                        from .onedit.memo_batch import bind
                        from .onedit.policy import ident, sha as memo_sha
                        require(not row["operation"] or row["approved"] in (0, RETIRED, COMMITTED, REJECTED), 409)
                        require(not db.execute("SELECT 1 FROM team_unconfirmed WHERE seat=?", (row["seat"],)).fetchone(), 409)
                        replacement = bind(db, "@account-" + user, sid, data)
                        snap = data["snapshot"]
                        db.execute("""UPDATE team_panels SET turn=?,target=?,original=?,format=?,until=?,
                            preview=NULL,proposal=NULL,operation=NULL,approved=0 WHERE sid=?""",
                            (data["turn"], ident(snap["targetId"]), memo_sha(snap["sourceSha256"]),
                             memo_sha(snap["formatDigest"]), snap["expiresAt"], sid))
                        return {"replacement": replacement}
                    if action == "review":
                        return self.review(db, row, data)
                    require(
                        row["operation"] and row["operation"] == data["operationId"],
                        409,
                    )
                    if action == "reconcile":
                        state = row["approved"]
                        log.warning("Live edit receipt check, relay state=%s", state)
                        if state in (WAITING_FOR_APPLY, RETIRED):
                            # BEGIN IMMEDIATE serializes this with the relay reservation.
                            # Even a late iframe request cannot use this approval.
                            db.execute(
                                """UPDATE team_panels SET approved=?,proposal=NULL,preview=NULL
                                   WHERE sid=?""",
                                (RETIRED, sid),
                            )
                            return {"status": "not_sent"}
                        if state in (COMMITTED, REJECTED):
                            return {
                                "status": "committed"
                                if state == COMMITTED
                                else "rejected"
                            }
                    if action == "approve":
                        require(
                            row["until"] > ms()
                            and not row["approved"]
                            and row["preview"] == data["previewDigest"],
                            409,
                        )
                        self.answer(db, row)
                        if self.extended:
                            sha = source_row(db, doc, row["base"])["hash"]
                            origin = self.bound(db, row["room"], dict(row, source=sha))
                            require(
                                not db.execute(
                                    "SELECT 1 FROM team_unconfirmed WHERE seat=?",
                                    (row["seat"],),
                                ).fetchone(),
                                409,
                            )
                            db.execute(
                                """INSERT INTO team_live_approvals VALUES(?,?,?,?,?,?,?,?,?,?,NULL,NULL)""",
                                (
                                    row["operation"],
                                    row["room"],
                                    row["seat"],
                                    row["identity"],
                                    sid,
                                    row["proposal"],
                                    row["preview"],
                                    origin["source"],
                                    row["generation"],
                                    row["edition"],
                                ),
                            )
                            db.execute(
                                "INSERT INTO team_unconfirmed VALUES(?,?,?)",
                                (row["seat"], row["edition"], row["operation"]),
                            )
                        db.execute(
                            "UPDATE team_panels SET approved=? WHERE sid=?",
                            (WAITING_FOR_APPLY, sid),
                        )
            if action == "leave":
                await self.revoke(row)
                return {}
            args = dict(userId=row["identity"], operationId=row["operation"])
            if action in ("lookup", "reconcile"):
                return (
                    await self.rpc(row, "lookup", **args, edition=row["edition"])
                ).json()
            try:
                approval = (
                    await self.rpc(
                        row,
                        "approve",
                        **args,
                        sessionId=sid,
                        proposalId=row["proposal"],
                        previewDigest=row["preview"],
                    )
                ).json()
            except HTTPException as exc:
                if self.extended and exc.status_code in (409, 410, 422):
                    self.finish_relay(row["seat"], row["operation"], REJECTED)
                raise
            with self.store.db() as db:
                require(active(db, sid, user)["operation"] == row["operation"], 409)
            return approval
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise HTTPException(422, "invalid_panel_request") from None
        except (httpx.HTTPError, OSError):
            raise HTTPException(503, "link_offline") from None

    async def join(self, team, doc, user, login, sid, base):
        with self.store.db() as db:
            access = panel_member(db, team, doc, user)
            edit = access["role"] in EDIT and access["joined"]
        if edit:
            await self.start(team, doc, user, base)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(identify(db, login) == user, 403)
            m = panel_member(db, team, doc, user)
            require(m["grant_id"] == access["grant_id"], 403)
            require(document(db, team, doc)["head"] == base, 409)
            room = db.execute(
                "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
            ).fetchone()
            require(room, 409)
            sha = source_row(db, doc, room["base"])["hash"]
            name = db.execute(
                "SELECT display_name FROM galpi_accounts WHERE workspace=?", (user,)
            ).fetchone()[0]
            from .team_access import member_tag
            suffix = member_tag(db, team, user)
            alias = re.sub(r"[^\w .-]", "", name or "")[:14].strip() or "참여자"
            db.execute(
                "INSERT OR IGNORE INTO team_seats VALUES(?,?,?,?)",
                (
                    secrets.token_hex(18),
                    room["room"],
                    m["grant_id"],
                    secrets.token_hex(24),
                ),
            )
            seat = db.execute(
                "SELECT * FROM team_seats WHERE room=? AND grant_id=?",
                (room["room"], m["grant_id"]),
            ).fetchone()
            require(
                not db.execute(
                    "SELECT 1 FROM team_panels WHERE sid=?", (sid,)
                ).fetchone(),
                409,
            )
        status = (await self.rpc(room, "status")).json()
        state = position(status, room["room"], sha)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                db.execute(
                    "SELECT 1 FROM team_rooms WHERE doc=? AND room=?",
                    (doc, room["room"]),
                ).fetchone(),
                409,
            )
            db.execute(
                "INSERT OR IGNORE INTO team_live_binding(room,source,generation,edition) VALUES(?,?,?,?)",
                (room["room"], sha, state["generation"], state["edition"]),
            )
            checkpoint = self.bound(db, room["room"], state)
        # Recover only an operation receipt. A fresh admission never inherits a proposal.
        last = None
        with self.store.db() as db:
            previous = db.execute(
                "SELECT operation FROM team_unconfirmed WHERE seat=? AND edition=?",
                (seat["id"], state["edition"]),
            ).fetchone()
        if previous and m["role"] in EDIT:
            last = "unknown"
            try:
                lookup = await self.rpc(
                    room,
                    "lookup",
                    userId=seat["identity"],
                    operationId=previous[0],
                    edition=state["edition"],
                )
                if lookup.json().get("status") == "committed" and (
                    not self.extended or type(lookup.json().get("revision")) is int
                ):
                    last = "committed"
                    self.finish_relay(
                        seat["id"],
                        previous[0],
                        COMMITTED,
                        lookup.json().get("revision"),
                    )
            except (httpx.HTTPError, HTTPException, ValueError, OSError):
                pass
        role = "editor" if m["role"] in EDIT else "viewer"
        proof = (
            await self.rpc(
                room,
                "admit",
                userId=seat["identity"],
                documentId=doc,
                alias=alias[:10] + "-" + suffix,
                role=role,
                origin=self.config.host,
                sessionId=sid,
                source=sha,
                generation=state["generation"],
                edition=state["edition"],
                expiresAt=ms() + 3600000,
                **({"draftVersion": base} if "draft-version-v1" in status.get("extensions", []) else {}),
            )
        ).json()
        ticket = secrets.token_urlsafe(32)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                identify(db, login) == user
                and panel_member(db, team, doc, user)["grant_id"] == m["grant_id"]
                and db.execute(
                    "SELECT 1 FROM team_seats WHERE id=?", (seat["id"],)
                ).fetchone(),
                403,
            )
            if m["role"] in ("owner", "edit"):
                db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",
                           ("galpi.edit."+m["grant_id"]+"."+doc, str(ms())))
            db.execute(
                "DELETE FROM team_entries WHERE expires<=? OR seat=?",
                (now(), seat["id"]),
            )
            db.execute("DELETE FROM team_connections WHERE seat=?", (seat["id"],))
            db.execute(
                "DELETE FROM team_panels WHERE seat=? OR expires<=?", (seat["id"], ms())
            )
            db.execute(
                "INSERT INTO team_panels(seat,sid,login,expires,edition,generation) VALUES(?,?,?,?,?,?)",
                (
                    seat["id"],
                    sid,
                    login,
                    proof["expiresAt"],
                    state["edition"],
                    state["generation"],
                ),
            )
            db.execute(
                "INSERT INTO team_entries VALUES(?,?,?,?)",
                (
                    digest(ticket.encode()),
                    seat["id"],
                    login,
                    min(now() + 60, proof["joinUntil"] // 1000),
                ),
            )
            from .collection_submit import admission
            collection = admission(db, doc, room["room"]) if role == "editor" else None
        self.remember_entry(sid)
        return dict(
            **({"collection": collection} if collection else {}),
            canCopySaved=bool(m["joined"] and role=="editor" and not collection),
            previousApply=last,
            previousOperation=previous[0]
            if self.extended and previous and last == "unknown"
            else None,
            canFinalize=self.supports(status, "resolve-approval-v1"),
            savedPoint=checkpoint["head"] if checkpoint["saved"] == base else None,
            savedRevision=checkpoint["revision"]
            if checkpoint["saved"] == base
            else None,
            ticket=ticket,
            role=role,
            room=room["room"],
            generation=room["reservation"],
            sessionProof=proof["sessionProof"],
            **{"edition": state["edition"], "linkGeneration": state["generation"]},
        )

    def finish_relay(self, seat, operation, state, revision=None):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.extended:
                outcome = {
                    RETIRED: "cancelled",
                    COMMITTED: "committed",
                    REJECTED: "rejected",
                }[state]
                db.execute(
                    """UPDATE team_live_approvals SET outcome=?,revision=?
                    WHERE seat=? AND operation=? AND outcome IS NULL""",
                    (outcome, revision, seat, operation),
                )
            db.execute(
                """UPDATE team_panels SET approved=?
                   WHERE seat=? AND operation=? AND approved IN (?,?)""",
                (state, seat, operation, RELAYED, WAITING_FOR_APPLY),
            )
            db.execute(
                "DELETE FROM team_unconfirmed WHERE seat=? AND operation=?",
                (seat, operation),
            )

    @staticmethod
    def bound(db, room, point):
        row = db.execute(
            "SELECT * FROM team_live_binding WHERE room=?", (room,)
        ).fetchone()
        require(
            row
            and all(row[k] == point[k] for k in ("source", "generation", "edition")),
            409,
        )
        return row

    def supports(self, status, name):
        return (
            self.extended
            and isinstance(status.get("extensions"), list)
            and name in status["extensions"]
        )

    async def snapshot(self, team, doc, user, d, state, sha, end, session, *, submission=None, keep_link=False, expected_stamp=""):
        room = state["room"]
        status = (await self.rpc(state, "status")).json()
        # A successful finish can lose its HTTP response. Only an explicit
        # retry with the exact verified checkpoint can retire that reservation.
        finished = end and status.get("closed") is True
        point = position(status, room, sha, finished=finished)
        head = point["head"]
        if keep_link:
            require(end and expected_stamp==digest(dump([room,point]).encode()),409)
        if submission:
            require(not end and submission.matches(point), 409)

        def check(db, expected):
            if submission:
                submission.check(db, team, doc, room)
            elif identify(db, session) != user:
                raise HTTPException(403)
            elif end:
                end_authority(db, team, doc, user)
            else:
                panel_member(db, team, doc, user, EDIT)
            require(
                document(db, team, doc)["head"] == expected
                and db.execute(
                    "SELECT 1 FROM team_rooms WHERE doc=? AND room=? AND reservation=?",
                    (doc, room, state["reservation"]),
                ).fetchone(),
                409,
            )
            return self.bound(db, room, point)

        with self.store.db() as db:
            # A concurrent submission can save this point between admission and
            # the live status reply. Accept only that exact point as the new head.
            db.execute("BEGIN")
            stored = db.execute(
                "SELECT source FROM team_versions WHERE room=? AND point=? AND doc=?",
                (room, head, doc),
            ).fetchone()
            binding = check(db, stored[0] if submission and stored else d["head"])
            if binding and binding["revision"] is not None:
                require(point["revision"] >= binding["revision"], 409)
            if finished:
                require(
                    binding["saved"] == d["head"] and binding["head"] == head
                    and binding["revision"] == point["revision"]
                    and (stored[0] == d["head"] if stored else head == 0 and d["head"] == state["base"]),
                    409,
                )
        stamp = {"room": room, **point}
        sid = stored[0] if stored else d["head"]
        exported = None
        if head and not stored:
            copy = await self.rpc(state, "export", **stamp)
            exported = digest(copy.content)
            expected = {"room": room, "original": 1, **point}
            require(
                all(copy.headers.get("x-" + k) == str(v) for k, v in expected.items())
                and copy.headers.get("content-type", "").split(";")[0]
                == "application/octet-stream"
                and copy.headers.get("content-length") == str(len(copy.content))
                and copy.headers.get("x-sha") == exported,
                502,
            )
            sid = (
                await asyncio.to_thread(
                    save,
                    self.store,
                    user,
                    team,
                    d["name"],
                    copy.content,
                    doc,
                    d["head"],
                    room=room,
                    point=head,
                    login=session,
                    submission=submission,
                )
            )["source"]
            del copy
        with self.store.db() as db:
            # Read the applied submission and any duplicate receipt at one snapshot.
            # Recheck the current grants and version under the final write lock below.
            db.execute("BEGIN")
            check(db, sid)
            saved = source_row(db, doc, sid)
            require(not exported or saved["hash"] == exported, 409)
        if submission:
            raw = await asyncio.to_thread(original, self.store, saved)
            issues = await asyncio.to_thread(submission.inspect, self.store, raw)
            del raw
        else:
            await asyncio.to_thread(verify_original, self.store, saved)
            issues = []
        if submission or (end and not finished):
            fresh = (await self.rpc(state, "status")).json()
            require(position(fresh, room, sha) == point, 409)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            check(db, sid)
            db.execute(
                "UPDATE team_live_binding SET saved=?,head=?,revision=?,finishing=NULL WHERE room=?",
                (sid, head, point["revision"], room),
            )
            if submission:
                return submission.record(db, saved, issues)
        if end:
            if not finished:
                try:
                    result = (await self.rpc(state, "finish", **stamp)).json()
                    require(result.get("closed") is True, 409)
                except (httpx.HTTPError, OSError, HTTPException, ValueError) as exc:
                    if isinstance(exc, HTTPException) and exc.status_code < 500:
                        raise
                    fresh = (await self.rpc(state, "status")).json()
                    if fresh.get("closed") is not True:
                        raise
                    require(position(fresh, room, sha, finished=True) == point, 409)
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                check(db, sid)
                invite = None
                if keep_link:
                    invite = db.execute("SELECT value FROM settings WHERE name=?", ("galpi.guest."+doc,)).fetchone()
                db.execute("DELETE FROM team_rooms WHERE doc=? AND room=?", (doc, room))
                if invite:
                    record = json.loads(invite[0])
                    record["sessions"] = {}
                    if "viewer" in record:
                        record["viewer"]["sessions"] = {}
                    db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                               ("galpi.guest."+doc,json.dumps(record)))
        return dict(
            source=sid, number=saved["number"], point=head, revision=point["revision"]
        )

    async def refresh_session(self, grant, *, guest):
        """Renew one live socket, without extending its login, invitation or AI proofs."""
        from . import guest_edit

        room, sid = grant["room"], grant["sid"]
        with self.store.db() as db:
            host = db.execute("SELECT * FROM team_rooms WHERE room=?", (room,)).fetchone()
            require(host, 403)
            doc = host["doc"]
            sha = source_row(db, doc, host["base"])["hash"]
        status = (await self.rpc(host, "status")).json()
        if not self.supports(status, "refresh-session-v1"):
            return
        point = position(status, room, sha)

        def validate(db):
            self.bound(db, room, point)
            if guest:
                entry = next(
                    ((rec, item) for key, rec, ident, item in guest_edit._sessions(db, room)
                     if key == doc and ident == sid), None,
                )
                if entry is None:
                    raise HTTPException(403)
                record, participant = entry
                require(
                    participant.get("browser") == grant["seat"]
                    and participant.get("ticket") == grant["credential"]
                    and participant["until"] == grant["expires"], 403,
                )
                require(participant.get("identity"), 403)
                limit = record["expires"]
                role = "viewer" if participant.get("viewer") else "editor"
            else:
                participant = active(db, sid, grant["account"])
                member = panel_member(db, participant["team"], doc, grant["account"],
                                      (participant["role"],))
                require(
                    participant["doc"] == doc and participant["room"] == room
                    and participant["login"] == grant["session"]
                    and participant["seat"] == grant["seat"]
                    and participant["expires"] == grant["expires"]
                    and db.execute(
                        """SELECT 1 FROM team_connections c JOIN team_seats s ON s.id=c.seat
                        WHERE c.seat=? AND c.browser=? AND c.session=? AND c.credential=?
                        AND s.grant_id=?""",
                        (grant["seat"], grant["browser"], grant["session"],
                         grant["credential"], member["grant_id"]),
                    ).fetchone(), 403,
                )
                login = db.execute("SELECT value FROM settings WHERE name=?",
                                   (grant["session"],)).fetchone()
                require(login and session_owner(login[0]) == grant["account"], 403)
                limit = int(login[0].partition(":")[2])
                record = None
                role = "editor" if participant["role"] in EDIT else "viewer"
            require(all(participant[k] == point[k] for k in ("edition", "generation")), 409)
            return participant["identity"], role, limit, record

        with self.store.db() as db:
            admission = validate(db)
        if admission is None:
            return
        identity, role, limit, _ = admission
        target = ms() + 3600000
        if limit is not None:
            target = min(target, limit * 1000)
        if target <= grant["expires"]:
            return
        result = (await self.rpc(
            host, "refresh", room=room, documentId=doc, userId=identity, sessionId=sid,
            role=role, origin=self.config.host, source=sha, generation=point["generation"],
            edition=point["edition"], expiresAt=target,
        )).json()
        until = result.get("expiresAt") if isinstance(result, dict) else None
        require(type(until) is int and grant["expires"] <= until <= target, 502)
        if until == grant["expires"]:
            return
        # Re-read under the write lock. Replacing a link, ending a room or
        # changing membership while the RPC was in flight must win the race.
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = validate(db)
            if current is None or current[:3] != admission[:3]:
                raise HTTPException(403)
            record = current[3]
            if record is not None:
                record["sessions"][sid].update(until=until, expiry=until)
                guest_edit.write(db, doc, record)
            else:
                db.execute("UPDATE team_panels SET expires=? WHERE seat=? AND sid=?",
                           (until, grant["seat"], sid))

    def access(self, req, room):
        return self.access_for_browser(digest(req.cookies.get(COOKIE, "").encode()), room)

    def access_for_browser(self, browser, room):
        with self.store.db() as db:
            row = db.execute(
                """SELECT c.*,p.sid,p.expires,r.doc,m.role,m.account,login.value AS login_value
                   FROM team_connections c JOIN team_panels p
                     ON c.seat=p.seat AND c.session=p.login
                   JOIN settings login ON login.name=c.session
                   JOIN team_seats s ON s.id=p.seat
                   JOIN team_rooms r ON r.room=s.room
                   JOIN team_docs d ON d.id=r.doc
                   """ + PANEL_GRANTS + " WHERE c.browser=? AND s.room=? AND p.expires>?",
                (browser, room, ms()),
            ).fetchone()
            # One snapshot of membership, grant and login per frame. Never
            # reuse a decision across frames or retain the stored login value.
            require(row, 403)
            grant = dict(row, room=room)
            require(session_owner(grant.pop("login_value")) == grant["account"], 403)
            return grant

    async def http(self, req):
        path = req.url.path
        if path == "/link/open" or path == "/api/feature-usage":
            return await super().http(req)
        if path.startswith("/ai/live/") and req.method == "GET":
            key = path[len("/ai/live/") :]
            require((key or not req.url.query) and key != "index.html")
            return await self.asset(key or "index.html", panel=not key, request_headers=req.headers)
        match = ROUTE.fullmatch(path)
        if not match or req.method != "POST":
            raise HTTPException(404)
        room, method = match.groups()
        require(
            req.headers.get("origin") == self.config.editor
            and req.headers.get("x-onedit-room") == "1",
            403,
        )
        token = req.headers.get("authorization", "")
        require(token.startswith("Bearer ") and len(token) < 512, 403)
        length = int(req.headers.get("content-length", "-1"))
        require(0 < length <= 131072, 413)
        payload = await req.body()
        require(len(payload) == length, 400)
        data = json.loads(payload)
        require(isinstance(data, dict), 400)
        if method == "redeem":
            req.scope["galpi.redeem_trace"] = self.entry_trace(data.get("sessionId"))
        if method == "redeem" and str(data.get("sessionId", "")).startswith("guest-"):
            from .guest_edit import redeem
            return await redeem(self, room, path, token[7:], data, payload)
        grant = self.access(req, room)
        if method != "redeem":
            require(self.phase >= 2 and grant["role"] in EDIT, 403)
            require(grant["credential"] == digest(token[7:].encode()), 403)
        if method == "redeem":
            require(
                data.get("sessionId") == grant["sid"]
                and data.get("origin") == self.config.host
                and not grant["credential"],
                403,
            )
        if method in ("preview", "apply"):
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = active(db, grant["sid"], identify(db, grant["session"]))
                if method == "apply":
                    require(
                        row["approved"] == WAITING_FOR_APPLY
                        and row["operation"] == data.get("operationId")
                        and row["proposal"] == data.get("proposalId")
                        and row["until"] > ms(),
                        409,
                    )
                    self.answer(db, row)
                    db.execute(
                        "UPDATE team_panels SET approved=? WHERE sid=?",
                        (RELAYED, grant["sid"]),
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO team_unconfirmed VALUES(?,?,?)",
                        (row["seat"], row["edition"], row["operation"]),
                    )
                elif "discard" not in data:
                    require(
                        row["turn"]
                        and (not row["operation"] or row["approved"] == RETIRED)
                        and row["until"] > ms()
                        and isinstance(data.get("before"), str)
                        and digest(data["before"].encode()) == row["original"]
                        and data.get("after") == self.answer(db, row)
                        and data["after"] != data["before"]
                        and data["before"].count("\n") == data["after"].count("\n"),
                        409,
                    )
        try:
            response = await self.post(
                path,
                token[7:],
                payload,
                relay=True,
                **{"Content-Type": req.headers.get("content-type", "application/json")},
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # No connection, hence no write. A read/write timeout is ambiguous.
            if method == "apply" and not self.extended:
                self.finish_relay(row["seat"], row["operation"], RETIRED)
            raise
        if method == "apply":
            if response.is_success:
                receipt = response.json()
                if isinstance(receipt, dict) and receipt.get("status") == "committed":
                    if not self.extended or type(receipt.get("revision")) is int:
                        self.finish_relay(
                            row["seat"],
                            row["operation"],
                            COMMITTED,
                            receipt.get("revision"),
                        )
            elif response.status_code in (400, 403, 409, 410, 422):
                self.finish_relay(row["seat"], row["operation"], REJECTED)
        require(self.access(req, room)["sid"] == grant["sid"], 403)
        if self.extended and response.is_success and method == "operation":
            receipt = response.json()
            if (
                receipt.get("status") == "committed"
                and type(receipt.get("revision")) is int
            ):
                with self.store.db() as db:
                    row = active(db, grant["sid"], identify(db, grant["session"]))
                    pending = db.execute(
                        "SELECT operation FROM team_unconfirmed WHERE seat=? AND edition=?",
                        (row["seat"], row["edition"]),
                    ).fetchone()
                if pending and pending["operation"] == data.get("operationId"):
                    self.finish_relay(
                        row["seat"],
                        pending["operation"],
                        COMMITTED,
                        receipt["revision"],
                    )
        if response.is_success and method == "preview":
            with self.store.db() as db:
                if "discard" in data:
                    db.execute(
                        "UPDATE team_panels SET preview=NULL,approved=0 WHERE sid=? AND proposal=?",
                        (grant["sid"], data["discard"]),
                    )
                else:
                    # Match the authenticated editor's receipt, not just the later host POST.
                    require(
                        db.execute(
                            """UPDATE team_panels SET proposal=?,preview=?,operation=NULL,approved=0
                           WHERE sid=? AND turn=? AND operation IS ? AND approved IS ?""",
                            (
                                data["proposalId"],
                                preview_key(data, self.rich),
                                grant["sid"],
                                row["turn"],
                                row["operation"],
                                row["approved"],
                            ),
                        ).rowcount,
                        409,
                    )
        if response.is_success and method == "redeem":
            h = response.headers
            require(
                h.get("x-ticket")
                and h.get("x-document") == grant["doc"]
                and h.get("x-role") == ("editor" if grant["role"] in EDIT else "viewer")
                and digest(response.content) == h.get("x-sha")
                and len(response.content) == int(h.get("content-length", "-1")),
                502,
            )
            with self.store.db() as db:
                require(
                    db.execute(
                        """UPDATE team_connections SET credential=?
                             WHERE browser=? AND seat=? AND credential IS NULL AND
                             EXISTS(SELECT 1 FROM team_panels WHERE seat=? AND sid=?)""",
                        (
                            digest(h["x-ticket"].encode()),
                            grant["browser"],
                            grant["seat"],
                            grant["seat"],
                            grant["sid"],
                        ),
                    ).rowcount,
                    403,
                )
        headers = {
            k: v
            for k, v in response.headers.items()
            if k == "content-type" or k.startswith("x-")
        }
        return Response(
            response.content, status_code=response.status_code, headers=headers
        )

    def for_model(self, db, owner, cid, rid, data):
        # Only a deliberately submitted selection enters the existing private edit flow.
        from .onedit.policy import ident, sha

        user = owner.removeprefix("@account-")
        sid = identifier(data.get("panel"))
        row = active(db, sid, user)
        require(
            self.phase >= 2
            and row["role"] in EDIT
            and data.get("transfer") is True
            and row["login"] == getattr(owner, "panel_login", None),
            403,
        )
        snap, text, context = (
            data.get("snapshot"),
            data.get("text"),
            data.get("adjacent", {}),
        )
        require(
            isinstance(snap, dict)
            and live_text(text, self.rich)
            and isinstance(context, dict)
            and set(context) <= {"before", "after"}
            and all(type(v) is str and len(v) <= 80 for v in context.values()),
            422,
        )
        require(
            type(snap.get("expiresAt")) is int
            and ms() < snap["expiresAt"] <= ms() + 300000
            and digest(text.encode()) == snap.get("sourceSha256"),
            409,
        )
        if data.get("mode") == "ask":
            # Read-only questions cannot bind an answer to an approval or replace a pending edit.
            def check_question(current):
                pin = active(current, sid, user)
                require(pin["role"] in EDIT and pin["login"] == row["login"]
                        and ms() < snap["expiresAt"], 409)

            return dict(
                mode="ask",
                data=dict(state="working_copy", selection=text, read_only_context=context),
                _check_selection=check_question,
            )

        db.execute(
            """UPDATE team_panels SET turn=?,target=?,original=?,format=?,until=?,
               preview=NULL,proposal=NULL,operation=NULL,approved=0 WHERE sid=?""",
            (
                rid,
                ident(snap.get("targetId")),
                sha(snap.get("sourceSha256")),
                sha(snap.get("formatDigest")),
                snap["expiresAt"],
                sid,
            ),
        )

        def check_selection(current):
            pin = active(current, sid, user)
            require(
                pin["turn"] == rid and pin["until"] > ms() and pin["role"] in EDIT, 409
            )

        return dict(
            mode="edit",
            _autoSelection=data.get("autoSelection") is True,
            data=dict(state="working_copy", selection=text, read_only_context=context),
            _check_selection=check_selection,
        )

    def answer(self, db, row):
        result = db.execute(
            """SELECT t.answer,t.receipts FROM turns t JOIN active_chats c ON c.head=t.id AND c.owner=t.owner
                   WHERE t.owner=? AND t.status='completed' AND t.id=? AND NOT EXISTS
                   (SELECT 1 FROM withheld w WHERE w.owner=t.owner AND w.turn=t.id)""",
            ("@account-" + row["account"], row["turn"]),
        ).fetchone()
        from .onedit.memo_batch import proposal
        require(result, 409)
        require(not any(r.get("documentMode") == "ask" and not r.get("memoReview")
                        for r in json.loads(result["receipts"] or "[]")), 409)
        answer = proposal(result["answer"], result["receipts"], row["original"])
        require(live_text(answer, self.rich) and answer.strip(), 409)
        return answer

    def review(self, db, row, data):
        from .onedit.policy import ident, sha

        p = data["proposal"]
        require(
            row["turn"] == data["turn"]
            and row["until"] > ms()
            and not row["operation"]
            and p["proposalId"] == row["proposal"]
            and preview_key(p, self.rich) == row["preview"]
            and p["targetId"] == row["target"]
            and p["formatDigest"] == row["format"]
            and p["sourceSha256"] == row["original"]
            and type(p["before"]) is str
            and digest(p["before"].encode()) == row["original"]
            and p["after"] == self.answer(db, row)
            and type(p["expiresAt"]) is int
            and p["expiresAt"] > ms(),
            409,
        )
        op = str(uuid4())
        db.execute(
            """UPDATE team_panels SET proposal=?,preview=?,operation=?,until=min(until,?) WHERE sid=?""",
            (
                ident(p["proposalId"]),
                sha(p["previewDigest"]),
                op,
                p["expiresAt"],
                row["sid"],
            ),
        )
        return {"operationId": op}
