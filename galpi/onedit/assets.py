"""Two allowlisted origins served by the same Galpi ASGI app. No extra listener."""
import json
import mimetypes
import os
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from galpi.backend.store import digest

COOKIE = "__Host-galpi-editor"
CSP = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "worker-src 'self' blob:; font-src 'self' data:; connect-src 'self'; "
       "base-uri 'none'; object-src 'none'; form-action 'none'; frame-ancestors ")

@dataclass(frozen=True)
class Config:
    host: str
    editor: str
    kit: Path = Path(__file__).resolve().parents[2] / ".onedit"

    def __post_init__(self):
        for s in [self.host, self.editor]:
            if (not re.fullmatch(r'https://[a-z0-9][a-z0-9.-]*(?::[1-9][0-9]{0,4})?', s)
                    or urlsplit(s).port == 443 or '..' in s):
                raise ValueError("onedit_requires_exact_https_origin")
        if urlsplit(self.host).hostname == urlsplit(self.editor).hostname:
            raise ValueError("onedit_requires_separate_editor_host")
        if self.kit.resolve().is_relative_to((Path.cwd()/'dist').resolve()):
            raise ValueError("editor_must_not_be_public")

    @classmethod
    def configured(cls):
        host = os.environ.get("GALPI_ONEDIT_HOST_ORIGIN", "")
        editor = os.environ.get("GALPI_ONEDIT_EDITOR_ORIGIN", "")
        return cls(host, editor) if host or editor else None

    def supports_forms(self, release):
        """Negotiate extensions from the same verified pair as the chat bundle."""
        try:
            stamp = Path('dist/onedit.json').read_bytes()
            if digest(stamp) != release:
                return False
            info = json.loads(stamp)
            sdk = self.kit/'releases'/info['version']/'sdk'
            manifest = (sdk/'MANIFEST.json').read_bytes()
            surface = (sdk/'schema/surface.json').read_bytes()
            if (digest(manifest) != info['sdkManifest'] or
                    digest(surface) != json.loads(manifest).get('schema/surface.json')):
                return False
            methods = json.loads(surface)['methods']
            return (methods.get('previewFormEdits', {}).get('scope') == 'form-fill-v1'
                    and methods.get('listTargets', {}).get('scope') == 'targets-v1')
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            # Only the optional capability is denied. assets() still pins and checks the runtime.
            return False

    def _form_request(self, release, method, accepts):
        """Use the hash-bound request schema. Older builds expose listTargets too."""
        try:
            stamp = Path('dist/onedit.json').read_bytes()
            if digest(stamp) != release:
                return False
            info = json.loads(stamp)
            sdk = self.kit/'releases'/info['version']/'sdk'
            manifest = (sdk/'MANIFEST.json').read_bytes()
            path = 'schema/request.schema.json'
            schema = (sdk/path).read_bytes()
            if digest(manifest) != info['sdkManifest'] or digest(schema) != json.loads(manifest)[path]:
                return False
            def supported(node):
                return (accepts(node.get('properties', {}))
                        or any(supported(branch) for branch in node.get('anyOf', [])))
            return any(r['properties'].get('method',{}).get('const') == method
                       and supported(r['properties']['params']) for r in json.loads(schema)['anyOf'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return False

    def supports_cell_ranges(self, release):
        return self._form_request(release, 'listTargets', lambda p:
                                  'cellRanges' in p.get('scope', {}).get('properties', {}))

    def supports_layout_review(self, release):
        return self._form_request(release, 'previewFormEdits', lambda p:
                                  all(p.get(k, {}).get('type')=='boolean' for k in ('layoutReview','showPreview')))

    def assets(self):
        # Pin to the SDK in the served chat build, not the last download.
        stamp = Path('dist/onedit.json').read_bytes()
        info = json.loads(stamp)
        version = info['version']
        if version not in ("2.0.0", "2.0.1", "2.0.2", "2.0.4", "2.0.5", "2.0.7", "2.0.9", "2.0.10", "2.0.17", "2.0.18", "2.0.19", "2.0.21", "2.0.26", "2.0.27", "2.0.29","2.0.30","2.0.31","2.0.32","2.1.0","2.1.1") and not re.fullmatch(r'1\.[0-9]{1,8}\.[0-9]{1,8}', version):
            raise ValueError("onedit_invalid_version")
        pair = self.kit/'releases'/version
        if pair.resolve() != self.kit.resolve()/'releases'/version or (pair/'release.json').read_bytes() != stamp:
            raise ValueError("onedit_build_mismatch")
        manifest = (pair/'sdk/sample/editor-runtime.json').read_bytes()
        if digest(manifest) != info['index']:
            raise ValueError("onedit_unverified_manifest")
        files = {}
        for name, fingerprint in json.loads(manifest)['files'].items():
            path = pair/'runtime'/name
            if not path.resolve().is_relative_to(pair.resolve()/'runtime') or path.is_symlink():
                raise ValueError("onedit_invalid_asset")
            data = path.read_bytes()
            if digest(data) != fingerprint:
                raise ValueError("onedit_unverified_runtime")
            # Keep the distribution notices locally, not as extra HTML endpoints.
            if name in ('index.html', 'asset-manifest.json') or name.startswith(('assets/', 'public/')):
                files['/ai/editor/'+name] = data
        # Only deployment tags are added. No addresses, proofs or document content in HTML.
        tags = (f'<meta name="onedit-host-origins" content="{self.host}">'
                f'<meta name="onedit-host-checked-open" content="{self.editor}">'
                '<meta name="onedit-embed-chrome" content="modern-v1">'
                '<script defer src="/galpi-frame.js"></script>')
        if version in ('1.8.1', '2.0.0', '2.0.1', '2.0.2', '2.0.4', '2.0.5', '2.0.7', '2.0.9', '2.0.10', '2.0.17', '2.0.18', '2.0.19', '2.0.21', '2.0.26', '2.0.27', '2.0.29', '2.0.30','2.0.31','2.0.32','2.1.0','2.1.1'):
            tags += '<meta name="onedit-host-save" content="request-v1">'
        if version in ("2.0.9", "2.0.10", "2.0.17", "2.0.18", "2.0.19", "2.0.21", "2.0.26", "2.0.27", "2.0.29","2.0.30","2.0.31","2.0.32","2.1.0","2.1.1"):
            tags += '<meta name="onedit-host-open" content="request-v1">'
        files['/ai/editor/'] = files.pop('/ai/editor/index.html').replace(b'</head>', tags.encode()+b'</head>', 1)
        if tags.encode() not in files['/ai/editor/']:
            raise ValueError("onedit_missing_head")
        return digest(stamp), files

# The remote origin never receives a Chat bearer. The one-use bootstrap ticket
# travels only through an origin-checked postMessage, never a referrer or query.
BOOT = """'use strict';
const host = HOST_ORIGIN;
function signal(type) { parent.postMessage({type}, host); }
if (window !== parent && location.pathname === '/galpi-connect') {
  const receive = async e => {
    if (e.source !== parent || e.origin !== host || e.data?.type !== 'galpi-admit') return;
    removeEventListener('message', receive);
    try {
      const r = await fetch('/galpi-connect', {method:'POST',credentials:'same-origin',redirect:'error',
        headers:{'content-type':'application/json'},body:JSON.stringify({ticket:e.data.ticket})});
      if (r.ok) { location.replace('/ai/editor/'); return; }
    } catch {}
    signal('galpi-denied');
  };
  addEventListener('message', receive);
  signal('galpi-pending');
} else if (window !== parent) {
  // Select the editor's existing view command once, inside the editor origin.
  // This keeps its own resize handling and leaves later user zoom choices alone.
  function initialWidth() {
    const status = document.getElementById('view-status');
    const button = document.querySelector('button[data-view-action="width"]');
    if (!status || !button) return;
    const watch = new MutationObserver(apply);
    function apply() {
      if (status.dataset.viewMode === 'width') { watch.disconnect(); return; }
      if (!button.disabled && status.dataset.viewBusy !== 'true' && Number(status.dataset.viewPages) > 0) {
        watch.disconnect();
        button.click();
      }
    }
    watch.observe(status, {attributes:true});
    watch.observe(button, {attributes:true, attributeFilter:['disabled']});
    apply();
  }
  const observer = new MutationObserver(check);
  function check() {
    const s = document.documentElement.dataset.workspaceStartup;
    if (s === 'loading') return;
    observer.disconnect();
    if (!s) initialWidth();
    signal(s ? 'galpi-denied' : 'galpi-ready');
  }
  observer.observe(document.documentElement, {attributes:true,attributeFilter:['data-workspace-startup']});
  check();
}
"""

async def body(request, limit):
    buf = bytearray()
    try:
        async for chunk in request.stream():
            if len(buf)+len(chunk) > limit:
                raise HTTPException(413, "editor_size")
            buf.extend(chunk)
    except ClientDisconnect:
        raise HTTPException(400, "editor_interrupted") from None
    return bytes(buf)

async def payload(request, limit=65_536):
    if request.headers.get("content-type","").split(";")[0] != "application/json":
        raise HTTPException(415, "editor_json")
    try:
        data = json.loads(await body(request, limit))
        if isinstance(data,dict):
            return data
    except (ValueError, RecursionError):
        pass
    raise HTTPException(422, "editor_json")

class FrameBoundary:
    def __init__(self, app, bridge):
        self.app, self.bridge = app, bridge
        self.config = bridge.config
        # The verified print-capable editor renders its own same-origin srcdoc.
        policy = CSP
        if b'name="onedit-host-open"' in bridge.assets.get('/ai/editor/', b''):
            policy = "frame-src 'self'; " + policy
        self.headers = {"Content-Security-Policy": policy+self.config.host,
                        "X-Content-Type-Options": "nosniff", "Cache-Control":"no-store",
                        "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy":"same-origin",
                        "Permissions-Policy":"camera=(), microphone=(), geolocation=()"}
        self.boot = BOOT.replace('HOST_ORIGIN', json.dumps(self.config.host))

    async def frame(self, req):
        path, method = req.url.path, req.method
        if req.url.query:
            # The editor pins WASM/fonts by hash and isolates the JS glue by nonce.
            # Neither parameter participates in path selection.
            query = req.url.query
            if method != 'GET' or path not in self.bridge.assets or not (
                (path.endswith(('.wasm','.woff2','.woff','.ttf','.otf')) and
                 query == "rhwp-sha256="+digest(self.bridge.assets[path]))
                or (path.endswith('-rhwp.js') and re.fullmatch(
                    r'ui-runtime=[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}',query))
            ):
                raise HTTPException(404)
        if path == '/galpi-connect' and method=='GET':
            return HTMLResponse('<!doctype html><html lang="ko"><head><meta charset="utf-8">'
                                '<script defer src="/galpi-frame.js"></script></head><body></body></html>')
        if path == '/galpi-frame.js' and method=='GET':
            return Response(self.boot, media_type='text/javascript')
        cookie = req.cookies.get(COOKIE, '')
        if method=='POST':
            if req.headers.get('origin') != self.config.editor:
                raise HTTPException(403)
            if path == '/galpi-connect':
                key = self.bridge.admit((await payload(req,512)).get("ticket"),cookie)
                result = Response(status_code=204)
                result.headers["set-cookie"] = (f"{COOKIE}={key}; Secure; Path=/; HttpOnly; "
                                                "SameSite=None; Partitioned")
                return result
            if path=='/api/onedit-ai/authorize':
                return JSONResponse({"allowed": self.bridge.authorize(await payload(req),cookie)})
        if method == 'GET' and path in self.bridge.assets:
            if not self.bridge.has_asset_grant(cookie):
                raise HTTPException(403)
            mime = mimetypes.guess_type(path)[0] if path != '/ai/editor/' else 'text/html'
            return Response(self.bridge.assets[path], media_type=mime or 'application/octet-stream')
        raise HTTPException(404)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http","websocket"):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            from starlette.datastructures import Headers
            if scope['scheme']=='wss' and 'https://'+Headers(scope=scope).get('host','')==self.config.host:
                return await self.app(scope,receive,send)
            await send({"type":"websocket.close","code":1008})
            return
        req = Request(scope, receive)
        origin = req.url.scheme + '://' + req.headers.get('host','')
        if origin == self.config.editor:
            try:
                res = await self.frame(req)
            except HTTPException as exc:
                res = (JSONResponse({"allowed":False}) if req.url.path=='/api/onedit-ai/authorize'
                       else Response(status_code=exc.status_code))
            res.headers.update(self.headers)
            return await res(scope,receive,send)
        if origin != self.config.host:
            return await Response(status_code=403)(scope,receive,send)
        if req.url.path.startswith('/api/onedit/') and req.method!='GET' and req.headers.get('origin')!=origin:
            return await Response(status_code=403)(scope,receive,send)
        async def protect(message):
            if message['type']=='http.response.start':
                if req.url.path in ('/','/index.html'):
                    value = (f"frame-src {self.config.editor}; frame-ancestors 'none'; object-src 'none'; "
                             "base-uri 'none'; script-src 'self'; connect-src 'self'")
                    message['headers'].append((b'content-security-policy',value.encode()))
                if req.url.path.startswith('/api/onedit/'):
                    message['headers'].append((b'cache-control',b'no-store'))
            await send(message)
        await self.app(scope, receive, protect)
