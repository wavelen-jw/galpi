"""Galpi's account boundary for the optional Onedit live-embed-v1 kit."""

import asyncio
import json
from pathlib import Path
import re
import secrets
from uuid import uuid4

import httpx
from starlette.exceptions import HTTPException
from starlette.responses import Response

from .backend.store import digest, now
from .onedit.policy import ms
from .team_link import COOKIE, Link
from .teams import document, member, require, save, source_row
from .web_access import identify

# Keyed by the exact app + runtime inventory. No generic iframe switch.
RICH_APP = "07f286e93baa8fdd7d054dfb26e28f7d0866b66c35303184e11a8fa6d0e5e231"
KITS: dict[tuple[str, str], tuple[str, int]] = {
    (
        RICH_APP,
        "3b1f426cdf6bdd2abaa1cfe6eb169e3279fd518f56b9d571b3caef00d301e0fd",
    ): ("d8e9a12bf0262b6fd221a941329d4c0037350d8c9b451f31552893bad208f2a0", 3),
    (
        "915c567d9a22286d173df5ed25952c7a885e7261fb081155b11173a3aae914b3",
        "f34f337abefe46f4ca5fb26604dd7874b93cd0bb0838547f3bdc75ad6987f04e",
    ): ("d8e9a12bf0262b6fd221a941329d4c0037350d8c9b451f31552893bad208f2a0", 3),
    (
        "a1b22f39019847ede12830d64e9e3b328621738504ae3744a191a462cd98f5aa",
        "ed669a0bde040cdd3ddf6ac8e43b5269163ecad5cb88478731c5749a94b17963",
    ): ("d8e9a12bf0262b6fd221a941329d4c0037350d8c9b451f31552893bad208f2a0", 1),
}
ROUTE = re.compile(r"/r/([0-9a-f]{36})/shared/(redeem|preview|apply|operation)")
SCHEMA = """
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
PANEL = """SELECT p.*,s.room,s.identity,r.owner_key,r.doc,d.team,m.role,m.account
 FROM team_panels p JOIN team_seats s ON s.id=p.seat
 JOIN team_rooms r ON r.room=s.room JOIN team_docs d ON d.id=r.doc
 JOIN team_members m ON m.grant_id=s.grant_id AND m.team=d.team
 WHERE m.joined=1 AND p.expires>? """
EDIT = ("owner", "edit")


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
    row = db.execute(
        PANEL + "AND p.sid=? AND m.account=?", (ms(), sid, account)
    ).fetchone()
    require(row and identify(db, row["login"]) == account, 403)
    return row


def position(state, room, sha):
    require(
        state["room"] == room and state["source"] == sha and not state["closed"], 409
    )
    point = {
        k: state[k] for k in ("source", "generation", "edition", "revision", "head")
    }
    require(
        all(type(point[k]) is int and point[k] >= 0 for k in point if k != "source"),
        502,
    )
    return point


def identifier(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,96}", value), 422
    )
    return value


class Panel(Link):
    embedded = True

    def __init__(self, site, state, inventory):
        pin = KITS.get((state["pin"]["app"], inventory))
        if not pin or Path("dist/onedit-live.sha256").read_text().strip() != pin[0]:
            raise ValueError("link_panel_kit_mismatch")
        self.rich = state["pin"]["app"] == RICH_APP
        app_stamp = Path("dist/onedit-live.app")
        if (self.rich or app_stamp.exists()) and app_stamp.read_text().strip() != state[
            "pin"
        ]["app"]:
            raise ValueError("link_panel_app_mismatch")
        self.phase = pin[1]
        super().__init__(site, state["port"], state["token"])
        self.panel = {
            "origin": self.config.editor,
            "phase": self.phase,
            "rich": self.rich,
        }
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

    async def command(self, team, doc, user, login, action, data):
        try:
            sid = identifier(data["sessionId"])
            if action == "join":
                return await self.join(
                    team, doc, user, login, sid, identifier(data["base"])
                )
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                row = active(db, sid, user)
                require(
                    row["login"] == login and row["team"] == team and row["doc"] == doc,
                    403,
                )
                if action == "leave":
                    db.execute("DELETE FROM team_panels WHERE sid=?", (sid,))
                    db.execute(
                        "DELETE FROM team_connections WHERE seat=?", (row["seat"],)
                    )
                else:
                    require(self.phase >= 2 and row["role"] in EDIT, 403)
                    if action == "review":
                        return self.review(db, row, data)
                    require(
                        row["operation"] and row["operation"] == data["operationId"],
                        409,
                    )
                    if action == "approve":
                        require(
                            row["until"] > ms()
                            and not row["approved"]
                            and row["preview"] == data["previewDigest"],
                            409,
                        )
                        self.answer(db, row)
                        db.execute(
                            "UPDATE team_panels SET approved=1 WHERE sid=?", (sid,)
                        )
            if action == "leave":
                await self.revoke(row)
                return {}
            args = dict(userId=row["identity"], operationId=row["operation"])
            if action == "lookup":
                return (
                    await self.rpc(row, "lookup", **args, edition=row["edition"])
                ).json()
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
            with self.store.db() as db:
                require(active(db, sid, user)["operation"] == row["operation"], 409)
            return approval
        except (KeyError, TypeError, ValueError, UnicodeError):
            raise HTTPException(422, "invalid_panel_request") from None
        except (httpx.HTTPError, OSError):
            raise HTTPException(503, "link_offline") from None

    async def join(self, team, doc, user, login, sid, base):
        with self.store.db() as db:
            edit = member(db, team, user)["role"] in EDIT
        if edit:
            await self.start(team, doc, user, base)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(identify(db, login) == user, 403)
            m = member(db, team, user)
            require(document(db, team, doc)["head"] == base, 409)
            room = db.execute(
                "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
            ).fetchone()
            require(room, 409)
            sha = source_row(db, doc, room["base"])["hash"]
            name = db.execute(
                "SELECT display_name FROM galpi_accounts WHERE workspace=?", (user,)
            ).fetchone()[0]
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
        state = position((await self.rpc(room, "status")).json(), room["room"], sha)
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
                if lookup.json().get("status") == "committed":
                    last = "committed"
                    self.confirmed(seat["id"], previous[0])
            except (httpx.HTTPError, HTTPException, ValueError, OSError):
                pass
        role = "editor" if m["role"] in EDIT else "viewer"
        proof = (
            await self.rpc(
                room,
                "admit",
                userId=seat["identity"],
                documentId=doc,
                alias=alias,
                role=role,
                origin=self.config.host,
                sessionId=sid,
                source=sha,
                generation=state["generation"],
                edition=state["edition"],
                expiresAt=ms() + 3600000,
            )
        ).json()
        ticket = secrets.token_urlsafe(32)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            require(
                identify(db, login) == user
                and member(db, team, user)["grant_id"] == m["grant_id"]
                and db.execute(
                    "SELECT 1 FROM team_seats WHERE id=?", (seat["id"],)
                ).fetchone(),
                403,
            )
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
        return dict(
            previousApply=last,
            ticket=ticket,
            role=role,
            room=room["room"],
            generation=room["reservation"],
            sessionProof=proof["sessionProof"],
            **{"edition": state["edition"], "linkGeneration": state["generation"]},
        )

    def confirmed(self, seat, operation):
        with self.store.db() as db:
            db.execute(
                "DELETE FROM team_unconfirmed WHERE seat=? AND operation=?",
                (seat, operation),
            )

    async def operation(self, team, doc, user, base, action, session, generation):
        require(action != "join" and self.phase >= 3, 409)
        return await super().operation(
            team, doc, user, base, action, session, generation
        )

    async def snapshot(self, team, doc, user, d, state, sha, end, session):
        room = state["room"]
        point = position((await self.rpc(state, "status")).json(), room, sha)
        head = point["head"]
        with self.store.db() as db:
            require(identify(db, session) == user, 403)
            member(db, team, user, ("owner",) if end else EDIT)
            stored = db.execute(
                "SELECT source FROM team_versions WHERE room=? AND point=?",
                (room, head),
            ).fetchone()
        sid = stored[0] if stored else d["head"]
        if head and not stored:
            copy = await self.rpc(state, "export", **point)
            expected = {"room": room, "original": 1, **point}
            require(
                all(copy.headers.get("x-" + k) == str(v) for k, v in expected.items())
                and copy.headers.get("content-type", "").split(";")[0]
                == "application/octet-stream"
                and copy.headers.get("content-length") == str(len(copy.content))
                and copy.headers.get("x-sha") == digest(copy.content),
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
                )
            )["source"]
        with self.store.db() as db:
            require(identify(db, session) == user, 403)
            member(db, team, user, ("owner",) if end else EDIT)
            require(document(db, team, doc)["head"] == sid, 409)
            number = source_row(db, doc, sid)["number"]
        if end:
            require(
                (await self.rpc(state, "finish", **point)).json()["closed"] is True, 409
            )
            with self.store.db() as db:
                db.execute("DELETE FROM team_rooms WHERE doc=? AND room=?", (doc, room))
        return dict(source=sid, number=number, point=head)

    def access(self, req, room):
        browser = digest(req.cookies.get(COOKIE, "").encode())
        with self.store.db() as db:
            row = db.execute(
                """SELECT c.*,p.sid FROM team_connections c JOIN team_panels p
                      ON c.seat=p.seat AND c.session=p.login JOIN team_seats s ON s.id=p.seat
                      WHERE c.browser=? AND s.room=? AND p.expires>?""",
                (browser, room, ms()),
            ).fetchone()
            require(row, 403)
            actor = identify(db, row["session"])
            require(actor, 403)
            info = active(db, row["sid"], actor)
            return dict(row, room=room, role=info["role"], doc=info["doc"])

    async def http(self, req):
        path = req.url.path
        if path == "/link/open" or path == "/api/feature-usage":
            return await super().http(req)
        if path.startswith("/ai/live/") and req.method == "GET":
            key = path[len("/ai/live/") :]
            require((key or not req.url.query) and key != "index.html")
            return await self.asset(key or "index.html", panel=not key)
        match = ROUTE.fullmatch(path)
        if not match or req.method != "POST":
            raise HTTPException(404)
        room, method = match.groups()
        require(
            req.headers.get("origin") == self.config.editor
            and req.headers.get("x-onedit-room") == "1",
            403,
        )
        grant = self.access(req, room)
        require(method == "redeem" or self.phase >= 2 and grant["role"] in EDIT, 403)
        token = req.headers.get("authorization", "")
        require(token.startswith("Bearer ") and len(token) < 512, 403)
        if method != "redeem":
            require(grant["credential"] == digest(token[7:].encode()), 403)
        length = int(req.headers.get("content-length", "-1"))
        require(0 < length <= 131072, 413)
        payload = await req.body()
        require(len(payload) == length, 400)
        data = json.loads(payload)
        require(isinstance(data, dict), 400)
        if method == "redeem":
            require(
                data.get("sessionId") == grant["sid"]
                and data.get("origin") == self.config.host
                and not grant["credential"],
                403,
            )
        if method in ("preview", "apply"):
            with self.store.db() as db:
                row = active(db, grant["sid"], identify(db, grant["session"]))
                if method == "apply":
                    require(
                        row["approved"]
                        and row["operation"] == data.get("operationId")
                        and row["proposal"] == data.get("proposalId")
                        and row["until"] > ms(),
                        409,
                    )
                    self.answer(db, row)
                    db.execute(
                        "INSERT OR REPLACE INTO team_unconfirmed VALUES(?,?,?)",
                        (row["seat"], row["edition"], row["operation"]),
                    )
                elif "discard" not in data:
                    require(
                        row["turn"]
                        and not row["operation"]
                        and row["until"] > ms()
                        and isinstance(data.get("before"), str)
                        and digest(data["before"].encode()) == row["original"]
                        and data.get("after") == self.answer(db, row)
                        and data["after"] != data["before"]
                        and data["before"].count("\n") == data["after"].count("\n"),
                        409,
                    )
        response = await self.post(
            path,
            token[7:],
            payload,
            relay=True,
            **{"Content-Type": req.headers.get("content-type", "application/json")},
        )
        require(self.access(req, room)["sid"] == grant["sid"], 403)
        if method == "apply" and (response.is_success or response.status_code == 409):
            self.confirmed(grant["seat"], data["operationId"])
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
                            """UPDATE team_panels SET proposal=?,preview=?
                           WHERE sid=? AND turn=? AND operation IS NULL""",
                            (
                                data["proposalId"],
                                preview_key(data, self.rich),
                                grant["sid"],
                                row["turn"],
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
            data=dict(state="working_copy", selection=text, read_only_context=context),
            _check_selection=check_selection,
        )

    def answer(self, db, row):
        result = db.execute(
            """SELECT t.answer FROM turns t JOIN active_chats c ON c.head=t.id AND c.owner=t.owner
                   WHERE t.owner=? AND t.status='completed' AND t.id=? AND NOT EXISTS
                   (SELECT 1 FROM withheld w WHERE w.owner=t.owner AND w.turn=t.id)""",
            ("@account-" + row["account"], row["turn"]),
        ).fetchone()
        require(
            result
            and live_text(result["answer"], self.rich)
            and result["answer"].strip(),
            409,
        )
        return result["answer"]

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
