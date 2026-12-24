"""Optional adapter for Onedit Link Lab 1.7.16 on private loopback.

Only Galpi knows the workspace/room credentials. Each signed-in editor uses
a separate identity. Document-only guest admission is handled by the embedded kit.
"""

import asyncio
from importlib import import_module
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import ssl
from urllib.parse import quote, parse_qs

import httpx
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.websockets import WebSocket, WebSocketDisconnect

from .backend.store import digest, now
from .teams import document, member, original, require, source_row, save
from .web_access import identify

APP = "e013f1121da24a5db432033105b48174b3b99daa0878dcdbfea5830e1db9704c"
INVENTORY = "aed649c792a88ac072f892015725a0f2577437d55bbaa75a365673945a1abd05"
COOKIE = "__Host-galpi-link"
ROUTE = re.compile(r"/r/([0-9a-f]{36})/(live|shared/document|shared/save)")
ACCESS = """
CREATE TABLE IF NOT EXISTS team_routes(room TEXT PRIMARY KEY, node TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS team_forget_route AFTER DELETE ON team_rooms
 BEGIN DELETE FROM team_routes WHERE room=old.room; END;
CREATE TABLE IF NOT EXISTS team_entries(
 proof TEXT PRIMARY KEY,seat TEXT,session TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS team_connections(
 browser TEXT,seat TEXT,session TEXT,credential TEXT, PRIMARY KEY(browser,seat));
CREATE TRIGGER IF NOT EXISTS team_revoke_connections AFTER DELETE ON team_seats BEGIN
 DELETE FROM team_connections WHERE seat=old.id;
 DELETE FROM team_entries WHERE seat=old.id; END;
"""


def configured(site):
    path = os.getenv("GALPI_LINK_PRIVATE")
    if not path or not site.accounts:
        return None
    config = Path(path)
    if config.stat().st_mode & 0o077 or config.resolve().is_relative_to(
        Path("dist").resolve()
    ):
        raise ValueError("link_config_must_be_private")
    state = json.loads(config.read_bytes())
    if state["listenHost"] != "127.0.0.1" or state["publicOrigin"] or state["tls"]:
        raise ValueError("link_requires_pinned_private_workspace")
    manifest = Path(os.environ["GALPI_LINK_RUNTIME"], "runtime-files.json").read_bytes()
    if state["pin"]["app"] != APP:
        from .team_panel import Panel

        link = Panel(site, state, digest(manifest))
    elif digest(manifest) != INVENTORY:
        raise ValueError("link_runtime_mismatch")
    else:
        link = Link(site, state["port"], state["token"])
    for location in filter(None, os.getenv("GALPI_LINK_PEERS", "").split(os.pathsep)):
        peer = Path(location)
        if peer.stat().st_mode & 0o077 or peer.resolve().is_relative_to(
            Path("dist").resolve()
        ):
            raise ValueError("link_config_must_be_private")
        extra = json.loads(peer.read_bytes())
        if (
            extra["listenHost"] != "127.0.0.1"
            or extra["publicOrigin"]
            or extra["tls"]
            or extra["pin"] != state["pin"]
        ):
            raise ValueError("link_peer_mismatch")
        link.add_node(extra["port"], extra["token"])
    link.inventory = json.loads(manifest)
    # Reuse only immutable editor bytes that also match the live distribution.
    assets = getattr(getattr(site.work.state, "onedit", None), "assets", {})
    for key, sha in link.inventory.items():
        if key.startswith("assets/") and ".." not in key:
            data = assets.get("/ai/editor/" + key)
            if data and digest(data) == sha:
                link.static[key] = data
    return link


class Link:
    bundle_prefix: str | None = None
    embedded = False
    extended = False
    host_open = False

    def __init__(self, site, port, token):
        self.connect = import_module("websockets.asyncio.client").connect
        self.socket_error = import_module("websockets.exceptions").WebSocketException
        self.store = site.work.state.store
        self.config = site.config
        self.url = "http://127.0.0.1:" + str(int(port))
        self.token = token
        self.nodes = {}
        self.primary = self.add_node(port, token)
        self.inventory = {}
        self.static: dict[str, bytes] = {}
        # Avoid rebuilding the TLS trust store on every local asset/RPC request.
        self.ssl_context = ssl.create_default_context()
        with self.store.db() as db:
            db.executescript(ACCESS)
            db.execute(
                """INSERT OR IGNORE INTO team_routes SELECT room,? FROM team_rooms
                           WHERE room IS NOT NULL""",
                (self.primary,),
            )

    def add_node(self, port, token):
        if type(port) is not int or not (0 < port < 65536) or not token:
            raise ValueError("invalid_link_peer")
        key = digest(token.encode())
        url = f"http://127.0.0.1:{port}"
        if key in self.nodes or any(v[0] == url for v in self.nodes.values()):
            raise ValueError("duplicate_link_peer")
        self.nodes[key] = (url, token)
        return key

    def endpoint(self, room):
        with self.store.db() as db:
            row = db.execute(
                "SELECT node FROM team_routes WHERE room=?", (room,)
            ).fetchone()
        key = row[0] if row else self.primary
        if key not in self.nodes:
            raise HTTPException(503, "link_peer_unavailable")
        return self.nodes[key][0]

    def socket(self, room):
        endpoint = self.endpoint(room)
        return self.connect(
            endpoint.replace("http:", "ws:") + "/r/" + room + "/live",
            origin=endpoint,
            proxy=None,
            max_size=64 << 20,
            compression=None,
            close_timeout=2,
        )

    async def post(self, path, token, data=b"", *, relay=False, node=None, **headers):
        endpoint = self.nodes[node][0] if node else self.endpoint(path.split("/")[2])
        async with httpx.AsyncClient(trust_env=False, verify=self.ssl_context, timeout=90) as client:
            r = await client.post(
                endpoint + path,
                content=data,
                headers={
                    "Origin": endpoint,
                    "Authorization": "Bearer " + token,
                    "X-Onedit-Room": "1",
                    **headers,
                },
            )
        if relay:
            return r
        if not r.is_success:
            if r.status_code == 409 and r.content in (
                b"LIMIT",
                b"DUPLICATE_WINDOW",
                b"STALE",
            ):
                raise HTTPException(409, r.text)
            if r.status_code == 422 and r.content in (
                b"OPEN_UNSUPPORTED_CONTENT",
                b"OPEN_INVALID_IMAGE",
                b"OPEN_INVALID_XML",
                b"OPEN_RESOURCE_LIMIT",
                b"OPEN_IMAGE_PIXEL_LIMIT",
                b"OPEN_IMAGE_TOTAL_LIMIT",
                b"OPEN_UNSAFE_ENTRY",
                b"OPEN_DUPLICATE_ENTRY",
                b"OPEN_CORRUPT_CONTAINER",
                b"OPEN_FORMAT_MISMATCH",
                b"OPEN_CHECK_FAILED",
                b"NO_SAFE_TARGET",
                b"ROUNDTRIP_DRIFT",
                b"READ_ONLY",
                b"EXPORT_CHECK_FAILED",
            ):
                raise HTTPException(422, r.content.decode())
            if r.status_code == 400 and r.content == b"FILENAME":
                raise HTTPException(422, "FILENAME")
            raise HTTPException(
                r.status_code if r.status_code in (409, 410, 422, 413) else 503,
                "link_unavailable",
            )
        if "x-sha" in r.headers:
            require(
                int(r.headers.get("content-length", "-1")) == len(r.content)
                and digest(r.content) == r.headers["x-sha"],
                502,
            )
        return r

    async def start(self, team, doc, user, base):
        # A short database reservation covers two browsers racing to open the same document.
        key = secrets.token_hex(18)
        for _ in range(120):
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                member(db, team, user, ("owner", "edit"))
                d = document(db, team, doc)
                require(d["head"] == base, 409)
                require(d["name"].lower().endswith(".hwpx"), 422)
                db.execute(
                    "DELETE FROM team_rooms WHERE doc=? AND room IS NULL AND opened<?",
                    (doc, now() - 240),
                )
                existing = db.execute(
                    "SELECT room FROM team_rooms WHERE doc=?", (doc,)
                ).fetchone()
                if not existing:
                    # Reserve under the same write lock used by personal checkpoints.
                    from . import editions, sharing
                    link = sharing.binding(db, team)
                    if link:
                        editions.guard_drafts(db, link["owner"], [base])
                    row = source_row(db, doc, base)
                    db.execute(
                        "INSERT INTO team_rooms(doc,base,reservation,opened) VALUES(?,?,?,?)",
                        (doc, base, key, now()),
                    )
                    break
                if existing[0]:
                    return
            await asyncio.sleep(0.25)
        else:
            raise HTTPException(409, "room_starting")
        try:
            data = await asyncio.to_thread(original, self.store, row)
            # Rendezvous hashing affects new rooms only. Never redirect a live
            # document to an empty replica if the original server disappears.
            node = max(self.nodes, key=lambda k: digest((doc + k).encode()))
            room = (
                await self.post("/workspace/new", self.nodes[node][1], node=node)
            ).json()
            require(re.fullmatch("[a-f0-9]{36}", room["id"]), 502)
            path = "/r/" + room["id"] + "/shared/"
            try:
                response = await self.post(
                    path + "start", room["owner"], data, node=node,
                    **{"X-Name": quote(d["name"], safe=""), "X-Sha": row["hash"]},
                )
                invite = response.text
                require(re.fullmatch("[a-f0-9]{36}", invite), 502)
            except (httpx.HTTPError, OSError, HTTPException) as error:
                if not self.embedded or (isinstance(error, HTTPException) and error.status_code < 500):
                    raise
                # Embedded admission needs only owner authorization. Recover a lost
                # response from the same node without resending the document.
                status = (await self.post(
                    path + "status", room["owner"], b"{}", relay=False, node=node,
                    **{"Content-Type": "application/json"},
                )).json()
                require(status.get("room") == room["id"] and status.get("source") == row["hash"]
                        and status.get("closed") is False and all(
                            type(status.get(k)) is int and status[k] >= 0
                            for k in ("generation", "edition", "revision", "head")
                        ), 409)
                invite = None
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                member(db, team, user, ("owner", "edit"))
                require(document(db, team, doc)["head"] == base, 409)
                require(
                    db.execute(
                        """UPDATE team_rooms SET room=?,owner_key=?,invite=?
                                    WHERE doc=? AND reservation=?""",
                        (room["id"], room["owner"], invite, doc, key),
                    ).rowcount,
                    409,
                )
                db.execute("INSERT INTO team_routes VALUES(?,?)", (room["id"], node))
        finally:
            with self.store.db() as db:
                db.execute(
                    "DELETE FROM team_rooms WHERE doc=? AND reservation=? AND room IS NULL",
                    (doc, key),
                )

    async def operation(self, team, doc, user, base, action, session, generation):
        try:
            require(action in ("join", "save", "end") or self.embedded, 409)
            if action == "join":
                await self.start(team, doc, user, base)
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                require(identify(db, session) == user, 403)
                m = member(
                    db,
                    team,
                    user,
                    ("owner",)
                    if action in ("end", "recover", "status")
                    else ("owner", "edit"),
                )
                d = document(db, team, doc)
                state = db.execute(
                    "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
                ).fetchone()
                require(state, 409)
                if d["head"] != base:
                    # A peer saved the same live stream. Only move forward inside
                    # this reservation. snapshot still checks the new head by CAS.
                    require(action == "save" and self.embedded and self.extended
                            and state["reservation"] == generation, 409)
                    require(db.execute(
                        """SELECT 1 FROM team_live_binding b JOIN team_versions v
                           ON v.room=b.room AND v.source=b.saved AND v.point=b.head
                           JOIN team_versions prior ON prior.doc=v.doc AND prior.number<v.number
                           WHERE v.doc=? AND b.room=? AND v.source=? AND prior.source=?
                           AND (prior.source=? OR prior.room=b.room) AND b.finishing IS NULL""",
                        (doc, state["room"], d["head"], base, state["base"]),
                    ).fetchone(), 409)
                if action == "join":
                    db.execute(
                        "INSERT OR IGNORE INTO team_seats VALUES(?,?,?,?)",
                        (
                            secrets.token_hex(18),
                            state["room"],
                            m["grant_id"],
                            secrets.token_hex(24),
                        ),
                    )
                    seat = db.execute(
                        "SELECT id FROM team_seats WHERE room=? AND grant_id=?",
                        (state["room"], m["grant_id"]),
                    ).fetchone()[0]
                    ticket = secrets.token_urlsafe(32)
                    db.execute("DELETE FROM team_entries WHERE expires<=?", (now(),))
                    db.execute(
                        "DELETE FROM team_connections WHERE session NOT IN (SELECT name FROM settings)"
                    )
                    db.execute(
                        "INSERT INTO team_entries VALUES(?,?,?,?)",
                        (digest(ticket.encode()), seat, session, now() + 60),
                    )
                    return {"ticket": ticket, "url": self.config.editor + "/link/open"}
                require(state["reservation"] == generation, 409)
                sha = source_row(db, doc, state["base"])["hash"]
            if action in ("recover", "status"):
                return await self.recovery(
                    team, doc, user, d, state, sha, session, action
                )
            return await self.snapshot(
                team, doc, user, d, state, sha, action == "end", session
            )
        except (
            httpx.HTTPError,
            self.socket_error,
            OSError,
            TimeoutError,
            ValueError,
        ) as exc:
            raise HTTPException(503, "link_offline") from exc

    async def recovery(self, team, doc, user, d, state, sha, session, action):
        raise HTTPException(409, "unsupported")

    async def snapshot(self, team, doc, user, d, state, sha, end, session):
        room = state["room"]
        owner = state["owner_key"]
        async with self.socket(room) as sock:
            await sock.send(
                json.dumps(
                    dict(type="enter", ticket=owner, last=0, app=APP, fileSha=sha)
                )
            )
            r = json.loads(await asyncio.wait_for(sock.recv(), 60))
            require(
                r["type"] == "ready"
                and r["actor"] == "A"
                and r["room"] == room
                and r["fileSha"] == sha,
                502,
            )
            point = r["historyHead"]
            headers = {
                "X-Session": room,
                "X-Source": sha,
                "X-Revision": str(r["head"]),
                "X-Edition": str(r["edition"]),
                "X-Link-Generation": str(r["generation"]),
            }
            with self.store.db() as db:
                member(db, team, user, ("owner",) if end else ("owner", "edit"))
                previous = source_row(db, doc, d["head"])
                stored = db.execute(
                    "SELECT source FROM team_versions WHERE room=? AND point=?",
                    (room, point),
                ).fetchone()
            sid = stored[0] if stored else None
            if not sid and point:
                # The upstream rejects a changed revision. It verifies the original,
                # including attachments that a participant's export may omit.
                copy = await self.post("/r/" + room + "/shared/save", owner, **headers)
                require(
                    copy.headers.get("x-source") == sha
                    and copy.headers.get("x-revision") == str(r["head"])
                    and copy.headers.get("x-sha"),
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
                        previous["id"],
                        room=room,
                        point=point,
                        login=session,
                    )
                )["source"]
            if end:
                with self.store.db() as db:
                    require(identify(db, session) == user, 403)
                    member(db, team, user, ("owner",))
                # Never shut a room whose head advanced after the save.
                await self.post("/r/" + room + "/shared/close", owner, **headers)
                with self.store.db() as db:
                    db.execute(
                        "DELETE FROM team_rooms WHERE doc=? AND room=?", (doc, room)
                    )
            return {"source": sid or previous["id"], "point": point}

    def access(self, req, room):
        browser = digest(req.cookies.get(COOKIE, "").encode())
        with self.store.db() as db:
            row = db.execute(
                """SELECT c.*,s.identity,r.room,r.invite,m.account,a.display_name
                 FROM team_connections c JOIN team_seats s ON s.id=c.seat
                 JOIN team_rooms r ON r.room=s.room JOIN team_docs d ON d.id=r.doc
                 JOIN team_members m ON m.grant_id=s.grant_id AND m.team=d.team
                 JOIN galpi_accounts a ON a.workspace=m.account
                 WHERE c.browser=? AND r.room=? AND m.role IN ('owner','edit') AND m.joined=1""",
                (browser, room),
            ).fetchone()
            require(row and identify(db, row["session"]) == row["account"], 403)
            return row

    async def admit(self, req):
        require(
            req.method == "POST" and req.headers.get("origin") == self.config.host, 403
        )
        require(0 < int(req.headers.get("content-length", "0")) < 512, 403)
        proof = parse_qs((await req.body()).decode()).get("ticket", [""])[0]
        key = secrets.token_urlsafe(32)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "DELETE FROM team_entries WHERE proof=? AND expires>? RETURNING *",
                (digest(proof.encode()), now()),
            ).fetchone()
            require(row, 403)
            seat = row["seat"]
            participant = db.execute(
                """SELECT s.room,m.account,m.role FROM team_seats s
                 JOIN team_members m ON m.grant_id=s.grant_id
                 WHERE s.id=? AND m.joined=1""",
                (seat,),
            ).fetchone()
            require(
                participant and identify(db, row["session"]) == participant["account"],
                403,
            )
            require(self.embedded or participant["role"] in ("edit", "owner"), 403)
            room = participant["room"]
            old = req.cookies.get(COOKIE, "")
            if (
                old
                and db.execute(
                    "SELECT 1 FROM team_connections WHERE browser=? AND session=?",
                    (digest(old.encode()), row["session"]),
                ).fetchone()
            ):
                key = old
            db.execute(
                "INSERT OR REPLACE INTO team_connections VALUES(?,?,?,NULL)",
                (digest(key.encode()), seat, row["session"]),
            )
        response = JSONResponse(
            {
                "path": "/ai/live/"
                if self.embedded
                else "/link/?room=" + room + "#share=" + seat
            },
            headers={
                "Access-Control-Allow-Origin": self.config.host,
                "Access-Control-Allow-Credentials": "true",
            },
        )
        response.set_cookie(COOKIE, key, secure=True, httponly=True, samesite="strict")
        return response

    async def asset(self, key, *, panel=False):
        data = self.static.get(key)
        if data is None:
            if not self.inventory:
                raise HTTPException(503)
            require(
                key in self.inventory
                and (
                    key in ("index.html", "asset-manifest.json")
                    or key.startswith(("assets/", "public/")) and ".." not in key
                )
            )
            async with httpx.AsyncClient(trust_env=False, verify=self.ssl_context, timeout=45) as client:
                r = await client.get(self.url + "/" + quote(key))
            require(r.is_success and digest(r.content) == self.inventory[key], 502)
            data = r.content
        if panel and key == "index.html":
            tags = (
                f'<meta name="onedit-host-origins" content="{self.config.host}">'
                '<meta name="onedit-embed-chrome" content="modern-v1">'
                '<script defer src="/galpi-frame.js"></script>'
            )
            if self.extended:
                tags += '<meta name="onedit-host-save" content="request-v1">'
            if self.host_open:
                tags += '<meta name="onedit-host-open" content="request-v1">'
            require(b"</head>" in data, 502)
            data = data.replace(b"</head>", tags.encode() + b"</head>", 1)
        # Some verified JS chunks use the release fingerprint, not their own hash.
        cacheable = key.startswith("assets/" + self.inventory[key] + "-") or (
            self.bundle_prefix is not None and key in self.static
            and key.startswith(self.bundle_prefix) and key.endswith(".js")
        )
        return Response(
            data,
            media_type=mimetypes.guess_type(key)[0] or "application/octet-stream",
            headers={
                "Cache-Control": "private, max-age=31536000, immutable" if cacheable else "no-store",
                "Content-Security-Policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; worker-src 'self' blob:; "
                "connect-src 'self' "
                + self.config.editor.replace("https:", "wss:")
                + "; frame-ancestors "
                + (self.config.host if panel else "'none'")
                + "; object-src 'none'; base-uri 'none'"
            },
        )

    async def http(self, req):
        path = req.url.path
        if path == "/api/feature-usage" and req.method in ("GET", "POST"):
            # The standalone editor reports local usage here. Do not collect it.
            return Response(status_code=204)
        if path == "/link/open":
            return await self.admit(req)
        if path.startswith("/link/") and req.method == "GET":
            if path == "/link/":
                self.access(req, req.query_params.get("room", ""))
            return await self.asset(path[6:] or "index.html")
        match = ROUTE.fullmatch(path)
        if not match:
            raise HTTPException(404)
        require(
            req.method == "POST" and req.headers.get("origin") == self.config.editor,
            403,
        )
        room, method = match.groups()
        grant = self.access(req, room)
        seat = grant["seat"]
        require(
            method != "live" and req.headers.get("authorization") == "Bearer " + seat,
            403,
        )
        enter = method == "shared/document"
        token = grant["invite"] if enter else grant["credential"]
        require(token, 403)
        headers = (
            {"X-Member": grant["identity"]}
            if enter
            else {
                k: req.headers[k]
                for k in ("x-session", "x-source", "x-edition", "x-revision")
                if k in req.headers
            }
        )
        r = await self.post("/r/" + grant["room"] + "/" + method, token, **headers)
        self.access(req, room)
        output = {
            k: r.headers[k]
            for k in ("x-name", "x-source", "x-revision", "x-sha")
            if k in r.headers
        }
        require("x-sha" in output, 502)
        if enter:
            with self.store.db() as db:
                db.execute(
                    "UPDATE team_connections SET credential=? WHERE browser=? AND seat=?",
                    (r.headers["x-ticket"], grant["browser"], seat),
                )
            output["x-ticket"] = seat
        return Response(
            r.content, media_type="application/octet-stream", headers=output
        )

    async def relay(self, ws):
        match = ROUTE.fullmatch(ws.url.path)
        if not match:
            raise HTTPException(404)
        require(
            match[2] == "live" and ws.headers.get("origin") == self.config.editor, 403
        )
        room = match[1]
        guest = None
        if self.embedded and (cookie := ws.cookies.get("__Host-galpi-guest-"+room)):
            from .guest_edit import session
            try:
                with self.store.db() as db:
                    guest = session(db, room, browser=digest(cookie.encode()))
            except HTTPException:
                pass  # Expired guest cookies must not block account sessions.
        grant = guest or self.access(ws, room)
        await ws.accept()
        first = await asyncio.wait_for(ws.receive_json(), 15)
        require(isinstance(first, dict) and first.get("type") == "enter", 403)
        if guest and isinstance(first.get("ticket"), str) and digest(first["ticket"].encode()) != guest["credential"]:
            grant = self.access(ws, room)
        seat = grant["seat"]
        if self.embedded:
            require(
                grant["credential"]
                and isinstance(first.get("ticket"), str)
                and digest(first["ticket"].encode()) == grant["credential"],
                403,
            )
        else:
            require(grant["credential"] and first.get("ticket") == seat, 403)
            first.update(ticket=grant["credential"], alias=grant["display_name"][:14])

        def current_access():
            if guest and grant is guest:
                from .guest_edit import session
                with self.store.db() as db:
                    return session(db, room, browser=seat)
            return self.access(ws, room)

        async def check():
            current = await asyncio.to_thread(current_access)
            require(
                current["seat"] == seat and current["session"] == grant["session"], 403
            )
            if self.embedded:
                require(current["sid"] == grant["sid"], 403)

        async with self.socket(grant["room"]) as upstream:
            await check()
            await upstream.send(json.dumps(first))

            async def push():
                while True:
                    msg = await ws.receive()
                    if msg["type"] == "websocket.disconnect":
                        return
                    await check()
                    frame = msg.get("bytes")
                    if frame is None:
                        frame = msg["text"]
                        # The display identity in this integration comes from Galpi.
                        payload = json.loads(frame)
                        require(isinstance(payload, dict), 400)
                        if payload.get("type") == "alias":
                            continue
                    await upstream.send(frame)

            async def pull():
                async for frame in upstream:
                    await check()
                    if isinstance(frame, bytes):
                        await ws.send_bytes(frame)
                    else:
                        await ws.send_text(frame)

            async def watch():
                while True:
                    await asyncio.sleep(1)
                    await check()

            tasks = [asyncio.create_task(f()) for f in (push, pull, watch)]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
            finally:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def handle(self, scope, receive, send):
        if scope["type"] == "websocket":
            ws = WebSocket(scope, receive, send)
            code = 1011
            try:
                await self.relay(ws)
            except HTTPException:
                code = 4003
            except self.socket_error as exc:
                upstream = getattr(getattr(exc, "rcvd", None), "code", None)
                if upstream in (1008, 4003):
                    code = upstream
            except (
                WebSocketDisconnect,
                OSError,
                TimeoutError,
                ValueError,
                RuntimeError,
            ):
                pass
            try:
                await ws.close(code=code)
            except (RuntimeError, OSError, WebSocketDisconnect):
                pass
            return
        try:
            res = await self.http(Request(scope, receive))
        except HTTPException as e:
            res = Response("DENIED", status_code=e.status_code)
        except (httpx.HTTPError, OSError, ValueError):
            res = Response("OFFLINE", status_code=503)
        res.headers.update(
            {
                "Cache-Control": res.headers.get("Cache-Control", "no-store")
                if scope["path"].startswith("/ai/live/assets/") else "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Cross-Origin-Resource-Policy": "same-origin",
            }
        )
        await res(scope, receive, send)
