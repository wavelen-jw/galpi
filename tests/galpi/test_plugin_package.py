"""Only static bytes are exposed, never an upstream credential or proxy."""
from io import BytesIO
import socket
import stat
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import httpx
import pytest

from galpi import plugin_package as packages
from galpi.connector_network import NetworkPolicy

HTML = "<!doctype html><button>등록</button>".encode()
ENTRY = "https://tools.internal:8443/apps/desk/"
PREFIX = "/work/plugin-frame/ticket/"


def bundle(*rows):
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        for name, content in rows:
            archive.writestr(name, content)
    return buffer.getvalue()


def test_single_html_not_rewritten_or_executed():
    html = HTML + b"<script>document.body.dataset.time = Date.now()</script>"
    content = packages.prepare(None, "html", html, "")
    assert content == html
    files = packages.files(None, "html", content)
    assert packages.resource(files, "index.html", PREFIX) == (html, "text/html")


def test_common_wrapper_and_bundler_absolute_links():
    index = b"""<link href="/style/app.css" rel="stylesheet"><script type=module src="/js/ui.js?v=1"></script>"""
    raw = bundle(("out/", b""), ("out/index.html", index),
                 ("out/js/ui.js", b"""import { x } from "./a.js"; fetch("/info.json");"""),
                 ("out/js/a.js", b"export const x = 1;"), ("out/info.json", b"[]"),
                 ("out/style/app.css", b"body{background:url('/img/icon.svg#logo')}"),
                 ("out/img/icon.svg", b"<svg/>"), ("__MACOSX/._other", b"ignore"))
    assert packages.prepare(None, "zip", raw, "") == raw
    files = packages.files(None, "zip", raw)
    body, mime = packages.resource(files, "index.html", PREFIX)
    assert mime == "text/html" and (PREFIX+"js/ui.js").encode() in body
    assert (PREFIX+"style/app.css").encode() in body
    js, mime = packages.resource(files, "js/ui.js", PREFIX)
    assert mime == "text/javascript" and b'"./a.js"' in js and (PREFIX+"info.json").encode() in js
    css, mime = packages.resource(files, "style/app.css")
    assert mime == "text/css" and b"../img/icon.svg#logo" in css
    assert packages.resource(files, "img/icon.svg") == (b"<svg/>", "image/svg+xml")
    for path in ["out/index.html", "../index.html", "%2e%2e/info.json", "/img/icon.svg", "missing.css",
                 "__MACOSX/._other", "js/UI.js", "style/app.css?path=../secret"]:
        with pytest.raises(ValueError):
            packages.resource(files, path)


@pytest.mark.parametrize("bad", [
    "secret.env", ".env", "../index.html", "assets/../ui.js", "assets/%2e/foo.css",
    "assets\\ui.js", "/home/private.txt", "credentials.pem", "app.py", "C:/assets/init.js",
    ".git/config.txt", "INDEX.HTML", "subdir//app.js",
])
def test_invalid_zip_path_never_served(bad):
    with pytest.raises(ValueError):
        packages.prepare(None, "zip", bundle(("index.html", HTML), (bad, b"private")), "")


def test_zip_rejects_links_and_nested_or_malformed_packages(monkeypatch):
    symlink = ZipInfo("foo.js")
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    for content in [bundle(("index.html", HTML), (symlink, b"bar.js")), b"invalid zip",
                    bundle(("other.html", HTML)), bundle(("index.html", b"\xff")),
                    bundle(("index.html", HTML), ("nested.zip", b"zip"))]:
        with pytest.raises(ValueError):
            packages.prepare(None, "zip", content, "")
    monkeypatch.setattr(packages, "MAX_ENTRIES", 2)
    with pytest.raises(ValueError):
        packages.prepare(None, "zip", bundle(("index.html", HTML), ("foo.js", b""), ("bar.js", b"")), "")
    monkeypatch.setattr(packages, "MAX_TOTAL", 100)
    with pytest.raises(ValueError):
        packages.prepare(None, "zip", bundle(("index.html", HTML), ("a.css", b" " * 200)), "")


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("unexpected DNS"))
    pins = [ENTRY, ENTRY+"ui.js", ENTRY+"core.mjs", ENTRY+"app.css",
            "https://tools.internal:8443/img/logo.svg", "https://other.internal:8443/snoop.js",
            ENTRY+"?user=creator", ENTRY+"private.json"]
    network = NetworkPolicy([dict(endpoint=u,ip="10.24.5.9") for u in pins], True, tmp_path)
    return network


def test_internal_url_has_no_snapshot_or_ambient_auth(service, monkeypatch):
    calls = []
    index = b"""<script type="module" src="ui.js"></script><link rel="stylesheet" href="./app.css">
    <script src="https://other.internal:8443/snoop.js"></script><img src="https://example.org/img.png">
    <script>fetch("private.json")</script>"""
    responses = {
        ENTRY: ("text/html; charset=utf-8", index),
        ENTRY+"ui.js": ("application/javascript", b"import './core.mjs'"),
        ENTRY+"core.mjs": ("text/javascript", b"export const answer = 1"),
        ENTRY+"app.css": ("text/css", b"body{background:url(/img/logo.svg)}"),
        "https://tools.internal:8443/img/logo.svg": ("image/svg+xml", b"<svg/>"),
    }

    def handle(req):
        assert req.url.host == "10.24.5.9" and req.headers["host"] == "tools.internal:8443"
        assert "cookie" not in req.headers and "authorization" not in req.headers and req.method == "GET"
        calls.append(str(req.url.copy_with(host="tools.internal")))
        mime, body = responses[calls[-1]]
        return httpx.Response(200, headers={"Content-Type": mime, "Set-Cookie":"sid=private"}, content=body)

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: httpx.MockTransport(handle))
    content = packages.prepare(service, "url", b"ignored", ENTRY)
    assert content == ENTRY.encode() and not calls
    files = packages.files(service, "url", content)
    assert len(calls) == len(responses) and set(calls) == set(responses)
    assert b"./assets/apps/desk/ui.js" in packages.resource(files, "index.html")[0]
    assert b"../../img/logo.svg" in packages.resource(files, "assets/apps/desk/app.css")[0]
    responses[ENTRY] = ("text/html", HTML)
    assert packages.files(service, "url", content) == {"index.html":HTML}
    assert calls[-1] == ENTRY and len(calls) == 6


@pytest.mark.parametrize("url", [
    "https://example.org/", ENTRY + "../other", ENTRY + "?user=creator", ENTRY + "unlisted",
    "http://tools.internal:8443/apps/desk/", "https://user:pass@tools.internal:8443/apps/desk/",
])
def test_never_fall_back_to_public_or_other_routes(service, url):
    with pytest.raises(ValueError):
        packages.prepare(service, "url", b"", url)
    with pytest.raises(ValueError):
        packages.files(service, "url", url.encode())


@pytest.mark.parametrize("status,mime,encoding", [
    (302, "text/html", "identity"), (200, "application/json", "identity"),
    (401, "text/html", "identity"), (200, "text/html", "br"),
])
def test_upstream_failures_never_echo_content(service, monkeypatch, status, mime, encoding):
    def remote(req):
        return httpx.Response(status, headers={"location":"https://example.org/secret", "content-type":mime,
                                               "content-encoding":encoding}, content=b"<p>private</p>")

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: httpx.MockTransport(remote))
    with pytest.raises(ValueError) as error:
        packages.files(service, "url", ENTRY.encode())
    assert "private" not in str(error.value) and "example.org" not in str(error.value)
