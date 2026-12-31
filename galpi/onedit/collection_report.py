"""Generate one verified HWPX in an ephemeral, offline Onedit SDK host."""

from base64 import b64decode
import json
import mimetypes
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .assets import CSP
from .tools import browser_binary
from ..backend.store import digest


def _sdk(bridge):
    # Bind every module to the same SDK as the already verified frame assets.
    stamp = Path("dist/onedit.json").read_bytes()
    if digest(stamp) != bridge.release:
        raise ValueError("release")
    pin = json.loads(stamp)
    sdk = bridge.config.kit / "releases" / pin["version"] / "sdk"
    manifest = (sdk / "MANIFEST.json").read_bytes()
    if digest(manifest) != pin["sdkManifest"]:
        raise ValueError("manifest")
    result = {}
    for name, sha in json.loads(manifest).items():
        if name.startswith("dist/") and name.endswith(".js"):
            data = (sdk / name).read_bytes()
            if digest(data) != sha:
                raise ValueError("sdk")
            result["/sdk/" + name[5:]] = data
    return result


def _problem(layout, count):
    fit = layout.get("pageFit") or {}
    if fit.get("status") == "unstable":
        return "integrity"
    if fit.get("status") == "unfit" or layout.get("overflow") or layout.get("pageCount", 0) > 1:
        return "overflow"
    if (
        fit.get("status") not in ("unchanged", "fitted")
        or layout.get("overflow") is not False
        or layout.get("pageCount") != 1
        or fit.get("resultPages") != 1
    ):
        return "layout"
    lines = layout.get("blockLines") or []
    if not count or len(lines) != count or any(row.get("index") != i for i, row in enumerate(lines)):
        return "layout"
    return ""


class _Scratch:
    """No listener, cookies, account session, document store or existing document."""

    def __init__(self, bridge):
        self.host, self.editor = bridge.config.host, bridge.config.editor
        self.files = bridge.assets
        self.native = {
            "/" + name.rsplit("-", 1)[-1]: data
            for name, data in self.files.items()
            if name.endswith(("-rhwp.js", "-rhwp_bg.wasm"))
        }
        self.sdk = _sdk(bridge)
        self.sdk["/report.mjs"] = Path(__file__).with_suffix(".mjs").read_bytes()
        self.credentials = dict(
            sessionId=str(uuid4()),
            sessionProof=secrets.token_hex(),
            permissions=["read", "lifecycle", "save"],
        )
        self.commit: dict | None = None
        self.destination = None

    def allowed(self, request):
        if (
            request.get("origin") != self.host
            or request.get("protocol") != "onedit-host"
            or any(request.get(k) != self.credentials[k] for k in ("sessionId", "sessionProof"))
        ):
            return False
        method = request.get("method")
        if method == "connect":
            return request.get("permissions") == self.credentials["permissions"]
        if method == "commitPreparedDocument":
            return (
                self.commit is not None
                and request.get("approval") == self.commit["approval"]
                and request.get("destination") == self.destination
                and request.get("operation", {}).get("id") == self.commit["operationId"]
                and self.commit["approval"]["expiresAt"] > time.time() * 1000
            )
        return method in (
            "getCapabilities",
            "getState",
            "getLayoutReport",
            "prepareDocument",
            "exportDocument",
        )

    def route(self, route):
        request = route.request
        url = urlsplit(request.url)
        origin, path = f"{url.scheme}://{url.netloc}", url.path
        if request.method == "POST" and origin == self.editor and path == "/api/onedit-ai/authorize":
            return route.fulfill(json={"allowed": self.allowed(request.post_data_json)})
        if request.method == "GET":
            if origin == self.host and path == "/":
                return route.fulfill(
                    body=f'<!doctype html><iframe width="1100" height="1250" src="{self.editor}/ai/editor/"></iframe>',
                    content_type="text/html",
                    headers={
                        "Content-Security-Policy": f"frame-src {self.editor}; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'"
                    },
                )
            if origin == self.host and path in self.native:
                return route.fulfill(
                    body=self.native[path],
                    content_type="application/wasm" if path.endswith(".wasm") else "text/javascript",
                )
            if origin == self.host and path in self.sdk:
                return route.fulfill(body=self.sdk[path], content_type="text/javascript")
            if origin == self.editor and path == "/galpi-frame.js":
                # The private frame has no network bootstrap or member cookie.
                return route.fulfill(body="", content_type="text/javascript")
            if origin == self.editor and path in self.files:
                mime = "text/html" if path == "/ai/editor/" else mimetypes.guess_type(path)[0]
                return route.fulfill(
                    body=self.files[path],
                    content_type=mime or "application/octet-stream",
                    headers={"Content-Security-Policy": CSP + self.host},
                )
        route.abort()

    def run(self, browser, markdown):
        page = browser.new_page(offline=True, service_workers="block", accept_downloads=False)
        page.route("**/*", self.route)
        page.goto(self.host + "/")
        frame = page.frame_locator("iframe")
        frame.locator("html:not([data-workspace-startup])").wait_for(state="attached")
        preview = page.evaluate(
            "async args => (await import('/report.mjs')).prepare(args)",
            dict(editor=self.editor, credentials=self.credentials, markdown=markdown),
        )
        if "error" in preview:
            return preview
        layout = preview["layout"]
        problem = _problem(layout, preview["count"])
        if problem:
            return {"error": problem, "pages": layout.get("pageCount"), "fit": layout.get("pageFit")}
        # This permit can only create a disposable document from exactly the
        # preview just checked. It never approves a report as the user's final.
        self.destination = preview["destination"]
        self.commit = dict(
            approval=dict(**preview["claims"], proof=secrets.token_hex()), operationId=preview["operationId"]
        )
        result = page.evaluate("async args => (await import('/report.mjs')).exportDraft(args)", self.commit)
        if "error" in result:
            return result
        raw = b64decode(result["encoded"], validate=True)
        if digest(raw) != result["sha"]:
            return {"error": "integrity"}
        return dict(hwpx=raw, pages=1, overflow=False, fit=layout["pageFit"])


def render(bridge, markdown):
    """Run off the event loop. Return no bytes on any failure or uncertain fit."""
    # The editor may time out starting up under load. Only a disposable
    # offline preview is retried, never a model request or a publication.
    result = _render_once(bridge, markdown)
    if result.get("error") == "timeout":
        result = _render_once(bridge, markdown)
    return result


def _render_once(bridge, markdown):
    try:
        from playwright.sync_api import sync_playwright, Error, TimeoutError as BrowserTimeout

        if len(markdown.encode()) > 524288:
            return {"error": "overflow"}
        scratch = _Scratch(bridge)
        chrome = browser_binary()
    except (ImportError, ValueError, KeyError, OSError, AttributeError):
        return {"error": "runtime"}
    try:
        with TemporaryDirectory(prefix="galpi-report-") as tmp, sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(
                    executable_path=chrome,
                    chromium_sandbox=True,
                    env=dict(HOME=tmp, LANG="C.UTF-8", PATH=os.defpath),
                    args=["--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"],
                )
            except BrowserTimeout:
                raise
            except Error as exc:
                # Only classify launch errors. Never inspect document text for this signal.
                message = str(exc)
                if ("Failed to move to new namespace" in message and "Operation not permitted" in message
                        or "No usable sandbox!" in message):
                    return {"error": "sandbox"}
                raise
            try:
                return scratch.run(browser, markdown)
            finally:
                browser.close()
    except (OSError, Error) as exc:
        # Browser errors may include the original text and ephemeral credentials.
        if isinstance(exc, BrowserTimeout) or (isinstance(exc, Error) and "응답을 받지 못했습니다" in str(exc)):
            return {"error": "timeout"}
        return {"error": "runtime"}
    except (KeyError, ValueError, TypeError):
        return {"error": "integrity"}
