"""Optional adapter for Onedit explicit-close rooms on private loopback.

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
from time import monotonic
from urllib.parse import quote, parse_qs

import httpx
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.websockets import WebSocket, WebSocketDisconnect

from .backend.store import digest, now
from .ops_log import current, emit
from . import live_proxy
from .team_access import document, end_authority, member, original, panel_member, require, source_row
from .web_access import identify
from .web_assets import editor_response, packed_editor_code, packed_engine

COOKIE = "__Host-galpi-link"
REFRESH_WINDOW_SECONDS = 600
ROUTE = re.compile(r"/r/([0-9a-f]{36})/live")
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


def live_startup_hints(inventory, static, *, shared_core=False):
    """Start the engine and the default faces alongside the live UI.

    Only pinned, public resources of this kit qualify. Keep the same URLs and
    request modes as the SDK so it still validates the bytes without a second
    transfer. Never preload private fonts, arbitrary manifest paths or rooms.
    """
    # Follow only static imports. Shortcut help and other optional modules
    # must not consume startup bandwidth or turn their failure into a blocker.
    roots = [key for key in static if re.fullmatch(
        r"assets/[a-f0-9]{64}-(?:ui|workspace-startup)-[A-Z0-9]+\.js", key
    )]
    dependencies = set()
    while roots:
        for name in re.findall(
            rb'(?:from|import)\s*"\./([a-f0-9]{64}-chunk-[A-Z0-9]+\.js)"', static[roots.pop()]
        ):
            key = "assets/" + name.decode("ascii")
            if key in static and key not in dependencies:
                dependencies.add(key)
                roots.append(key)
    tags = []
    for key, sha in inventory.items():
        if key not in static or not re.fullmatch("[a-f0-9]{64}", sha):
            continue
        if key in ("public/fonts/HCRDotum.woff", "public/fonts/HANBatang.woff"):
            tags.append(f'<meta name="galpi-live-font" data-file="{key}" content="{sha}">')
        # A newer SDK checks its cross-route digest cache and coordinates
        # concurrent loads. A speculative fetch here would bypass both.
        if not shared_core and key == f"assets/{sha}-rhwp_bg.wasm":
            tags.append(
                f'<link rel="preload" as="fetch" crossorigin href="{key}?rhwp-sha256={sha}">'
            )
        if key in dependencies:
            tags.append(f'<link rel="modulepreload" href="{key}">')
    return "".join(tags)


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
    runtime = Path(os.environ["GALPI_LINK_RUNTIME"])
    manifest = (runtime / "runtime-files.json").read_bytes()
    from .team_panel import Panel

    link = Panel(site, state, digest(manifest))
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
    # The personal HTML already contains its own admission tags. Use only the
    # original live shell, verified against the pinned inventory above.
    index = runtime / "index.html"
    if index.is_symlink():
        raise ValueError("link_panel_index_mismatch")
    if index.is_file():
        data = index.read_bytes()
        if digest(data) != link.inventory.get("index.html"):
            raise ValueError("link_panel_index_mismatch")
        link.static["index.html"] = data
    # Reuse only immutable editor bytes that also match the live distribution.
    assets = getattr(getattr(site.work.state, "onedit", None), "assets", {})
    for key, sha in link.inventory.items():
        if key.startswith(("assets/", "public/fonts/")) and ".." not in key:
            data = assets.get("/ai/editor/" + key)
            if data and digest(data) == sha:
                link.static[key] = data
    link.live_hints = live_startup_hints(link.inventory, link.static, shared_core=link.shared_core)
    link.engine = packed_engine(link.static)
    link.packed_code = packed_editor_code(link.static)
    return link


class Link:
    engine: tuple[bytes, bytes] | None = None
    live_hints = ""
    bundle_prefix: str | None = None
    native_live_https = False
    extended = False
    host_open = False
    shared_core = parallel_redeem = entry_metrics = False

    def __init__(self, site, port, token):
        self.connect = import_module("websockets.asyncio.client").connect
        self.socket_error = import_module("websockets.exceptions").WebSocketException
        self.store = site.work.state.store
        self.config = site.config
        self.url = "http://127.0.0.1:" + str(int(port))
        self.token = token
        self.nodes = {}
        self.primary = self.add_node(port, token)
        mode = os.getenv("GALPI_LIVE_SHARED", "0")
        if mode not in ("0", "1"):
            raise ValueError("invalid_shared_live_mode")
        self.shared_channels = mode == "1"
        self.channels: dict[str, live_proxy.Binding] = {}
        self.live_http = None
        self.entry_traces: dict[str, tuple[float, str]] = {}
        self.inventory = {}
        self.static: dict[str, bytes] = {}
        self.packed_code: dict[str, tuple[bytes, bytes]] = {}
        self._starting: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Event] = {}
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
        # HTTPX's timing stream refers back to its response, including the
        # request body. Our RPCs are fully buffered. Drop the closed stream
        # so source and export files can be freed without waiting for GC.
        if isinstance(r, httpx.Response) and r.is_closed and r.is_stream_consumed:
            r.stream = httpx.ByteStream(r.content)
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

    async def new_room(self, node):
        token = self.nodes[node][1]
        supported = await self.post("/workspace/rooms", token, node=node)
        require(supported.headers.get("x-onedit-lifetime") == "explicit-close-v1", 503)
        response = await self.post(
            "/workspace/new", token, b"", relay=False, node=node,
            **{"X-Onedit-Mode": "host-only-v1", "X-Onedit-Lifetime": "explicit-close-v1"},
        )
        room = response.json()
        require(response.status_code == 201 and room.get("hostOnly") is True
                and room.get("lifetime") == "explicit-close-v1", 503)
        return room

    async def start(self, team, doc, user, base, *, link_key=None):
        # One anonymous row per room check. Never attach room identifiers,
        # paths, source names or Onedit's authorization/response headers.
        began = monotonic()
        stats = {}
        try:
            created = await self._start(team, doc, user, base, link_key, began, stats)
        except (HTTPException, httpx.HTTPError, OSError, ValueError) as exc:
            emit("live.room.failure", status=getattr(exc, "status_code", 503),
                 ms=1000 * (monotonic() - began), data=stats)
            raise
        emit("live.room.new" if created else "live.room.existing",
             ms=1000 * (monotonic() - began), data=stats)

    async def _start(self, team, doc, user, base, link_key, began, stats):
        from .guest_edit import read
        # A short database reservation covers two browsers racing to open the same document.
        key = secrets.token_hex(18)
        local = asyncio.get_running_loop(), doc
        while True:
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if link_key:
                    read(db, doc, link_key)
                starter = member(db, team, user, ("owner", "edit"))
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
                    return False
            # Waiters on this worker can wake on commit or failure. A different
            # worker still needs bounded polling. Always recheck the DB grant.
            remaining = 30 - (monotonic() - began)
            if remaining <= 0:
                raise HTTPException(409, "room_starting")
            ready = self._starting.get(local)
            if ready is None:
                await asyncio.sleep(min(remaining, 0.25))
            else:
                try:
                    await asyncio.wait_for(ready.wait(), remaining)
                except asyncio.TimeoutError:
                    raise HTTPException(409, "room_starting") from None
        self._starting[local] = ready = asyncio.Event()
        try:
            t = monotonic()
            stats["reservationMs"] = round(1000 * (t - began), 1)
            data = await asyncio.to_thread(original, self.store, row)
            stats["sourceMs"] = round(1000 * (monotonic() - t), 1)
            # Rendezvous hashing affects new rooms only. Never redirect a live
            # document to an empty replica if the original server disappears.
            node = max(self.nodes, key=lambda k: digest((doc + k).encode()))
            t = monotonic()
            room = await self.new_room(node)
            stats["roomMs"] = round(1000 * (monotonic() - t), 1)
            require(re.fullmatch("[a-f0-9]{36}", room["id"]), 502)
            path = "/r/" + room["id"] + "/shared/"
            t = monotonic()
            try:
                await self.post(
                    path + "start", room["owner"], data, node=node,
                    **{"X-Name": quote(d["name"], safe=""), "X-Sha": row["hash"]},
                )
            except (httpx.HTTPError, OSError, HTTPException) as error:
                if isinstance(error, HTTPException) and error.status_code < 500:
                    raise
                # A lost response can be reconciled without submitting a second start.
            finally:
                # The next status check may take a full network timeout.
                # It only needs the original's digest, never its bytes.
                del data
                stats["engineMs"] = round(1000 * (monotonic() - t), 1)
            from .team_panel import position

            t = monotonic()
            status = (await self.post(
                path + "status", room["owner"], b"{}", relay=False, node=node,
                **{"Content-Type": "application/json"},
            )).json()
            position(status, room["id"], row["hash"])
            stats["statusMs"] = round(1000 * (monotonic() - t), 1)
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                require(member(db, team, user, ("owner", "edit"))["grant_id"] == starter["grant_id"], 403)
                require(document(db, team, doc)["head"] == base, 409)
                require(
                    db.execute(
                        """UPDATE team_rooms SET room=?,owner_key=?
                                    WHERE doc=? AND reservation=?""",
                        (room["id"], room["owner"], doc, key),
                    ).rowcount,
                    409,
                )
                db.execute("INSERT INTO team_routes VALUES(?,?)", (room["id"], node))
                db.execute("INSERT INTO team_room_access(room,account,grant_id,kind) VALUES(?,?,?,'starter')",
                           (room["id"], user, starter["grant_id"]))
            return True
        finally:
            try:
                with self.store.db() as db:
                    db.execute(
                        "DELETE FROM team_rooms WHERE doc=? AND reservation=? AND room IS NULL",
                        (doc, key),
                    )
            finally:
                if self._starting.get(local) is ready:
                    del self._starting[local]
                ready.set()

    async def operation(self, team, doc, user, base, action, session, generation):
        try:
            require(action in ("save", "end"), 409)
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                require(identify(db, session) == user, 403)
                if action == "end":
                    end_authority(db, team, doc, user)
                else:
                    panel_member(db, team, doc, user, ("owner", "edit"))
                d = document(db, team, doc)
                state = db.execute(
                    "SELECT * FROM team_rooms WHERE doc=? AND room IS NOT NULL", (doc,)
                ).fetchone()
                require(state, 409)
                if d["head"] != base:
                    # A peer saved the same live stream. Only move forward inside
                    # this reservation. snapshot still checks the new head by CAS.
                    require(action == "save"
                            and state["reservation"] == generation, 409)
                    require(db.execute(
                        """SELECT 1 FROM team_live_binding b JOIN team_versions v
                           ON v.room=b.room AND v.source=b.saved AND v.point=b.head
                           JOIN team_versions prior ON prior.doc=v.doc AND prior.number<v.number
                           WHERE v.doc=? AND b.room=? AND v.source=? AND prior.source=?
                           AND (prior.source=? OR prior.room=b.room) AND b.finishing IS NULL""",
                        (doc, state["room"], d["head"], base, state["base"]),
                    ).fetchone(), 409)
                require(state["reservation"] == generation, 409)
                sha = source_row(db, doc, state["base"])["hash"]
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

    async def snapshot(self, team, doc, user, d, state, sha, end, session):
        raise NotImplementedError

    def access(self, req, room):
        raise NotImplementedError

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
                """SELECT s.room,s.grant_id,r.doc,d.team FROM team_seats s
                 JOIN team_rooms r ON r.room=s.room JOIN team_docs d ON d.id=r.doc
                 WHERE s.id=?""",
                (seat,),
            ).fetchone()
            account = identify(db, row["session"])
            require(participant and account, 403)
            try:
                access = panel_member(db, participant["team"], participant["doc"], account)
            except HTTPException:
                raise HTTPException(403) from None
            require(access["grant_id"] == participant["grant_id"], 403)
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
            {"path": "/ai/live/"},
            headers={
                "Access-Control-Allow-Origin": self.config.host,
                "Access-Control-Allow-Credentials": "true",
            },
        )
        response.set_cookie(COOKIE, key, secure=True, httponly=True, samesite="strict")
        return response

    async def asset(self, key, *, panel=False, request_headers=None):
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
            if self.entry_metrics and self.store.ops.enabled:
                tags += '<meta name="onedit-entry-metrics" content="timing-v1">'
            if self.parallel_redeem:
                # Inert until the trusted parent completes /link/open. A guest
                # receives a cookie only on redemption and stays sequential.
                tags += '<meta name="galpi-live-transport" content="parallel-redeem-v1">'
            require(b"</head>" in data, 502)
            data = data.replace(b"</head>", (self.live_hints + tags).encode() + b"</head>", 1)
        # Some verified JS chunks use the release fingerprint, not their own hash.
        cacheable = key.startswith("assets/" + self.inventory[key] + "-") or (
            self.bundle_prefix is not None and key in self.static
            and key.startswith(self.bundle_prefix) and key.endswith(".js")
        )
        return editor_response(
            data,
            engine=self.engine,
            code=self.packed_code.get(key),
            request_headers=request_headers,
            media_type=mimetypes.guess_type(key)[0] or "application/octet-stream",
            headers={
                "Cache-Control": "private, max-age=31536000, immutable" if cacheable else "no-store",
                "Content-Security-Policy": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; worker-src 'self' blob:; "
                "font-src 'self' data:; connect-src 'self' "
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
        raise HTTPException(404)

    def remember_entry(self, sid):
        # Short-lived diagnostic correlation only. Never log an editor session,
        # room, document, browser cookie or ticket.
        context = current.get()
        if context and context[0].enabled:
            while self.entry_traces:
                oldest = next(iter(self.entry_traces))
                if len(self.entry_traces) < 4096 and self.entry_traces[oldest][0] > monotonic():
                    break
                del self.entry_traces[oldest]
            self.entry_traces[digest(sid.encode())] = (monotonic() + 180, context[1])

    def entry_trace(self, sid):
        if isinstance(sid, str):
            expiry, trace = self.entry_traces.get(digest(sid.encode()), (0, ""))
            if expiry > monotonic():
                return trace
        return ""

    def access_for_browser(self, browser, room):
        raise NotImplementedError

    def live_grant(self, req, room):
        guest = None
        if cookie := req.cookies.get("__Host-galpi-guest-"+room):
            from .guest_edit import session
            try:
                with self.store.db() as db:
                    guest = session(db, room, browser=digest(cookie.encode()))
            except HTTPException:
                pass  # Expired guest cookies must not block account sessions.
        grant = guest or self.access(req, room)
        if not grant["credential"]:
            require(self.parallel_redeem and guest is None, 403)
        return guest, grant

    def verify_live_ticket(self, req, room, first, guest, grant):
        if guest and isinstance(first.get("ticket"), str) and digest(first["ticket"].encode()) != guest["credential"]:
            grant = self.access(req, room)
        if not grant["credential"] and self.parallel_redeem and not guest:
            # The upgrade raced /shared/redeem. Accept exactly the previously
            # authenticated seat and session, never a replacement in this tab.
            completed = self.access(req, room)
            require(all(completed[k] == grant[k] for k in
                        ("seat", "session", "sid", "account", "role", "room", "doc")), 403)
            grant = completed
        seat = grant["seat"]
        require(
            grant["credential"]
            and isinstance(first.get("ticket"), str)
            and digest(first["ticket"].encode()) == grant["credential"],
            403,
        )

        is_guest = guest is not None and grant is guest
        browser = seat if is_guest else grant["browser"]

        async def check():
            current = await asyncio.to_thread(self.current_live_access, room, browser, is_guest)
            require(
                current["seat"] == seat and current["session"] == grant["session"], 403
            )
            require(
                current["sid"] == grant["sid"]
                and current["credential"] == grant["credential"],
                403,
            )
            return current

        return grant, check, is_guest

    def current_live_access(self, room, browser, guest):
        if guest:
            from .guest_edit import session
            with self.store.db() as db:
                return session(db, room, browser=browser)
        return self.access_for_browser(browser, room)

    def refresh_due(self, current):
        return (self.extended and getattr(self, "refresh_session", None)
                and current["expires"] <= (now() + REFRESH_WINDOW_SECONDS) * 1000)

    async def refresh_live(self, current, guest):
        try:
            refresh = getattr(self, "refresh_session")
            await asyncio.wait_for(refresh(current, guest=guest), 5)
        except HTTPException as exc:
            if exc.status_code < 500:
                raise
        except (httpx.HTTPError, TimeoutError, OSError, ValueError):
            # Neither a lost response nor an unavailable host
            # confers extra time. Retry under the original lease.
            pass

    async def watch_live(self, check, guest, expired=None):
        retry_at = 0
        while True:
            await asyncio.sleep(1)
            if expired and expired():
                return
            current = await check()
            # Keep renewing only a connected participant. Independent of
            # browser timers, including throttled or background tabs.
            if now() >= retry_at and self.refresh_due(current):
                retry_at = now() + 30
                await self.refresh_live(current, guest)

    async def relay(self, ws):
        match = ROUTE.fullmatch(ws.url.path)
        if not match:
            raise HTTPException(404)
        require(
            ws.headers.get("origin") == self.config.editor, 403
        )
        room = match[1]
        guest, grant = self.live_grant(ws, room)
        ws.entry_trace = self.entry_trace(grant["sid"])
        ws.stage = "accept"
        await ws.accept()
        ws.stage = "ticket"
        first = await asyncio.wait_for(ws.receive_json(), 15)
        require(isinstance(first, dict) and first.get("type") == "enter", 403)
        grant, check, is_guest = self.verify_live_ticket(ws, room, first, guest, grant)
        ws.entry_trace = self.entry_trace(grant["sid"])
        ws.stage = "upstream"
        async with self.socket(grant["room"]) as upstream:
            await check()
            await upstream.send(json.dumps(first))
            ws.stage = "snapshot"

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
                    if ws.stage == "snapshot":
                        ws.stage = "connected"
                        if self.store.ops.enabled:
                            self.store.ops.record("live.ws.ready",
                                                  trace=ws.entry_trace)

            tasks = [asyncio.create_task(f) for f in (push(), pull(), self.watch_live(check, is_guest))]
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
            finally:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def serve_socket(self, ws):
        code = 1011
        ws.stage, ws.entry_trace = "access", ""
        try:
            await self.relay(ws)
        except HTTPException:
            code = 4003
        except self.socket_error as exc:
            upstream = getattr(getattr(exc, "rcvd", None), "code", None)
            if upstream in (1008, 4003, 4008, 4009):
                code = upstream
        except (WebSocketDisconnect, OSError, TimeoutError, ValueError, RuntimeError):
            pass
        finally:
            if ws.stage != "connected" and self.store.ops.enabled:
                self.store.ops.record(f"live.ws.{ws.stage}", trace=ws.entry_trace,
                                      status=403 if code in (1008, 4003) else 499)
            try:
                await ws.close(code=code)
            except (RuntimeError, OSError, WebSocketDisconnect):
                pass

    async def handle(self, scope, receive, send):
        if scope["type"] == "websocket":
            return await self.serve_socket(WebSocket(scope, receive, send))
        try:
            req = Request(scope, receive)
            if match := ROUTE.fullmatch(req.url.path):
                require(self.extended and self.native_live_https, 404)
                res = await live_proxy.forward(self, req, match[1])
            else:
                res = await self.http(req)
        except HTTPException as e:
            res = Response("DENIED", status_code=e.status_code)
        except (httpx.HTTPError, OSError, ValueError):
            res = Response("OFFLINE", status_code=503)
        path = scope["path"]
        if self.store.ops.enabled and path.endswith("/shared/redeem"):
            self.store.ops.record("live.redeem", trace=scope.get("galpi.redeem_trace", ""),
                                  status=res.status_code)
        cache = "no-store, no-transform" if isinstance(res, live_proxy.AuthorizedStream) else "no-store"
        if path.startswith("/ai/live/assets/"):
            cache = res.headers.get("Cache-Control", cache)
        elif (
            scope["method"] == "GET"
            and res.status_code == 200
            and path.startswith("/ai/live/public/fonts/")
            and path.endswith((".woff", ".woff2", ".ttf", ".otf"))
        ):
            # Font filenames are stable across releases. Only the exact URL
            # pinned by the verified runtime can be kept across upgrades.
            sha = self.inventory.get(path.removeprefix("/ai/live/"))
            if sha and scope.get("query_string") == ("rhwp-sha256=" + sha).encode():
                cache = "private, max-age=31536000, immutable"
        res.headers.update(
            {
                "Cache-Control": cache,
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Cross-Origin-Resource-Policy": "same-origin",
            }
        )
        await res(scope, receive, send)
