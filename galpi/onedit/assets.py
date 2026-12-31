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
from galpi.web_assets import editor_response

LIVE_KITS: dict[str, dict[str, str]] = json.loads(Path(__file__).with_name("live-kits.json").read_bytes())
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
        if version not in ("2.0.0", "2.0.1", "2.0.2", "2.0.4", "2.0.5", "2.0.7", "2.0.9", "2.0.10", "2.0.17", "2.0.18", "2.0.19", "2.0.21", "2.0.26", "2.0.27", "2.0.29","2.0.30","2.0.31","2.0.32",*LIVE_KITS) and not re.fullmatch(r'1\.[0-9]{1,8}\.[0-9]{1,8}', version):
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
        if version in ('1.8.1', '2.0.0', '2.0.1', '2.0.2', '2.0.4', '2.0.5', '2.0.7', '2.0.9', '2.0.10', '2.0.17', '2.0.18', '2.0.19', '2.0.21', '2.0.26', '2.0.27', '2.0.29', '2.0.30','2.0.31','2.0.32',*LIVE_KITS):
            tags += '<meta name="onedit-host-save" content="request-v1">'
            # The personal runtime checks the authenticated edit/save grants.
            # Team frames have a separate entry point and keep their own controls.
            if version in LIVE_KITS and tuple(map(int, version.split("-")[0].split("."))) >= (2, 2, 9):
                tags += '<meta name="onedit-host-document-bar" content="external-v1">'
        if version in ("2.0.9", "2.0.10", "2.0.17", "2.0.18", "2.0.19", "2.0.21", "2.0.26", "2.0.27", "2.0.29","2.0.30","2.0.31","2.0.32",*LIVE_KITS):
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
  const liveFrame = location.pathname === '/ai/live/';
  // The host owns the save button and its status. Keep the file menu,
  // shortcuts, download verification, failures and pending changes intact.
  // These are presentation changes only. SDK and server enforce read access.
  const chromeStyle = document.createElement('style');
  if (liveFrame) {
    chromeStyle.textContent = `
      body[data-live-host-save] #save, #co-directory #co-sync-number {display:none!important}
      #co-directory:has(#co-sync-number:not([hidden]))::after {
        content:"현재 문서를 함께 보고 있는 참여자입니다.";
        display:block; padding:6px 0; font-size:12px; line-height:1.5; word-break:keep-all
      }
    `;
  } else if (location.pathname === '/ai/editor/') {
    chromeStyle.textContent = `
      #workspace-save-state:is([data-state="dirty"],[data-state="clean"]),
      html[data-galpi-reader] :is(#main-menu,#format-bar) {display:none!important}
    `;
    // Only a dedicated viewer, after a read-only open receipt, requests
    // compact layout. A document cannot select it via query or fragment.
    addEventListener('message', function compact(event) {
      if (event.source !== parent || event.origin !== host || event.data?.type !== 'galpi-reader-ready') return;
      removeEventListener('message', compact);
      document.documentElement.setAttribute('data-galpi-reader','');
      dispatchEvent(new Event('resize'));
    });
  }
  document.head.append(chromeStyle);
  let rememberFontSetup;
  if (liveFrame) {
    // Onedit owns the transport. This marker only selects the order of
    // admission and connection after the trusted host grants access.
    const transport = document.head.querySelector('meta[name="galpi-live-transport"]');
    if (transport?.content === 'parallel-redeem-v1') {
      const activate = e => {
        if (e.source !== parent || e.origin !== host || e.data?.type !== 'galpi-live-admitted') return;
        removeEventListener('message', activate);
        transport.name = 'onedit-live-transport';
      };
      addEventListener('message', activate);
    }
    signal('galpi-live-boot');
    // Mirror the editor's Regular face aliases. Never enumerate local fonts,
    // send names to the host, or substitute a different face for the document.
    const names = new Map([
      ['public/fonts/HANBatang.woff', ['함초롬바탕','함초롬 바탕','HCR Batang','HCRBatang']],
      ['public/fonts/HCRDotum.woff', ['함초롬돋움','함초롬 돋움','HCR Dotum','HCRDotum']],
    ]);
    // Preloading bypasses the SDK's verified font cache. After this exact
    // public bundle has started once let the SDK check the cache first.
    // The hint contains only release hashes; it never supplies font bytes
    // or changes signature checks, and a cache miss still fetches normally.
    const fonts = [...document.querySelectorAll('meta[name="galpi-live-font"]')].filter(
      t=>names.has(t.dataset.file) && /^[a-f0-9]{64}$/.test(t.content));
    const version = fonts.map(t=>t.content).join('.');
    const key = 'galpi-live-public-fonts-v1';
    let seen = false;
    try { seen = !!version && localStorage.getItem(key) === version; } catch {}
    if (!seen && version) rememberFontSetup = () => {
      try { localStorage.setItem(key, version); } catch {}
    };
    for (const tag of seen ? [] : fonts) {
      const path = tag.dataset.file, aliases = names.get(path);
      if (!window.FontFace) continue;
      const source = aliases.map(n=>'local("'+n+'")').join(',');
      new FontFace('GalpiLocalCheck',source).load().catch(()=>{
        // Fetch only the missing fallback, with the same integrity key and
        // credentials mode as verifiedAssetBytes. The editor validates it.
        const link = document.createElement('link');
        link.rel='preload'; link.as='fetch'; link.crossOrigin='anonymous';
        link.href=path+'?rhwp-sha256='+tag.content;
        document.head.append(link);
      });
    }
  }
  function focusDocument() {
    if (document.hasFocus() && document.activeElement===document.body && !document.querySelector('dialog[open]'))
      document.getElementById('input')?.focus({preventScroll:true});
  }
  // When the host closes a modal, Chrome can restore focus to the frame's
  // body instead of the editor. Leave any newly focused controls untouched.
  addEventListener('focus', () => requestAnimationFrame(focusDocument));
  // Extend only the failed paste notice before the runtime starts its hide
  // timer. Never request clipboard access or retry a paste for the user.
  document.addEventListener('rhwp:transient-notice', event=>{
    const panel=event.detail;
    if (!(panel instanceof HTMLElement) || panel.id!=='paste-result' ||
        panel.firstElementChild?.textContent!=='붙여넣기 미적용') return;
    const reason=panel.querySelector('p:last-of-type');
    if (!reason || !reason.textContent.includes('clipboard-read') || /Ctrl|⌘/.test(reason.textContent)) return;
    reason.append(' 문서에서 Ctrl+V(맥은 ⌘V)로 붙여넣으세요.');
  }, true);
  addEventListener('message', event=>{
    if (event.source!==parent || event.origin!==host || event.data?.type!=='galpi-editor-focus') return;
    focusDocument();
  });
  // The standalone drop handler cannot replace a host-owned document.
  // Forward only a single local document, never a URL, text or picture.
  // Galpi asks for confirmation before it reads/uploads the file.
  if (location.pathname==='/ai/editor/') {
    // The editor allows pictures only on body text. Documents can also
    // land on the surrounding canvas or ribbon. Names are hidden until drop.
    addEventListener('dragover', event=>{
      const dt=event.dataTransfer;
      if (!event.isTrusted || !dt?.types.includes('Files') || document.querySelector('dialog[open]') ||
          [...dt.items].some(item=>item.type.startsWith('image/'))) return;
      event.preventDefault();
      dt.dropEffect='copy';
    });
    addEventListener('drop', event=>{
      const files=event.dataTransfer?.files;
      if (!event.isTrusted || files?.length!==1 || !/\\.hwpx?$/i.test(files[0].name) ||
          document.querySelector('dialog[open]')) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      parent.postMessage({type:'galpi-editor-drop',file:files[0]},host);
    },true);
  }
  // The SDK reserves Save As for standalone documents. Request only the
  // host's name dialog. No export or write is authorized by this shortcut.
  if (location.pathname==='/ai/editor/') addEventListener('keydown', event=>{
    if (!event.isTrusted || event.defaultPrevented || !event.cancelable || event.isComposing ||
        event.target!==document.getElementById('input') || document.querySelector('dialog[open]') ||
        !event.shiftKey || event.altKey || event.ctrlKey===event.metaKey || event.code!=='KeyS') return;
    event.preventDefault();
    if (!event.repeat) signal('galpi-editor-copy-dialog');
  });
  // These built-in help links normally use target=_blank. Keep the popup
  // sandbox, and never delegate links from user documents to the host.
  const fontNotices = ['HCR-NOTICE.md','OFL.txt','NotoSerifKR-OFL.txt','NotoSansSymbols2-OFL.txt'];
  async function showNotice(names, title) {
    const dialog = document.createElement('dialog');
    dialog.setAttribute('aria-label',title);
    dialog.className = 'manager-dialog';
    const close = document.createElement('button');
    close.textContent = '닫기';
    close.onclick = () => dialog.close();
    const text = document.createElement('pre');
    text.style.cssText = 'max-height:60vh;max-width:70vw;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere';
    text.textContent = '글꼴 이용 조건을 불러오는 중입니다.';
    dialog.append(close,text);
    dialog.onclose = () => dialog.remove();
    document.body.append(dialog);
    dialog.showModal();
    try {
      const notices = await Promise.all(names.map(async name=>{
        const response = await fetch('./public/fonts/'+name,{mode:'same-origin',redirect:'error'});
        if (!response.ok) throw Error();
        return name+'\\n'+await response.text();
      }));
      text.textContent = notices.join('\\n\\n');
    } catch { text.textContent = '글꼴 이용 조건을 불러오지 못했습니다. 문서 연결 상태를 확인하세요.'; }
  }
  document.addEventListener('click', event=>{
    if (!event.isTrusted || event.defaultPrevented || !(event.target instanceof Element)) return;
    const link = event.target.closest('a[target="_blank"]');
    if (!link || !link.closest('#product-info[open],#local-font-settings[open],#shortcut-results[open]')) return;
    event.preventDefault();
    if (link.origin !== location.origin) {
      parent.postMessage({type:'galpi-editor-reference',url:link.href},host);
      return;
    }
    // The SDK distributes individual notices, not the standalone summary.
    const name = link.pathname.split('/').pop();
    if (name === 'STUDIO-THIRD-PARTY-LICENSES.md') void showNotice(fontNotices,link.textContent);
    else if (fontNotices.includes(name)) void showNotice([name],link.textContent);
  });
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
  // A failed module can leave startup in "loading" forever. Observe only
  // the critical files of this blank, same-origin frame, before SDK setup.
  // Never send a resource URL, a grant or document data to the parent.
  const observer = new MutationObserver(() => check());
  const resources = typeof PerformanceObserver === 'function'
    ? new PerformanceObserver(list => { if (list.getEntries().some(critical)) check(); }) : null;
  let done = false;
  function critical(entry) {
    const status = entry.responseStatus;
    if (![401,403,502,503,504].includes(status) && !(liveFrame && status >= 500 && status < 600)) return false;
    const url = new URL(entry.name);
    return url.origin === location.origin && url.pathname.startsWith(liveFrame ? '/ai/live/assets/' : '/ai/editor/assets/')
      && ['.js','.wasm','.css'].some(ext => url.pathname.endsWith(ext));
  }
  function check() {
    if (done) return;
    const s = document.documentElement.dataset.workspaceStartup;
    const errors = performance.getEntriesByType('resource').filter(critical);
    if (s === 'loading' && !errors.length) return;
    done = true;
    observer.disconnect();
    resources?.disconnect();
    if (errors.some(e => e.responseStatus < 500)) { signal('galpi-denied'); return; }
    if (errors.length) {
      parent.postMessage({type:'galpi-asset-unavailable',status:errors[0].responseStatus},host);
      return;
    }
    if (!s) {
      rememberFontSetup?.();
      initialWidth();
    }
    signal(s ? 'galpi-denied' : 'galpi-ready');
  }
  observer.observe(document.documentElement, {attributes:true,attributeFilter:['data-workspace-startup']});
  resources?.observe({entryTypes:['resource']});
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
            grant = self.bridge.asset_status(cookie)
            if grant != "granted":
                req.scope["galpi.asset_denial"] = grant
                raise HTTPException(403)
            mime = mimetypes.guess_type(path)[0] if path != '/ai/editor/' else 'text/html'
            panel = getattr(self.bridge, "team_panel", None)
            code = getattr(panel, "packed_code", {}).get(path.removeprefix("/ai/editor/"))
            return editor_response(self.bridge.assets[path], mime or 'application/octet-stream',
                                   getattr(panel, "engine", None), req.headers, code=code)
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
