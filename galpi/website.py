"""One Galpi site. Personal work and the original read-only archive have separate grants."""
import asyncio
import base64
from functools import cached_property
from contextlib import asynccontextmanager
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from threading import Event
from types import SimpleNamespace

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders, QueryParams
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.routing import Mount

from galpi.core.nemotron import selected
from galpi.backend.preview import ARCHIVE_AGE, ARCHIVE_COOKIE
from galpi.backend.request_models import ArchiveCode
from galpi.backend.runtime import Luna
from . import __version__, account_routes, shared, web_access as access
from .institution import Institution
from . import works_auth, institution_oidc, oauth_sessions, trial_entry
from .accounts import AccountError, Accounts, COOKIE as ACCOUNT_COOKIE, MailDelivery, REGISTERED_AGE
from .backend.postgres import StorageUnavailable
from .app import build
from .models import Destinations, LUNA, SOLAR
from .onedit.assets import Config
from .sidebar import sidebar
from .web_assets import asset_response, entry_hints, precompress, encoding_allowed
from .tool_market_store import bundles_enabled

ASSESSMENT = {"/model-assessment", "/model-assessment/", "/model-assessment/index.html"}
READERS = {"/model-assessment/reference/", "/model-assessment/compare/"}
# Match the two inline blocks in the reviewed public report. Keep other pages
# and the archive on their own policies, including after a static file swap.
ASSESSMENT_CSP = (
    "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
    "style-src 'sha256-MMR1TuDJuDP8nEH8F+pECjIfWvRBiVE7WvkMH1QDu1Y='; "
    "script-src 'sha256-Qmk8/R0YR6OlFtElL+P9F57CVM8SitIqi7xxPmnQKKU='"
)


def _versioned_assets(directory):
    """Vite emits this list for the current build, excluding retained old chunks."""
    try:
        files = json.loads((Path(directory) / "galpi-current-assets.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(files, list):
        return frozenset()
    return frozenset("/work/" + name for name in files if isinstance(name, str) and
                     re.fullmatch(r"assets/[\w.-]+-[\w-]{8}\.(?:js|css|svg)", name, re.ASCII))


def private(root, luna, solar, *, skills=()):
    """Compatibility entry point for the current site and its replay clients."""
    return private_models(root, ((LUNA, luna), (SOLAR, solar)), skills=skills)


def private_models(root, bindings, *, skills=(), editor=None):
    models = Destinations(bindings)
    from .live import configured
    from .sharing import SharedFiles
    reader = SharedFiles(lambda: app.state.store)
    app = build(root, models, skills=(*skills,*configured(models),reader))
    models.bind(app.state.store)
    app.state.store.document_editor = editor
    @app.exception_handler(HTTPException)
    async def rejection(request, exc):
        from fastapi.exception_handlers import http_exception_handler
        from .ops_diagnostics import SEND_DENIALS, note
        if exc.status_code == 403 and request.scope["path"].endswith("/send"):
            # Never log a response body, free-form detail or request parameters.
            if isinstance(exc.detail, str) and exc.detail in SEND_DENIALS:
                note(request.scope, cause=exc.detail)
        return await http_exception_handler(request, exc)

    @app.exception_handler(StorageUnavailable)
    async def storage_unavailable(_request, _error):
        return JSONResponse({"detail": "storage_unavailable"}, status_code=503)

    app.state.provider_for_owner = models.get
    app.state.turn_models = models
    app.state.retention_days = 90  # Incomplete execution payloads only.
    if not hasattr(app.state, "onedit"):
        raise ValueError("editor_pair_required")

    async def identity(request: Request):
        # The outer boundary verifies the current workspace and revocable session.
        if not request.scope.get("galpi.owner"):
            raise HTTPException(401, "login_required")
        return request.scope["galpi.owner"]

    app.dependency_overrides[app.state.identity] = identity
    return app


class Site:
    @cached_property
    def _guide_csp(self) -> str:
        # Pin just the single stylesheet in this release, never request data.
        # Match browser HTML newline normalization before computing the digest.
        if self.static.directory is None:
            raise RuntimeError("missing_static_directory")
        source = (Path(self.static.directory) / "about/index.html").read_text(encoding="utf-8")
        style = "'none'"
        if source.count("<style>") == source.count("</style>") == 1:
            css, end, _ = source.partition("<style>")[2].partition("</style>")
            if end and css.strip():
                digest = base64.b64encode(hashlib.sha256(css.encode()).digest()).decode("ascii")
                style = f"'sha256-{digest}'"
        return (f"default-src 'none'; style-src {style}; img-src data:; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    @classmethod
    def members(cls, preview, work, archive):
        institution = Institution.configured()
        accounts = Accounts(work.state.store.db, archive, work.state.turn_models,
                            mailer=None if institution else MailDelivery.configured(), institution=bool(institution))
        if institution:
            with accounts.db() as db:
                institution.validate(db)
        return cls(preview, work, archive, accounts=accounts, institution=institution)

    def __init__(self, preview, work, archive, *, accounts=None, institution=None):
        self.institution = institution
        # Queue expensive catalog reads before borrowing a thread or DB connection.
        # Keep headroom for revocations, saves and chat during a burst of opens.
        self.market_reads = asyncio.Semaphore(3)
        # The three-argument form is the original code-only site used by offline
        # replays. The hosted factory always uses members(), with no code fallback.
        self.accounts = accounts
        self.archive = archive
        # Private-only test hosts do not expose an archive.
        if preview is None:
            preview = Starlette()
        self.legacy, self.work = preview, work
        self.models = work.state.turn_models
        self.config = work.state.onedit.config
        self.db = work.state.store.db
        from .ops_log import Operations
        self.ops = Operations(work.state.store,work.state.onedit.release)
        if self.ops.enabled and accounts and accounts.otp:
            from .ops_alerts import Alerts
            if os.getenv("GALPI_OPS_ADMINS") and "," not in os.environ["GALPI_OPS_ADMINS"]:
                self.ops.alerts = Alerts(accounts)
        work.state.store.ops = self.ops
        from .model_usage import ModelUsage
        self.usage = ModelUsage(work.state.store, institution) if self.ops.enabled and accounts else None
        work.state.store.model_usage = self.usage
        from .connectors import Registry
        self.connectors = Registry(self) if accounts else None
        if self.connectors:
            work.state.store.form_directory = self.connectors
        from .plugins import PluginHost
        self.plugins = PluginHost(self) if accounts else None
        if self.plugins:
            work.state.plugins = self.plugins
        from .daily import Daily
        self.daily = Daily(work) if accounts else None
        self.static = StaticFiles(directory="dist")
        self.versioned_assets = _versioned_assets("dist")
        self.packed_assets = precompress(self.static, self.versioned_assets)
        self.home_links = ", ".join(("</work/session?startup=1>; rel=preload; as=fetch; crossorigin",
                                     *entry_hints(self.static, self.packed_assets)))
        from . import live_proxy
        from .node import Node
        self.node = Node(work.state.store)
        if accounts:
            work.state.node = preview.state.node = self.node
        from .team_link import configured
        self.team_link = configured(self)
        if accounts:
            work.state.team_link = self.team_link
            if getattr(self.team_link, "panel", False):
                work.state.onedit.team_panel = self.team_link

        @asynccontextmanager
        async def life(_app):
            async with preview.router.lifespan_context(preview):
                # Lifespans are nested manually. Use the same encoder for
                # the history thread as for authenticated foreground requests.
                with selected():
                    async with work.router.lifespan_context(work), self.ops.running(), live_proxy.attached(self.team_link):
                        if self.connectors:
                            # Each process needs its own network availability state.
                            # OAuth revocation claims already use durable leases.
                            async with self.connectors.monitor(), self.node.running(self):
                                yield
                        else:
                            async with self.node.running(self):
                                yield

        self.lifespan = Starlette(lifespan=life)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.lifespan(scope, receive, send)
        if scope["type"] == "http" and scope["path"] in (works_auth.CALLBACK, institution_oidc.CALLBACK):
            # Strip OAuth query values before operations and ASGI access logging.
            query = QueryParams(scope.pop("query_string", b""))
            scope["query_string"] = b""
            scope = scope.copy()
            scope["galpi.works_query" if scope["path"] == works_auth.CALLBACK else "galpi.oidc_query"] = query
        if scope["type"] == "http":
            downstream = send

            async def send_protected(message):
                if message["type"] == "http.response.start":
                    # Include early refusals and the editor origin. Preserve any
                    # stricter policy supplied by an isolated frame.
                    headers = MutableHeaders(scope=message)
                    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
                    headers.setdefault("X-Content-Type-Options", "nosniff")
                    headers.setdefault("Referrer-Policy", "no-referrer")
                    if headers.get("content-type", "").lower().startswith("text/html"):
                        # Keep intermediary analytics scripts out of HTML, including editor frames.
                        policy = headers.get("Cache-Control", "private, no-store")
                        if "no-transform" not in policy.lower():
                            headers["Cache-Control"] = policy + ", no-transform"
                    if message["status"] >= 400:
                        headers.setdefault("Cache-Control", "private, no-store")
                    if scope.get("scheme") == "https":
                        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
                await downstream(message)

            send = send_protected

        rejection = await self.node.reject_or_probe(scope)
        if rejection is not None:
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1013})
            return await rejection(scope, receive, send)

        if (self.ops.enabled and scope["type"]=="http" and scope["path"].startswith("/work/")
                and not scope["path"].startswith(("/work/assets/","/work/ops"))):
            return await self.ops.observe(self.dispatch,scope,receive,send)
        return await self.dispatch(scope,receive,send)

    def _asset_sender(self, send, event, request=None):
        # Keep frame headers unchanged and never copy a URL, cookie or supplied trace.
        async def observed(message):
            if message["type"] == "http.response.start":
                status = message["status"]
                if status == 403 or 500 <= status < 600:
                    data = {}
                    if request is not None:
                        # Only a matched static manifest entry. Strip all URL parameters.
                        ref = request.headers.get("referer") or request.headers.get("origin","")
                        caller = "other" if ref else "unknown"
                        for origin, name in ((self.config.host,"host"),(self.config.editor,"editor")):
                            if ref == origin or ref.startswith(origin+"/"):
                                caller = name
                        if not ref and request.headers.get("sec-fetch-site")=="same-origin":
                            caller = "same_origin"
                        path = request.scope["path"]
                        data = dict(caller=caller, denial=request.scope.get("galpi.asset_denial"),
                                    assetPath=path, assetId=hashlib.sha256(path.encode()).hexdigest()[:12])
                    self.ops.record(event, status=status, data=data)
            await send(message)
        return observed

    async def dispatch(self,scope,receive,send):
        if self.team_link and (scope["path"].startswith(("/link/", "/r/", "/ai/live/"))
                               or scope["path"] == "/api/feature-usage"):
            hosts = [v.decode("latin-1") for k, v in scope["headers"] if k.lower() == b"host"]
            if hosts == [self.config.editor[8:]] and scope["scheme"] in ("https", "wss"):
                if self.ops.enabled and scope.get("method") == "GET" and scope["path"].startswith("/ai/live/"):
                    send = self._asset_sender(send, "live.asset.GET")
                return await self.team_link.handle(scope, receive, send)
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        return await self._dispatch_http(scope, receive, send)

    async def _dispatch_http(self, scope, receive, send):
        from .ops_diagnostics import note
        req = Request(scope, receive)
        host = req.headers.get("host", "")
        origin = scope["scheme"] + "://" + host
        path = scope["path"]
        if len(req.headers.getlist("host")) != 1:
            return await Response(status_code=400)(scope, receive, send)
        if origin == self.config.editor:
            # FrameBoundary has its own cookie, one-time ticket, CSP and operation checks.
            if self.ops.enabled and req.method == "GET" and path in self.work.state.onedit.assets:
                send = self._asset_sender(send, "editor.asset.GET", req)
            return await self.work(scope, receive, send)
        archive_path = path == "/api/demo/archive" or path.startswith("/api/demo/archive/")
        # The archive still uses its original login and protected downloads.
        # Never delegate other legacy API requests, even with a valid old guest cookie.
        if path.startswith("/api/") and not archive_path:
            headers = {"Cache-Control": "private, no-store"}
            if path == "/api/demo" and req.method == "GET":
                return await JSONResponse(dict(enabled=False, archive=True, examples=[],
                                               models=list(self.models.available())), headers=headers)(scope, receive, send)
            status = 401 if path == "/api/me" else 403
            return await JSONResponse({"detail": "login_required"}, status_code=status,
                                      headers=headers)(scope, receive, send)
        # Keep the evaluation pages and original static asset URLs.
        if not (path in {"/", "/index.html", "/work", "/about", "/about/"} or path in ASSESSMENT
                or path in READERS or path.startswith("/work/") or archive_path):
            if host == self.config.editor[8:]:
                return await Response(status_code=403)(scope, receive, send)
            if (origin == self.config.host and req.method == "GET" and
                    req.headers.get("sec-fetch-dest", "document") == "document" and
                    "text/html" in req.headers.get("accept", "") and not path.startswith("/api/")):
                # Preserve all existing archive routes and non-document responses.
                replaced = False

                async def missing_page(message):
                    nonlocal replaced
                    if message["type"] == "http.response.start" and message["status"] == 404:
                        replaced = True
                        await Response(
                            '<!doctype html><html lang="ko"><meta charset="utf-8">'
                            '<meta name="viewport" content="width=device-width,initial-scale=1">'
                            '<title>페이지를 찾을 수 없습니다 · 온AI</title><main>'
                            '<h1>페이지를 찾을 수 없습니다</h1><p>주소를 확인하거나 홈으로 돌아가세요.</p>'
                            '<a href="/">온AI 홈으로 돌아가기</a></main></html>',
                            status_code=404, media_type="text/html",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                     "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'"},
                        )(scope, receive, send)
                    if not replaced:
                        await send(message)

                return await self.legacy(scope, receive, missing_page)
            return await self.legacy(scope, receive, send)
        if origin != self.config.host:
            return await Response(status_code=403)(scope, receive, send)

        async def protect(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update({
                    "Cache-Control": "private, no-store", "CDN-Cache-Control": "no-store",
                    "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                    "X-Content-Type-Options": "nosniff", "Cross-Origin-Resource-Policy": "same-origin",
                    "Content-Security-Policy": (
                        "default-src 'self'; script-src 'self'; style-src 'self'; "
                        "img-src 'self' data: blob:; frame-src " + self.config.editor +
                        " " + self.config.host + "/work/forms/ " + self.config.host + "/work/plugin-frame/; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; form-action 'self'"
                    ),
                })
                if ((path in self.versioned_assets or path.startswith("/work/forms/local/"))
                        and message["status"] == 200
                        and req.method in ("GET", "HEAD") and "set-cookie" not in headers):
                    headers["Cache-Control"] = "private, max-age=31536000, immutable"
                if path.startswith("/work/forms/"):
                    headers["X-Frame-Options"]="SAMEORIGIN"
                    headers["Content-Security-Policy"]=(
                        "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; "
                        "worker-src 'self'; img-src 'self' data: blob:; frame-ancestors 'self'; frame-src " + self.config.editor + "; "
                        "base-uri 'none'; object-src 'none'; form-action 'none'")
                if path == "/work/ops/connectors":
                    from .connector_dashboard import CSP
                    headers["Content-Security-Policy"] = CSP
                if path in ("/work/ops/closed", "/work/ops/instructions"):
                    # Native POST forms need an Origin, even with strict cross-site privacy.
                    headers["Referrer-Policy"] = "same-origin"
                if path == "/work/ops/closed":
                    from .closed_dashboard import CSP
                    headers["Content-Security-Policy"] = CSP
                elif path == "/work/ops/instructions":
                    from .instruction_ui import CSP
                    headers["Content-Security-Policy"] = CSP
                elif path in ("/work/ops", "/work/ops/usage"):
                    from .ops_log import DASHBOARD_CSP
                    headers["Content-Security-Policy"] = DASHBOARD_CSP
                if self.team_link and path in ("/","/index.html"):
                    headers["Content-Security-Policy"] = headers["Content-Security-Policy"].replace(
                        "default-src 'self';", "default-src 'self'; connect-src 'self' "+self.config.editor+"/link/open;")
                if path in {"/about", "/about/"} or path in ASSESSMENT:
                    headers["Cache-Control"] = "private, no-store, no-transform"
                    if path in ASSESSMENT:
                        headers["Content-Security-Policy"] = ASSESSMENT_CSP
                    elif path == "/about/" and message["status"] in (200, 206, 304):
                        headers["Content-Security-Policy"] = self._guide_csp
                    else:
                        headers["Content-Security-Policy"] = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            await send(message)

        try:
            if self.plugins and path.startswith("/work/plugin-frame/"):
                response = await asyncio.to_thread(self.plugins.frame, req)
                return await response(scope, receive, send)
            if req.headers.get("sec-fetch-site") not in (None, "same-origin", "none") and (
                    req.method not in ("GET","HEAD") or req.headers.get("sec-fetch-mode") != "navigate"):
                note(scope, stage="origin", cause="cross_site")
                raise HTTPException(403)
            if req.method not in ("GET", "HEAD") and req.headers.get("origin") != origin:
                note(scope, stage="origin", cause="origin_mismatch")
                raise HTTPException(403)
            if path in {"/", "/index.html"} or path in READERS:
                response = await self.static.get_response("index.html", scope)
                if (path in {"/", "/index.html"} and self.accounts and req.method == "GET"
                        and response.status_code == 200 and req.cookies.get(ACCOUNT_COOKIE)
                        and req.cookies.get(access.COOKIE)):
                    # Hint only. The normal same-origin request still checks the
                    # current session. No identity or grant goes into the HTML.
                    response.headers["Link"] = self.home_links
            elif path in ASSESSMENT:
                if req.method not in ("GET", "HEAD"):
                    raise HTTPException(405)
                response = (RedirectResponse("/model-assessment/") if path == "/model-assessment" else
                            await self.static.get_response("model-assessment/index.html", scope))
            elif path in {"/about", "/about/"}:
                response = await self.about_response(req, scope, path)
            elif path in {"/work", "/work/"} or path in {f"/work/{m}/" for m in self.models.allowed}:
                # Existing bookmarks all lead to the same application.
                response = RedirectResponse("/?model=" + path.split("/")[2] if path.count("/") == 3 else "/")
            elif re.fullmatch(r"/work/forms/(?:index.html|assets/[\w.-]+|local/[a-f0-9]{64}/[\w.-]+)",path):
                relative = path.removeprefix("/work/")
                # Only the offline runtime has pre-compressed, immutable variants.
                kind = Path(relative).suffix
                mime = {".js":"text/javascript", ".mjs":"text/javascript",
                        ".wasm":"application/wasm", ".json":"application/json"}
                packed = relative.startswith("forms/local/") and kind in mime
                use_gzip = packed and "range" not in req.headers and encoding_allowed(req.headers,"gzip")
                response = await self.static.get_response(relative + (".gz" if use_gzip else ""),scope)
                if packed:
                    response.headers.add_vary_header("Accept-Encoding")
                    if use_gzip and response.status_code == 200:
                        response.headers["Content-Encoding"]="gzip"
                        response.headers["Content-Type"]=mime[kind]
            elif re.fullmatch(r"/work/assets/[A-Za-z0-9_.-]+", path):
                response = await asset_response(self.static, self.packed_assets, path, req)
            elif path == "/api/demo/archive/unlock":
                # The pinned preview may predate the access controls.
                response = await self.archive_unlock(req)
            else:
                grant = req.cookies.get(ARCHIVE_COOKIE, "")
                browser = req.cookies.get(access.COOKIE, "")
                try:
                    self.archive.check(grant)
                except HTTPException:
                    grant = ""
                archive_name = access.key("session", grant)
                expiry = int(grant.partition(".")[0]) + ARCHIVE_AGE if grant else 0
                account_token = req.cookies.get(ACCOUNT_COOKIE, "")
                portal = self.connectors.provider if self.connectors else None
                if portal and self.accounts:
                    name = self.accounts.session(account_token,browser,portal.fingerprint)
                    if path in (institution_oidc.CALLBACK, institution_oidc.CALLBACK+".js") and req.method=="GET":
                        name = ""
                    else:
                        name = await asyncio.to_thread(oauth_sessions.session,self.connectors,name,
                            ending=path=="/work/session" and req.method=="DELETE")
                elif self.accounts and self.institution:
                    link = self.institution.resolve(scope)
                    name = self.accounts.session(account_token, browser, link[1]) if link else ""
                elif self.accounts:
                    name = self.accounts.session(account_token, browser)
                else:
                    name = archive_name if grant else ""
                if portal and path in (institution_oidc.CALLBACK,institution_oidc.CALLBACK+".js"):
                    response = await asyncio.to_thread(oauth_sessions.callback,self,req,name)
                elif self.accounts and path in (works_auth.CALLBACK, works_auth.CALLBACK+".js"):
                    response = await asyncio.to_thread(works_auth.callback,self.work.state.store,origin,req,name)
                elif path.startswith("/work/guest/forms/"):
                    from .form_public import route
                    response = await route(self,req,name,path.removeprefix("/work/guest/forms/"))
                elif path == "/work/guest/document":
                    from .guest_actions import perform
                    response = await perform(self.team_link, req)
                elif path == "/work/guest/submission":
                    from .collection_submit import submit
                    response = JSONResponse(await submit(self.team_link, req))
                elif path == "/work/guest":
                    from .guest_edit import entry
                    response = await entry(self.team_link, req, name if self.accounts else "")
                elif path == "/work/ops/guest-entry":
                    response = await self.guest_timing(req)
                elif path in (trial_entry.PATH, trial_entry.PATH + ".js"):
                    if not self.accounts or self.institution or portal:
                        raise HTTPException(404)
                    response = await trial_entry.handle(self, req, name)
                elif account_routes.handles(path, members=self.accounts is not None):
                    response = await self.account_request(req, name, browser)
                elif path == "/work/session" and req.method == "GET":
                    response = await self.session_response(
                        name, browser, grant, archive_name, expiry, account_token,
                        startup=req.query_params.get("startup") == "1",
                    )
                elif ((path == "/work/session" and req.method == "DELETE") or
                      (path == "/api/demo/archive/lock" and req.method == "POST")):
                    if path == "/work/session" and (not name or not await asyncio.to_thread(
                            self.who, name, browser, req.headers.get("x-galpi-workspace"))):
                        raise HTTPException(401)
                    if grant:
                        await asyncio.to_thread(self.revoke, archive_name, expiry)
                    response = Response(status_code=204) if path == "/work/session" else JSONResponse({"ok": True})
                    if self.accounts and path == "/work/session":
                        if portal:
                            await asyncio.to_thread(oauth_sessions.logout,self.connectors,name,req.headers["x-galpi-workspace"])
                        else:
                            await asyncio.to_thread(self.accounts.logout, name)
                        if self.plugins:
                            self.plugins.logout(name)
                        response.delete_cookie(ACCOUNT_COOKIE, secure=True, httponly=True, samesite="strict")
                    response.delete_cookie(ARCHIVE_COOKIE, secure=True, httponly=True, samesite="strict")
                elif path == "/work/session":
                    raise HTTPException(405)
                elif path == "/work/plugins" and self.plugins:
                    response = await self.plugins.request(req, name)
                elif path in ("/work/ops/connectors", "/work/connectors"):
                    response = await self.connector_request(req, name)
                elif path in ("/work/ops","/work/ops/data","/work/ops/event",
                              "/work/ops/closed", "/work/ops/instructions", "/work/ops/usage","/work/ops/usage/data"):
                    response = await self.operations(req,name)
                elif path == "/work/model-improvement":
                    response = await self.model_improvement_request(req, name)
                elif path == "/work/privacy-notice":
                    if not self.accounts or not name:
                        raise HTTPException(401)
                    if req.method != "PUT":
                        raise HTTPException(405)
                    if not await asyncio.to_thread(self.accounts.acknowledge_privacy_notice,
                                                   name, req.headers.get("x-galpi-workspace")):
                        raise HTTPException(403)
                    response = Response(status_code=204)
                elif path == "/work/sidebar":
                    response = await self.sidebar_request(req, name, browser)
                elif archive_path:
                    if not grant or not await asyncio.to_thread(self.archive_allowed, archive_name, browser):
                        raise HTTPException(401)
                    if path.startswith("/api/demo/archive/reassessment/"):
                        if req.method != "GET":
                            raise HTTPException(405)
                        # Never serve the source archive from the public static directory.
                        position = path.rsplit("/", 1)[-1]
                        if not re.fullmatch(r"/api/demo/archive/reassessment/[WACR][1-9][0-9]?", path):
                            raise HTTPException(404)
                        source = self.archive.path.parent / "reassessment" / (position + ".json")
                        try:
                            body = await asyncio.to_thread(source.read_bytes)
                        except FileNotFoundError:
                            raise HTTPException(404) from None
                        response = Response(body, media_type="application/json")
                    else:
                        return await self.legacy(scope, receive, protect)
                else:
                    return await self._member_api(scope, receive, protect, req, path, name, browser, portal)
        except StorageUnavailable:
            note(scope,stage="storage",cause="storage_unavailable")
            response = JSONResponse({"detail": "storage_unavailable"}, status_code=503)
        except AccountError as exc:
            scope["galpi.account_error"] = exc.code
            response = JSONResponse({"detail": exc.code}, status_code=exc.status)
        except HTTPException as exc:
            response = JSONResponse({"detail": "work_access" if exc.status_code == 401 else "work_request"},
                                    status_code=exc.status_code)
        await response(scope, receive, protect)

    async def _member_api(self, scope, receive, protect, req, path, name, browser, portal):
        from .ops_diagnostics import note
        match = re.fullmatch(r"/work/([^/]+)(/api/.*)", path)
        if not match or match[1] not in self.models.allowed or match[2].startswith("/api/demo"):
            raise HTTPException(404)
        # Pin editor sessions to account storage, never to a replaceable AI route.
        storage = "offline" if self.models.closed and match[2].startswith("/api/onedit/") else match[1]
        owner = await asyncio.to_thread(
            self.who, name, browser, req.headers.get("x-galpi-workspace"), storage
        ) if name else None
        if not owner and self.models.closed and name and storage != "offline":
            # A save is followed by account metadata reads on the tab's old route.
            # Reauthenticate for document storage only. Never replay a model action.
            owner = await asyncio.to_thread(self.who, name, browser, req.headers.get("x-galpi-workspace"), "offline")
            safe_read = ((req.method == "GET" and match[2] in ("/api/me", "/api/memories", "/api/files"))
                         or (req.method == "POST" and match[2] in (
                             "/api/account/library/lookup", "/api/account/library/saved-preview")))
            if owner and not safe_read:
                note(scope,stage="dispatch",cause="model_unavailable")
                return await JSONResponse({"detail": "model_unavailable"}, status_code=403)(scope, receive, protect)
        if not owner:
            note(scope,stage="identity",cause="no_login" if not name else (
                "no_workspace" if not req.headers.get("x-galpi-workspace") else "unverified"))
            raise HTTPException(401)
        if self.models.blocks_request(match[1],match[2]):
            note(scope,stage="dispatch",cause="ai_unavailable")
            return await JSONResponse({"detail": "ai_unavailable"}, status_code=403)(scope, receive, protect)
        if portal and (path.endswith("/send") or "/references/" in path):
            await asyncio.to_thread(oauth_sessions.prepare,self.connectors,req.headers.get("x-galpi-workspace"))
        inner = dict(scope, path=match[2], raw_path=match[2].encode())
        inner.pop("galpi.verified_identity", None)
        inner["galpi.owner"] = owner
        if isinstance(owner, shared.Member) and getattr(self.team_link, "panel", None):
            owner.panel_login = name
        inner["galpi.session"] = name
        return await self.work(inner, receive, protect)

    async def model_improvement_request(self, req, name):
        if not self.accounts or not name:
            raise HTTPException(401)
        if req.method != "PUT":
            raise HTTPException(405)
        value = bytearray()
        async for chunk in req.stream():
            if len(value)+len(chunk)>5:
                raise HTTPException(400)
            value.extend(chunk)
        if value not in (b"true",b"false"):
            raise HTTPException(400)
        if not await asyncio.to_thread(self.accounts.set_improvement, name,
                                       req.headers.get("x-galpi-workspace"), value==b"true"):
            raise HTTPException(403)
        return Response(status_code=204)

    async def sidebar_request(self, req, name, browser):
        workspace = req.headers.get("x-galpi-workspace")
        if not name or not workspace:
            raise HTTPException(401)
        if req.method not in ("GET", "POST"):
            raise HTTPException(405)
        change = None
        if req.method == "POST":
            if req.headers.get("content-type", "").split(";")[0] != "application/json":
                raise HTTPException(415)
            raw = bytearray()
            async for part in req.stream():
                if len(raw) + len(part) > 16384:  # one navigation action, never a transcript
                    raise HTTPException(413)
                raw.extend(part)
            try:
                change = json.loads(raw)
            except (ValueError, RecursionError):
                raise HTTPException(400)
            if not isinstance(change, dict):
                raise HTTPException(400)
        allowed = await asyncio.to_thread(self.account_models, workspace)
        return JSONResponse(await asyncio.to_thread(
            sidebar, self.db, name, browser, workspace, allowed, change,
            req.headers.get("x-sidebar-pages"), req.headers.get("x-sidebar-focus"),
            req.headers.get("x-sidebar-cursor"), self.work.state.store))

    async def guest_timing(self, req):
        # This receipt can report one fixed event. It conveys no document,
        # account, dashboard or general-purpose operations permissions.
        from .entry_timing import EVENT, parse
        from starlette.requests import ClientDisconnect
        if not self.ops.enabled or req.method != "POST" or req.headers.get("content-type") != "application/json":
            raise HTTPException(403)
        trace = self.ops.guest_reports.take(req.headers.get("x-galpi-entry", ""))
        if not trace:
            raise HTTPException(403)
        raw = bytearray()
        try:
            async for part in req.stream():
                if len(raw) + len(part) > 1024:
                    raise HTTPException(413)
                raw.extend(part)
            item = json.loads(raw)
            if not isinstance(item, dict):
                raise ValueError()
            status, duration, values = parse(item, guest=True)
        except ClientDisconnect:
            return Response(status_code=204)
        except (TypeError, ValueError, RecursionError):
            raise HTTPException(400) from None
        self.ops.record(EVENT, trace=trace, ms=duration, status=status, data=values)
        return Response(status_code=204)

    async def connector_request(self, req, name):
        from .connectors import Problem
        from .connector_dashboard import dashboard
        from starlette.requests import ClientDisconnect
        if not self.connectors or not name:
            raise HTTPException(403)

        def identify():
            with self.db() as db:
                return access.identify(db, name)
        uid = await asyncio.to_thread(identify)
        admin = req.url.path == "/work/ops/connectors"
        if not uid:
            raise HTTPException(403)
        operation = self.connectors.admin if admin else self.connectors.user
        try:
            if admin and req.method == "GET":
                data = await asyncio.to_thread(self.connectors.admin_page, name, uid)
                return Response(await asyncio.to_thread(dashboard, uid, data), media_type="text/html")
            if req.method != "POST" or req.headers.get("x-galpi-workspace") != uid:
                raise HTTPException(403)
            if req.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                raise HTTPException(415)
            body = bytearray()
            async for chunk in req.stream():
                if len(body)+len(chunk) > (4_500_000 if admin else 65_536):
                    raise HTTPException(413)
                body.extend(chunk)
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise HTTPException(400)
            if admin and len(body)>512_000 and payload.get("action") != "discover":
                raise HTTPException(413)
            if not admin and payload.get("action") == "authorize":
                if not self.connectors.provider:
                    raise HTTPException(403)
                return await asyncio.to_thread(oauth_sessions.begin,self.connectors,name,uid,
                    payload.get("model",""),payload.get("workspace",""),payload)
            if not admin and payload.get("action") in ("aggregate","tools.call", "analyze_file", "consult_law"):
                cancelled = Event()
                job = asyncio.create_task(asyncio.to_thread(
                    self.connectors.user, name, uid, payload, cancelled=cancelled))
                try:
                    while not job.done():
                        await asyncio.wait({job}, timeout=0.25)
                        if not job.done() and await req.is_disconnected():
                            cancelled.set()
                    return JSONResponse(await job)
                finally:
                    cancelled.set()
            if not admin and payload.get("action") == "market.list":
                async with self.market_reads:
                    return JSONResponse(await asyncio.to_thread(operation, name, uid, payload))
            return JSONResponse(await asyncio.to_thread(operation, name, uid, payload))
        except Problem as error:
            return JSONResponse({"error":str(error)}, status_code=error.status)
        except (ClientDisconnect, ValueError, RecursionError):
            raise HTTPException(400) from None

    async def operations(self,req,name):
        from .ops_log import BROWSER, TRACE
        if not self.accounts or not name or not self.ops.enabled:
            raise HTTPException(403)
        accounts = self.accounts
        def identify():
            with accounts.db() as db:
                return access.identify(db,name)
        uid = await asyncio.to_thread(identify)
        if not uid:
            raise HTTPException(403)
        if req.url.path == "/work/ops/event":
            if req.method!="POST" or req.headers.get("x-galpi-workspace")!=uid:
                raise HTTPException(403)
            from starlette.requests import ClientDisconnect
            raw = bytearray()
            try:
                async for part in req.stream():
                    if len(raw)+len(part)>1536:
                        raise HTTPException(413)
                    raw.extend(part)
            except ClientDisconnect:
                # A closing tab may abandon telemetry before its body arrives.
                return Response(status_code=204)
            try:
                item=json.loads(raw)
                event, trace=item["event"],item["trace"]
                if event not in BROWSER or not TRACE.fullmatch(trace):
                    raise ValueError()
                ms=item.get("durationMs",0)
                if type(ms) not in (float,int) or not 0<=ms<=86400000:
                    raise ValueError()
                status = 503 if event in ("editor.closed", "live.drop") else 200
                asset_status = item.pop("assetStatus", None)
                retry = item.pop("retry", 0)
                if event in ("editor.timeout", "editor.previewUnsupported"):
                    status = 504 if event == "editor.timeout" else 422
                    item = {k:item[k] for k in ("hidden", "dirty") if type(item.get(k)) is bool}
                    ms = 0
                elif event == "live.startup":
                    from .entry_timing import parse
                    item["retry"] = retry
                    status, ms, item = parse(item)
                elif event == "editor.asset":
                    if type(asset_status) is not int or asset_status not in (502, 503, 504):
                        raise ValueError()
                    if type(retry) is not int or retry not in (0, 1):
                        raise ValueError()
                    status = asset_status
                    item = {"assetStatus": status, "retry": retry}
            except (ValueError,TypeError,KeyError,RecursionError):
                raise HTTPException(400) from None
            self.ops.record("browser."+event,trace=trace,ms=ms,data=item,status=status)
            return Response(status_code=204)
        if not self.ops.admin(uid):
            raise HTTPException(403)
        if req.url.path == "/work/ops/closed":
            from .closed_dashboard import handle
            return await handle(req, self, uid, name)
        if req.url.path == "/work/ops/instructions":
            from .instruction_settings import handle
            return await handle(req, self.work.state.store, uid)
        if req.method!="GET":
            raise HTTPException(403)
        try:
            if req.url.path in ("/work/ops/usage", "/work/ops/usage/data"):
                from .usage_dashboard import dashboard as usage_dashboard
                if self.usage is None:
                    raise RuntimeError("usage_disabled")
                download = req.url.path == "/work/ops/usage/data"
                usage = await asyncio.to_thread(self.usage.report, req.query_params, download=download)
                if download:
                    return await asyncio.to_thread(JSONResponse, usage)
                return Response(await asyncio.to_thread(usage_dashboard, usage, req.query_params), media_type="text/html")
            from .ops_log import TRACE_QUERY, dashboard
            trace=req.query_params.get("trace","").strip().lower()
            invalid_trace = bool(trace and not TRACE_QUERY.fullmatch(trace))
            if invalid_trace and req.url.path=="/work/ops":
                trace = ""
            hours=int(req.query_params.get("hours","24"))
            view=req.query_params.get("view","home")
            status_filter=req.query_params.get("status","all") if view=="errors" and not trace else "all"
            result=await asyncio.to_thread(self.ops.report,trace,hours,status_filter=status_filter)
            if req.url.path=="/work/ops":
                return Response(dashboard(result,trace,hours,invalid_trace=invalid_trace,
                                          view=view,status_filter=status_filter),media_type="text/html")
            return JSONResponse(result)
        except ValueError:
            raise HTTPException(400) from None
        except Exception:
            raise HTTPException(503) from None

    async def archive_unlock(self, req):
        if req.method != "POST":
            raise HTTPException(405)
        if req.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415)
        raw = bytearray()
        async for part in req.stream():
            if len(raw) + len(part) > 1024:
                raise HTTPException(413)
            raw.extend(part)
        try:
            code = ArchiveCode.model_validate_json(raw).code.strip()
        except ValueError:
            raise HTTPException(400) from None
        grant = await asyncio.to_thread(self.archive.unlock, code, self.db,
                                        req.client.host if req.client else "local")
        response = JSONResponse({"ok": True})
        response.set_cookie(ARCHIVE_COOKIE, grant, max_age=ARCHIVE_AGE,
                            secure=True, httponly=True, samesite="strict")
        return response

    def startup_profile(self, uid, grants):
        # Only these models share a library. Validate each provider binding
        # separately, and read the shared workspace catalog just once.
        models = {}
        account = None
        for model in grants:
            if model not in shared.ACCOUNT_MODELS:
                continue
            owner = shared.principal(uid, model, grants)
            try:
                models[model] = self.work.state.model_profile(owner)
            except HTTPException as exc:
                if exc.status_code not in (403, 409):
                    raise
                continue  # Leave the normal /me check to the selected model.
            if account is None:
                account = self.work.state.account_profile(owner)
        if models:
            return dict(profile=account, models=models)

    async def about_response(self, req, scope, path):
        if req.method not in ("GET", "HEAD"):
            raise HTTPException(405)
        response = (RedirectResponse("/about/") if path == "/about" else
                    await self.static.get_response("about/index.html", scope))
        if path == "/about/" and req.query_params.get("download") == "html":
            # Preserve the script-free file through HTML-rewriting proxies.
            response.headers["Content-Type"] = "application/octet-stream"
            response.headers["Content-Disposition"] = 'attachment; filename="galpi-guide.html"'
        return response

    async def session_response(self, name, browser, grant, archive_name, expiry, account_token, *, startup=False):
        details, device, renew = {}, None, False
        grants = None
        if self.accounts:
            details, renew, grants = await asyncio.to_thread(self.accounts.describe, name, browser)
            uid = details.pop("workspace")
            details["accountLogin"] = True
            if uid and self.ops.enabled:
                details["diagnostics"]=True
            if self.ops.admin(uid):
                details["operations"] = True
            if self.institution:
                details.update(institutionLogin=True, previous=False, signupDevice=False)
                if os.getenv("GALPI_CLOSED_ATTACHMENTS_APPROVED") == "1":
                    details["closedAttachmentsApproved"] = True
                renew = False
            details["archiveOpen"] = bool(grant and await asyncio.to_thread(
                self.archive_allowed, archive_name, browser))
        else:
            uid, device = (await asyncio.to_thread(self.bind, name, browser, expiry)
                           if grant else (None, None))
        if uid and self.accounts and self.accounts.otp:
            from .email_login import root
            details["manageAccounts"]=root(uid) and details["verified"]
            from .email_login import trial_remaining
            if not details["verified"] and not details["localId"] and not trial_remaining(details.get("email") or ""):
                uid=None
        # Match the libraries just checked for this request, including an empty grant.
        if grants:
            grants = self.models.visible(grants)
        allowed = grants if uid and grants is not None else self.models.available()
        if startup and uid and grants:
            # describe() validated the browser session, resolved grants and
            # ensured this account's library. Never accept a caller-supplied
            # workspace or model for this read. Do not cache the result.
            profile = await asyncio.to_thread(self.startup_profile, uid, grants)
            if profile:
                details["startup"] = profile
        if uid and getattr(self.team_link, "panel", None):
            details["liveOrigin"] = self.config.editor
        response = JSONResponse(dict(enabled=False, archive=True, examples=[],
                                     workspace=uid, version=__version__, models=list(allowed),
                                     toolBundles=bool(uid) and bundles_enabled(),
                                     modelCatalog=[m.public() for m in self.models.profiles if m.id in allowed] if uid else [],
                                     **details))
        if renew:
            self.member_cookies(response, account_token, browser, REGISTERED_AGE)
        elif device:
            response.set_cookie(access.COOKIE, device, secure=True, httponly=True,
                                samesite="strict", max_age=access.DEVICE_AGE, path="/")
        return response

    async def account_request(self, req, name, browser):
        data = await account_routes.read_payload(req)
        if self.accounts is None:
            raise HTTPException(404)
        peer = req.client.host if req.client else "local"
        action = req.url.path.rsplit("/", 1)[-1]
        channel = account_routes.channel(action, data, institution=bool(self.institution), otp=self.accounts.otp)
        if channel == "institution":
            if self.institution is None:
                raise HTTPException(403, "institution_unavailable")
            if self.connectors and self.connectors.provider:
                if data or name:
                    raise HTTPException(400)
                return await asyncio.to_thread(oauth_sessions.begin, self.connectors)
            body, session = await asyncio.to_thread(self.institution.login, self.accounts, req.scope, data, name)
        elif channel == "account":
            body, session = await asyncio.to_thread(self.accounts.handle, action, data, browser, name, peer)
        else:
            from . import email_login
            if channel == "manage":
                return JSONResponse(await asyncio.to_thread(
                    email_login.manage, self.accounts, name, data, peer, req.headers.get("x-galpi-workspace"),
                ))
            audit: dict[str, str] = {}
            req.scope["galpi.auth"] = audit
            body, session = await asyncio.to_thread(
                email_login.login, self.accounts, action, data, browser, name, peer,
                req.headers.get("user-agent", ""), audit=audit,
            )
        response = JSONResponse(body, status_code=201 if action == "register" else 200)
        if session:
            self.member_cookies(response, *session)
        return response

    @staticmethod
    def member_cookies(response, token, device, age):
        for key, value, lifetime in ((ACCOUNT_COOKIE, token, age), (access.COOKIE, device, access.DEVICE_AGE)):
            if value:
                response.set_cookie(key, value, secure=True, httponly=True, samesite="strict",
                                    max_age=lifetime, path="/")

    def bind(self, name, browser, expiry):
        with self.db() as db:
            return access.connect(db, name, browser, expiry, self.models.available())

    def account_models(self, uid):
        with self.db() as db:
            return self.models.visible(self.models.for_workspace(db,uid)) if self.accounts else self.models.available()

    def who(self, name, browser, workspace, model=None):
        """Resolve this request's workspace or model principal with one grant check."""
        if not workspace or (self.accounts and not name.startswith("work.account-session.")):
            return None
        # The account session key already binds the browser. Check that session
        # and the requested library in one snapshot, never across requests.
        joined = self.accounts is not None and model is not None
        allowed = None
        with self.db() as db:
            if joined:
                if not re.fullmatch(r"[0-9a-f]{32}", workspace):
                    return None
                library = shared.library(workspace, model)
                if self.models.account_schema and not self.models.closed:
                    # Re-read session, library and grants in one snapshot on
                    # every request. An unactivated account has no overrides.
                    row = db.execute("""SELECT s.value,a.email,g.value AS grants
                        FROM settings s JOIN users u ON u.id=?
                        LEFT JOIN galpi_accounts a ON a.workspace=? AND a.first_login IS NOT NULL
                        LEFT JOIN settings g ON a.workspace IS NOT NULL AND g.name=?
                        WHERE s.name=?""", (library, workspace, "work.models."+workspace, name)).fetchone()
                    uid = access.session_owner(row[0]) if row else None
                    if row and uid == workspace:
                        allowed = self.models.open_grants(row[1], row[2])
                else:
                    row = db.execute(
                        "SELECT s.value FROM settings s JOIN users u ON u.id=? WHERE s.name=?",
                        (library, name),
                    ).fetchone()
                    uid = access.session_owner(row[0]) if row else None
            else:
                uid = access.owner(db, name, browser)
            if not uid or uid != workspace:
                return None
            if not model:
                return uid
            # An old tab might address a model installed since its last
            # authenticated /work/session. Only the latter creates libraries.
            if allowed is None:
                allowed = self.models.for_workspace(db,uid) if self.accounts else self.models.available()
            if model not in allowed:
                return None
            if joined:
                owner = shared.principal(uid, model, allowed)
                if isinstance(owner, shared.Member) and self.connectors:
                    owner.organizations = self.connectors.organizations
                    owner.organization = self.connectors.organizations.get(uid, "")
                return owner
            library = model + "-" + uid
            if not db.execute("SELECT 1 FROM users WHERE id=?", (library,)).fetchone():
                return None
            return library

    def archive_allowed(self, name, browser):
        with self.db() as db:
            # Previously signed archive cookies keep their read access before first visit.
            return (not db.execute("SELECT 1 FROM settings WHERE name=?", (name,)).fetchone()
                    or bool(access.owner(db, name, browser)))

    def revoke(self, name, expiry):
        with self.db() as db:
            access.lock(db, name, expiry)


def create_site(*, bindings=None, skills=(), editor=None):
    """Load the pinned preview under its own namespace, with its original static tree."""
    from .core import gemma
    from .closed_env import enabled
    if enabled():
        from .closed_models import bindings as closed_bindings
        if bindings is not None or editor:
            raise ValueError("closed_installation_manages_bindings")
        bindings, editor = closed_bindings(), False
    elif editor is None:
        editor = gemma.configured() or False
    from .pg_primary import check_work_store
    check_work_store(Path(os.environ["GALPI_WORK_DATA"]))
    legacy = Path(os.environ["GALPI_PREVIEW_DIR"]).resolve(strict=True)
    # Keep the archived distribution's original layout. A standalone install
    # uses the same read-only routes from the backend bundled with this checkout.
    bundled = legacy == Path(__file__).resolve().parents[1]
    archive_package = legacy / ("galpi/backend" if bundled else "chatnext")
    spec = importlib.util.spec_from_file_location("_chatnext_preview", archive_package / "__init__.py")
    if spec is None or spec.loader is None:
        raise ValueError("invalid_preview_module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    from .backend import api
    from galpi.backend.preview import ConversationArchive
    if not os.getenv("CHATNEXT_PREVIEW_EXAMPLES") or not os.getenv("CHATNEXT_DATA") or not Config.configured():
        raise ValueError("missing_site_configuration")
    # Check both roots before binding either provider or pruning guest data.
    work_root = Path(os.environ["GALPI_WORK_DATA"])
    preview_root = Path(os.environ["CHATNEXT_DATA"])
    check_work_store(preview_root)
    if (work_root.resolve() == preview_root.resolve() or
            json.loads((work_root / ".galpi-primary").read_text())["schema"] ==
            json.loads((preview_root / ".galpi-primary").read_text())["schema"]):
        raise ValueError("separate_guest_postgres_store_required")
    # Use the current PostgreSQL backend for guests and preserve the pinned archive.
    # Preserve its destination marker without starting the legacy cloud pair
    # or reading their credentials on a closed-network installation.
    archive_binding = None if os.getenv("CHATNEXT_LOCAL_URL") else SimpleNamespace(key=api.Luna.key)
    preview = api.create_app(provider=archive_binding)
    static, = (route for route in preview.router.routes if isinstance(route, Mount) and route.path == "")
    static.app = StaticFiles(directory=legacy / "dist", html=True)
    archive = ConversationArchive(os.environ["CHATNEXT_PREVIEW_ARCHIVE"], os.environ["CHATNEXT_ARCHIVE_ACCESS_FILE"])
    # Construct the private app without using the preview environment.
    preview_file = os.environ.pop("CHATNEXT_PREVIEW_EXAMPLES")
    try:
        root = Path(os.environ["GALPI_WORK_DATA"])
        if bindings is None:
            # Preserve the pinned vault loader's call signature, without
            # touching its retired ledger or changing the evaluation factory.
            from types import ModuleType
            from .core.solar import production_provider

            def hosted_solar(budget_root, *, api_key, limit_usd):
                return production_provider(api_key=api_key)

            bridge = ModuleType(spec.name + ".solar")
            setattr(bridge, "provider", hosted_solar)
            setattr(module, "solar", bridge)
            sys.modules[bridge.__name__] = bridge
            sys.modules.pop(spec.name + ".web_models", None)
            web_models = importlib.import_module(".web_models", spec.name)
            from .core.inkling import optional as inkling
            work = private_models(root, ((LUNA,Luna()), (SOLAR,web_models.mini()), *inkling()), skills=skills, editor=editor)
        else:
            work = private_models(root, bindings, skills=skills, editor=editor)
    finally:
        os.environ["CHATNEXT_PREVIEW_EXAMPLES"] = preview_file
    return Site.members(preview, work, archive)
