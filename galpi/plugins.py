"""Account-bound plugin library and short-lived, opaque-origin static app frames."""
import asyncio
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
from threading import BoundedSemaphore, Event, Lock
from time import monotonic

from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.datastructures import UploadFile
from starlette.responses import JSONResponse, Response

from .accounts import COOKIE as ACCOUNT_COOKIE
from .plugin_service import Session, Service
from . import market_access, native_plugins, plugin_admin, plugin_compat, plugin_examples, plugin_saved_work, tool_market_store
from . import plugin_package as package, plugin_store as store, web_access

PREFIX = "/work/plugin-frame/"
LIFETIME = 30 * 60
MAX_CACHE = 128 * 1024 * 1024
_WORK_CLIENT = b'<script>' + Path(__file__).with_name('plugin_work.js').read_bytes() + b'</script>'
_SERVICE_CLIENT = Path(__file__).with_name("plugin_fetch.js").read_bytes()
_SERVICE_SLOTS = BoundedSemaphore(8)
_DENIED = "이 내부 서비스의 이용 대상과 연결 설정을 확인하세요."


def _describe(service):
    fields = dict(name=service.name, url=service.url, login=bool(service.login), apis=service.apis)
    if service.revision:
        fields["revision"] = service.revision
    if service.login:
        fields["loginUrl"] = service.login["endpoint"]
    return fields


def _work_handles(uid, item, history, principal, upstream, network, mode):
    """Only opaque tab identifiers are returned to the browser. Keep the account target private."""
    key, versions = history
    binding = []
    if upstream:
        app = upstream.service
        # File profiles have no activation revision. Bind them to the actual
        # login, API and pinned routes, including trusted certificate bytes.
        binding.append(app.revision or [app.login, app.assets, app.apis,
            [app.network.fingerprint(url) for url in sorted(app.endpoints)]])
    elif item["kind"] == "url":
        binding.append(network.fingerprint(item["url"]))

    def handle(version):
        scope = [uid, item["id"], version, key, principal, *binding]
        return sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()

    # Match static packages to one another. A URL handoff also requires the
    # same entry point, service policy, login mode and authenticated user.
    identity = [uid, item["id"], item.get("url"), mode, principal, *binding]
    target = plugin_saved_work.Target(item["id"], item["name"], item["version"], key,
        sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest())
    return target, dict(resume=handle(item["version"]),
                        previousWork=[dict(version=v, resume=handle(v)) for v in versions])


def _client(url):
    # Insert exactly one JSON string, never credentials or response data.
    arg = json.dumps(url).replace("<", r"\u003c").encode("ascii")
    return b"<script>" + _SERVICE_CLIENT + b"(" + arg + b");</script>"


# A fresh channel for every request. The parent checks the actual sending window,
# never an app-supplied account, version or run id. No API keys enter this frame.
_SDK = b"""<script>
Object.defineProperty(window,"galpi",{value:Object.freeze({
  permissions:Object.freeze(__GALPI_GRANTED__),
  call(method,args={}){
    return new Promise((resolve,reject)=>{
      const channel=new MessageChannel();
      channel.port1.onmessage=({data})=>{
        channel.port1.close();
        if(data.ok)resolve(data.value);
        else reject(new Error(data.error));
      };
      parent.postMessage({type:"galpi.plugin.v1",method,args},"*",[channel.port2]);
    });
  }
})});
</script>"""
_DOCTYPE = re.compile(rb"^(?:\xef\xbb\xbf)?\s*(?:<!doctype\s+html[^>]*>)?", re.I)


@dataclass(frozen=True, repr=False)
class Run:
    session: str
    uid: str
    item: dict | None
    files: dict[str, bytes]
    size: int
    expires: float
    upstream: Session | None = None
    preview: tuple[str, int, int] | None = None
    review: tuple[str, int, int] | None = None
    target: plugin_saved_work.Target | None = None
    started: Event = field(default_factory=Event)


def _identity(db, name, uid):
    if not name or not uid or web_access.identify(db, name) != uid:
        raise HTTPException(403, "로그인을 다시 확인하세요.")


async def _read(req):
    data: dict
    mime = req.headers.get("content-type", "").partition(";")[0].lower()
    if mime == "application/json":
        raw = bytearray()
        async for chunk in req.stream():
            if len(raw) + len(chunk) > 512 * 1024:
                raise HTTPException(413, "요청이 너무 큽니다.")
            raw.extend(chunk)
        data = json.loads(raw)
        if len(raw) > 128 * 1024 and (not isinstance(data, dict) or data.get("action") not in ("sheet.write","work")):
            raise HTTPException(413)
        if not isinstance(data, dict) or data.get("action") in ("preview", "create", "publish", "sheet.read"):
            raise HTTPException(400)
        return data, b""
    if mime != "multipart/form-data":
        raise HTTPException(415)

    async def limited():
        size = 0
        async for chunk in req.stream():
            size += len(chunk)
            if size > package.MAX_UPLOAD + 64 * 1024:
                raise MultiPartException("upload limit")
            yield chunk

    form = await MultiPartParser(req.headers, limited(), max_files=1, max_fields=14, max_part_size=8192).parse()
    try:
        file = form.get("file")
        data = {k: v for k, v in form.items() if isinstance(v, str)}
        if data.get("action") not in ("create", "preview", "publish", "sheet.read"):
            raise HTTPException(400)
        data["permissions"] = json.loads(data.get("permissions", "[]"))
        if "credentials" in data:
            data["credentials"] = json.loads(data["credentials"])
        if data["action"] == "publish":
            for key in ("version", "latest"):
                data[key] = int(data.get(key, ""))
            data["confirm"] = data.get("confirm") == "true"
        return data, await file.read() if isinstance(file, UploadFile) else b""
    finally:
        await form.close()


class _Directory:
    """Request-scoped view. Never mutate shared file routes or grant API/MCP access."""
    def __init__(self, host, db):
        apps, reserved = plugin_admin.profiles(db, host.site.connectors)
        self.apps: dict[str, Service] = {**apps, **host.apps}
        self.reserved = reserved | host.reserved
        self.orgs = host.orgs
        self.network = host.network

    def allowed(self, uid, url):
        if not url:
            return True
        app = self.apps.get(url)
        if app:
            return app.allowed(uid, self.orgs.get(uid))
        return self.network.internal(url) and url not in self.reserved

    def require(self, uid, url, previous):
        current = self.apps.get(url)
        if current is previous or (current and previous and current.revision
                                   and current.revision == previous.revision):
            if self.allowed(uid, url):
                return
        raise HTTPException(403, _DENIED)


class PluginHost:
    """The only public surface of a frame ticket is its own static package."""
    def __init__(self, site):
        self.site = site
        self.orgs = site.connectors.organizations
        self.network = site.connectors.network
        self.apps = site.connectors.configuration.web_apps
        self.reserved = frozenset(address for app in self.apps.values() for address in app.endpoints)
        self._runs: dict[str, Run] = {}
        self._lock = Lock()

    def review_preview(self, name, uid, key, version: int, revision: int, files):
        """An operator may inspect the submitted static package without installing it."""
        return self._issue(name, uid, None, files, None, None, None, review=(key, version, revision))

    def _issue(self, session, uid, item, files, upstream, preview, work, *, review=None):
        now = monotonic()
        key = secrets.token_urlsafe(32)
        size = sum(map(len, files.values()))
        with self._lock:
            self._runs = {k: r for k,r in self._runs.items() if r.expires > now}
            # Bound both abandoned previews and total memory in this worker.
            mine = [k for k,r in self._runs.items() if r.uid == uid]
            mine.sort(key=lambda k: self._runs[k].item is not None)
            for old in mine[:-5]:
                del self._runs[old]
            if len(self._runs) >= 512 or sum(r.size for r in self._runs.values()) + size > MAX_CACHE:
                raise HTTPException(503, "실행 중인 앱이 많습니다. 잠시 후 다시 시도하세요.")
            self._runs[key] = Run(session, uid, item, files, size, now + LIFETIME, upstream, preview,
                                  review=review, target=work[0] if work else None)
        ticket: dict = {"src": PREFIX + key + "/index.html", "run": key}
        if work:
            ticket.update(work[1])
        if upstream:
            ticket["service"] = _describe(upstream.service)
        return ticket

    def release_review(self, name, uid, key):
        with self._lock:
            run = self._runs.get(key) if isinstance(key, str) else None
            if run and run.review and run.uid == uid and run.session == name:
                del self._runs[key]

    def _forget(self, key):
        with self._lock:
            self._runs.pop(key, None)

    def logout(self, name):
        with self._lock:
            self._runs = {k: r for k, r in self._runs.items() if r.session != name}

    def _lookup(self, key):
        with self._lock:
            run = self._runs.get(key) if isinstance(key, str) else None
            if not run or run.expires <= monotonic():
                raise HTTPException(410, "실행 시간이 지났습니다. 플러그인을 다시 여세요.")
            return run

    def _authorize(self, db, run):
        _identity(db, run.session, run.uid)
        if run.review:
            from .connectors import Problem
            from .market_review import check_preview
            try:
                registry = self.site.connectors
                if registry.market_admin(db, run.session, run.uid) != "root":
                    org = self.orgs.get(run.uid)
                    if not db.execute("""SELECT 1 FROM galpi_market WHERE kind='plugin' AND source=?
                          AND org=? AND coalesce(plugin_review->>'org',org)=?""",
                          (run.review[0], org, org)).fetchone():
                        raise Problem("담당 범위를 확인하세요.", 403)
                check_preview(db, *run.review)
            except Problem as exc:
                raise HTTPException(403, "심사 권한과 버전을 다시 확인하세요.") from exc
        if run.preview:
            edition = store.preview(db, run.uid, self.orgs, *run.preview)
            if edition["address"] and not run.upstream:
                _Directory(self, db).require(run.uid, edition["address"], None)
        if run.upstream:
            app = run.upstream.service
            _Directory(self, db).require(run.uid, app.url, app)
        elif run.item and run.item.get("url"):
            _Directory(self, db).require(run.uid, run.item["url"], None)
        if run.item:
            store.authorize(db, run.uid, self.orgs, run.item["id"], run.item["version"],
                            grant=run.item["_grant"])

    def permission(self, db, uid, key, method, name=None):
        run = self._lookup(key)
        if (not run.item or run.uid != uid or (name is not None and name != run.session)
                or method not in run.item["permissions"]):
            raise HTTPException(403, "이 앱에 허용되지 않은 기능입니다.")
        self._authorize(db, run)
        return run.item

    def authorize_document(self, db, uid, run, name=None):
        self.permission(db, uid, run, "document.propose", name)

    def _service(self, name, uid, data):
        key = data.get("run")
        run = self._lookup(key)
        if (not run.upstream or name != run.session or uid != run.uid
                or data.keys() - {"action", "run", "url", "method", "body", "approved"}):
            raise HTTPException(403, _DENIED)
        method = data.get("method")
        if method not in ("GET", "POST") or (method == "POST" and (not run.item or data.get("approved") is not True)):
            raise HTTPException(403, "실행 중인 앱에서 보낼 내용을 먼저 확인하세요.")
        # No open transaction across the intranet request. Sharing, installation,
        # and the browser session must still be valid before returning the result.
        with self.site.db() as db:
            self._authorize(db, run)
        if not _SERVICE_SLOTS.acquire(blocking=False):
            raise HTTPException(503, "내부 서비스가 사용 중입니다. 잠시 후 다시 시도하세요.")
        try:
            result = run.upstream.request(run.upstream.service.network, method, data.get("url"), data.get("body"))
        except HTTPException as exc:
            if exc.status_code == 401:
                self._forget(key)
            raise
        finally:
            _SERVICE_SLOTS.release()
        if self._lookup(key) is not run:
            raise HTTPException(403, _DENIED)
        with self.site.db() as db:
            self._authorize(db, run)
        if result["status"] == 401:
            self._forget(key)
        return result

    def _dispatch(self, name, uid, data, content):
        action = data.get("action")
        if action in ("sheet.read", "sheet.write"):
            from . import plugin_sheets
            with self.site.db() as db:
                _identity(db, name, uid)
                self.permission(db, uid, data.get("run"), action, name)
            if action == "sheet.read":
                return plugin_sheets.read(content, data.get("format"), data.get("index"))
            return plugin_sheets.write(data.get("rows"), data.get("format"), data.get("types"))
        if action == "service":
            return self._service(name, uid, data)
        connecting = bool(data.keys() & {"credentials", "serviceUrl", "serviceRevision"})
        if connecting and action not in ("run", "preview", "preview-release"):
            raise HTTPException(400, _DENIED)
        item = preview = None
        with self.site.db() as db:
            _identity(db, name, uid)
            if action == "example":
                return plugin_examples.example(data.get("kind"))
            if action in ("release", "check"):
                key = data.get("run")
                if not isinstance(key, str):
                    raise HTTPException(400)
                with self._lock:
                    run = self._runs.get(key)
                    valid = run and run.uid == uid and run.session == name
                    if action == "release":
                        if valid:
                            del self._runs[key]
                        return True
                if (not valid or not run or not (run.item or run.preview or run.review)
                        or run.expires <= monotonic()):
                    return False
                try:
                    self._authorize(db, run)
                except HTTPException as exc:
                    if isinstance(exc, store.Blocked) and data.get("explain") is True:
                        return dict(blocked=True)
                    if exc.status_code in (403, 404, 409, 410):
                        return False
                    raise
                return True
            if action == "authorize":
                self.permission(db, uid, data.get("run"), data.get("method"), name)
                if data.get("method")=="sheet.read" and data.get("policy") is True:
                    from .market_access import sheet_policy
                    return dict(sheet=sheet_policy(db,self.orgs.get(uid,"")))
                return True
            if action == "work":
                if data.get("method") in ("save", "rename", "delete"):
                    db.execute("BEGIN IMMEDIATE")
                    _identity(db, name, uid)
                target = None
                if "run" in data:
                    run = self._lookup(data["run"])
                    if not run.target or run.uid != uid or run.session != name:
                        raise HTTPException(403, _DENIED)
                    self._authorize(db, run)
                    if run.upstream:
                        # Check local login expiry without making an HTTP request.
                        run.upstream.headers(run.upstream.service.url)
                    target = run.target
                return plugin_saved_work.manage(db, uid, data, target)
            if action == "personal":
                if data.get("method") in ("delete", "restore"):
                    db.execute("BEGIN IMMEDIATE")
                    _identity(db, name, uid)
                # Account-owned records remain accessible even without an app or a live grant.
                return store.personal(db, uid, self.orgs, data, allow_url=_Directory(self, db).allowed)
            if action == "storage":
                db.execute("BEGIN IMMEDIATE")
                item = self.permission(db, uid, data.get("run"), "storage", name)
                return store.data(db, uid, self.orgs, item["id"], item["version"],
                                  data.get("method"), data.get("args"))
            if action == "open-native":
                # A host action only opens a named dialog. It receives no
                # frame, ticket, storage grant, file IDs or model privileges.
                if set(data) != {"action", "id", "version"}:
                    raise HTTPException(400, "플러그인과 버전을 확인하세요.")
                if market_access.recovering(db) or not hasattr(self.site.work.state, "onedit"):
                    raise HTTPException(403, "현재 사용할 수 없는 플러그인입니다.")
                app = next((p for p in native_plugins.registered(db, uid)
                            if p["id"] == data["id"] and p["installed"]), None)
                if not app or app["version"] != data["version"]:
                    raise HTTPException(409, "플러그인 등록 상태나 버전이 변경됐습니다. 업무도구에서 다시 확인하세요.")
                tool_market_store.record_use(db, uid, "plugin", app["id"])
                return {k: app[k] for k in ("id", "operation", "version")}
            if action == "list":
                directory = _Directory(self, db)
                catalog = store.catalog(db, uid, self.orgs, allow_url=directory.allowed)
                if hasattr(self.site.work.state, "onedit"):
                    catalog["native"] = [p for p in native_plugins.registered(db, uid) if p["installed"]]
                catalog["services"] = [dict(name=app.name, url=url, login=bool(app.login))
                                       for url, app in directory.apps.items() if directory.allowed(uid, url)]
                return catalog
            if action == "run":
                item, content = store.resolve(db, uid, self.orgs, data.get("id"), data.get("version"))
                kind = item["kind"]
            elif action in ("preview-release", "compatibility"):
                # A published package can be tried before installation. Keep
                # run.item empty to withhold bridge, draft, storage and POST.
                edition = store.preview(db, uid, self.orgs, data.get("id"), data.get("version"), content=True)
                preview = (edition["id"], edition["version"], edition["block_revision"])
                kind, content = edition["kind"], edition["content"]
            elif action in ("preview", "create", "publish"):
                kind = data.get("kind")
            elif action in ("share", "people", "add", "remove", "delete", "switch", "restore"):
                if action != "people":
                    db.execute("BEGIN IMMEDIATE")
                    _identity(db, name, uid)
                return store.change(db, uid, self.orgs, data, allow_url=_Directory(self, db).allowed)
            else:
                raise HTTPException(400, "지원하지 않는 요청입니다.")

            directory = _Directory(self, db) if kind == "url" else None

        if action == "compatibility":
            # This is a read-only check. Never fetch a service, log in, issue
            # a frame or count usage while the user is comparing versions.
            if preview is None:
                raise HTTPException(403, _DENIED)
            if directory:
                address, _ = package.url_reference(content)
                if not directory.allowed(uid, address):
                    raise HTTPException(403, _DENIED)
                return dict(issues=[], restoreScope="unknown")
            files = package.files(None,kind,bytes(content))
            result = dict(issues=plugin_compat.inspect_files(files,sharing=True),
                          restoreScope=plugin_compat.restore_scope(files))
            with self.site.db() as db:
                _identity(db,name,uid)
                store.preview(db,uid,self.orgs,*preview)
            return result

        # Never hold a DB transaction while expanding an archive or reading a pinned site.
        if not item and not preview:
            address = data.get("url", "")
            profile = directory.apps.get(address) if directory and isinstance(address, str) else None
            content = package.prepare(profile.network if profile else self.network, kind, content, address)
        url, mode = package.url_reference(content) if directory else ("", "static")
        if directory and not directory.allowed(uid, url):
            raise HTTPException(403, _DENIED)
        app = directory.apps.get(url) if directory else None
        if mode != "static" and (not app or (mode == "login" and not app.login)):
            raise HTTPException(403, _DENIED)
        if connecting and (not app or data.get("serviceUrl") != url or data.get("serviceRevision", "") != app.revision
                           or not isinstance(data.get("credentials"), dict)):
            raise HTTPException(409, "내부 서비스 연결 정보를 다시 확인하세요.")
        if action in ("create", "publish"):
            if app:
                content = package.service_reference(url, bool(app.login))
            with self.site.db() as db:
                db.execute("BEGIN IMMEDIATE")
                _identity(db, name, uid)
                if directory:
                    _Directory(self, db).require(uid, url, app)
                save = store.publish if action == "publish" else store.create
                return save(db, uid, self.orgs, data, content)
        upstream = None
        principal = ""
        if app:
            if not connecting:
                return {"login": _describe(app)}
            if not _SERVICE_SLOTS.acquire(blocking=False):
                raise HTTPException(503, "내부 서비스가 사용 중입니다. 잠시 후 다시 시도하세요.")
            try:
                principal = data["credentials"].get("username", "")
                upstream = app.login_user(app.network, data.pop("credentials"))
                files = package.files(app.network, kind, url.encode("utf-8"), session=upstream)
            finally:
                _SERVICE_SLOTS.release()
        else:
            files = package.files(self.network, kind, content, reserved=directory.reserved if directory else frozenset())
        work = None
        with self.site.db() as db:
            _identity(db, name, uid)
            if item:
                store.authorize(db, uid, self.orgs, item["id"], item["version"], grant=item["_grant"])
                work = _work_handles(uid, item, store.work_history(db, uid, item), principal, upstream, self.network, mode)
            if preview:
                store.preview(db, uid, self.orgs, *preview)
            if directory:
                _Directory(self, db).require(uid, url, app)
        # Inspect only the already isolated preview package, never a normal launch.
        issues = plugin_compat.inspect_files(files, remote=kind == "url", sharing=kind != "url") if not item else None
        ticket = self._issue(name, uid, item, files, upstream, preview, work)
        if issues is not None:
            ticket["issues"] = issues
            ticket["restoreScope"] = plugin_compat.restore_scope(files)
        return ticket

    async def request(self, req, name):
        uid = req.headers.get("x-galpi-workspace")
        if not name or not uid or req.method != "POST":
            raise HTTPException(403)

        def check():
            with self.site.db() as db:
                _identity(db, name, uid)
        await asyncio.to_thread(check)
        try:
            data, content = await _read(req)
            result = await asyncio.to_thread(self._dispatch, name, uid, data, content)
            if isinstance(result, dict) and result.get("service") and "run" in result:
                asyncio.get_running_loop().call_later(LIFETIME, self._forget, result["run"])
            return JSONResponse(result, headers={"Cache-Control": "private, no-store"})
        except HTTPException as exc:
            return JSONResponse({"error":exc.detail}, status_code=exc.status_code)
        except MultiPartException:
            return JSONResponse({"error":"업로드할 파일과 용량을 확인하세요."}, status_code=400)
        except (ValueError, TypeError, RecursionError) as exc:
            # Only controlled application messages, never a URL, storage path or parser output.
            message = str(exc) if type(exc) is ValueError and re.match("[가-힣]", str(exc)) else "입력값과 앱 파일을 확인하세요."
            return JSONResponse({"error":message}, status_code=400)

    def frame(self, req):
        # Subresources are credentialless from an opaque origin. The random path
        # identifies one short-lived package, never an API or a logged-in principal.
        key, _, path = req.url.path.removeprefix(PREFIX).partition("/")
        dest = req.headers.get("sec-fetch-dest")
        if (req.method != "GET" or not path or dest not in
                ("iframe", "script", "style", "font", "image", "audio", "video", "track", "empty", "manifest")):
            raise HTTPException(403)
        run = self._lookup(key)
        if dest == "iframe":
            if path != "index.html" or req.headers.get("sec-fetch-site") != "same-origin":
                raise HTTPException(403)
            if not secrets.compare_digest(run.session, self.site.accounts.session(
                    req.cookies.get(ACCOUNT_COOKIE, ""), req.cookies.get(web_access.COOKIE, ""),
                    self._binding(req))):
                raise HTTPException(403)
        elif req.headers.get("origin", "null") != "null" or (run.upstream and path == "index.html"):
            raise HTTPException(403)
        prefix = PREFIX + key + "/"
        with self.site.db() as db:
            self._authorize(db, run)
            try:
                body, mime = package.resource(run.files, path, prefix)
            except ValueError:
                raise HTTPException(404) from None
            # Only a successfully served installed app counts. Ticket issuance,
            # previews, subresources and reloading the same frame never count.
            if dest == "iframe" and run.item:
                with self._lock:
                    first = not run.started.is_set()
                    run.started.set()
                if first:
                    tool_market_store.record_use(db, run.uid, "plugin", run.item["id"])
        if dest == "iframe":
            # Only the service entry page can use the host's authenticated relay.
            client = _client(run.upstream.service.url) if run.upstream else b""
            if run.item:
                client += _WORK_CLIENT
                if run.item["permissions"]:
                    grants = json.dumps(sorted(store.PERMISSIONS.intersection(run.item["permissions"])))
                    client += _SDK.replace(b"__GALPI_GRANTED__", grants.encode("ascii"))
            if client:
                body = _DOCTYPE.sub(lambda m: m[0] + client, body, count=1)
        host = self.site.config.host
        base = host + prefix
        policy = (
            f"default-src 'none'; sandbox allow-scripts; frame-ancestors {host}; "
            "base-uri 'none'; form-action 'none'; frame-src 'none'; object-src 'none'; worker-src 'none'; "
            f"script-src 'unsafe-inline' {base}; style-src 'unsafe-inline' {base}; "
            f"img-src data: blob: {base}; font-src data: {base}; media-src blob: data: {base}; "
            f"connect-src {base}; manifest-src 'none'"
        )
        return Response(body, media_type=mime, headers={
            "Content-Security-Policy": policy, "Cache-Control": "private, no-store",
            "CDN-Cache-Control":"no-store", "Referrer-Policy":"no-referrer",
            "X-Content-Type-Options":"nosniff", "X-DNS-Prefetch-Control":"off",
            "Access-Control-Allow-Origin":"null", "Cross-Origin-Resource-Policy":"cross-origin",
            "Permissions-Policy":"camera=(), microphone=(), geolocation=(), payment=(), usb=(), "
                                 "display-capture=(), clipboard-read=(), clipboard-write=(), fullscreen=()",
        })

    def _binding(self, req):
        if not self.site.institution:
            return ""
        link = self.site.institution.resolve(req.scope)
        if not link:
            raise HTTPException(403)
        return link[1]
