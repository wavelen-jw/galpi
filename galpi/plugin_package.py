"""Immutable static apps. No extraction on disk, server execution or user-defined proxy."""
from collections import deque
from io import BytesIO
import posixpath
import re
import stat
import struct
from time import monotonic
from unicodedata import normalize
from urllib.parse import quote, unquote, urldefrag, urljoin, urlsplit
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

import httpx

MAX_UPLOAD = 8 * 1024**2
MAX_TOTAL = 24 * 1024**2
MAX_ENTRIES = 512
MAX_REMOTE = 48
_INDEX = "index.html"
_BAD_ZIP = "올바른 정적 웹앱 ZIP인지 확인하세요. 빌드 결과의 index.html과 필요한 파일을 한 폴더에 모아 암호 없이 압축하세요."
_TOO_BIG = "앱은 8MB, 압축 해제 후 24MB, 파일과 폴더는 512개까지 허용합니다."
_BAD_NAME = "지원하지 않는 경로·형식 또는 중복 파일이 있습니다. 소스와 node_modules를 제외하고 빌드된 정적 파일만 상대 경로로 담으세요."
_BAD_URL = "서버에서 허용한 내부 HTTPS 주소를 입력하세요. 인증값과 조회 조건은 제외하세요."
_UNAVAILABLE = "내부 앱을 불러오지 못했습니다. 허용 주소와 HTTPS 인증서, 정적 파일 형식을 확인하세요."

_MIME = {
    "html": "text/html", "htm": "text/html", "css": "text/css",
    "js": "text/javascript", "mjs": "text/javascript",
    "txt": "text/plain", "md": "text/markdown", "csv": "text/csv", "json": "application/json",
    "webmanifest": "application/manifest+json", "map": "application/json",
    "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
    "webp": "image/webp", "avif": "image/avif", "svg": "image/svg+xml", "ico": "image/x-icon",
    "woff": "font/woff", "woff2": "font/woff2", "ttf": "font/ttf", "otf": "font/otf",
    "mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav", "webm": "video/webm", "mp4": "video/mp4",
}


def _mime(path):
    return _MIME.get(posixpath.splitext(path)[1][1:].lower())


def _name(value):
    if (not isinstance(value, str) or len(value) > 512 or not value.isprintable()
            or any(c in value for c in "\\:%?#") or value.count("/") > 20
            or any(not part or part.startswith(".") or part.strip() != part for part in value.split("/"))):
        raise ValueError(_BAD_NAME)
    return normalize("NFC", value)


def _unpack(content):
    # Bound central-directory allocations before constructing ZipInfo instances.
    if content.count(b"PK\x01\x02") > MAX_ENTRIES:
        raise ValueError(_TOO_BIG)
    data = {}
    names = set()
    total = 0
    with ZipFile(BytesIO(content)) as archive:
        if len(archive.filelist) > MAX_ENTRIES:
            raise ValueError(_TOO_BIG)
        for item in archive.filelist:
            folder = item.is_dir()
            mode = stat.S_IFMT(item.external_attr >> 16)
            if (item.orig_filename != item.filename or item.flag_bits & 1
                    or item.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                    or mode not in (0, stat.S_IFDIR if folder else stat.S_IFREG)):
                raise ValueError(_BAD_NAME)
            if item.filename.startswith("__MACOSX/") or posixpath.basename(item.filename) == ".DS_Store":
                continue
            name = _name(item.filename.removesuffix("/"))
            if name.casefold() in names:
                raise ValueError(_BAD_NAME)
            names.add(name.casefold())
            if folder:
                continue
            if not _mime(name):
                raise ValueError(_BAD_NAME)
            total += item.file_size
            if item.file_size > MAX_UPLOAD or total > MAX_TOTAL:
                raise ValueError(_TOO_BIG)
            # Even forged size metadata must not turn into an unbounded inflate.
            with archive.open(item) as stream:
                data[name] = stream.read(item.file_size + 1)
            if len(data[name]) != item.file_size:
                raise ValueError(_BAD_ZIP)

    # Many tools zip one enclosing directory, e.g. dist/index.html.
    while _INDEX not in data and data:
        prefix = next(iter(data)).partition("/")[0] + "/"
        if not all(name.startswith(prefix) for name in data):
            break
        data = {name.removeprefix(prefix): value for name, value in data.items()}
    if _INDEX not in data:
        raise ValueError(_BAD_ZIP)
    return data


def _static(kind, content):
    if not isinstance(content, bytes) or not content or len(content) > MAX_UPLOAD:
        raise ValueError(_TOO_BIG)
    if kind == "zip":
        try:
            data = _unpack(content)
        except (UnicodeError, BadZipFile, RuntimeError, EOFError, OSError, struct.error, zlib.error):
            raise ValueError(_BAD_ZIP) from None
    elif kind == "html":
        data = {_INDEX: content}
    else:
        raise ValueError("등록할 앱 형식을 확인하세요.")
    try:
        html = data[_INDEX].decode("utf-8-sig")
        for name, raw in data.items():
            if name != _INDEX and _mime(name) in _SCRIPT:
                raw.decode("utf-8")
        if "\0" in html or not re.search(r"<(?:!doctype\s+html|[a-z])", html, re.I):
            raise ValueError("HTML을 읽을 수 없습니다. 앱의 시작 화면을 UTF-8 HTML로 저장해 주세요.")
    except UnicodeError:
        raise ValueError("앱의 HTML·JS·CSS 파일은 UTF-8로 저장해 주세요.") from None
    return data


def _internal(network, url):
    if not isinstance(url, str) or len(url) > 2048 or "?" in url or not network.internal(url):
        raise ValueError(_BAD_URL)
    network.endpoint(url)
    return url


def service_reference(url: str, authenticated: bool) -> bytes:
    """Keep the minimum required connection mode, never an upstream session."""
    return (b"login:" if authenticated else b"service:") + url.encode("utf-8")


def url_reference(content: bytes) -> tuple[str, str]:
    # Legacy registrations contain only the exact pinned HTTPS URL.
    for mode in ("login", "service"):
        if content.startswith((mode + ":").encode()):
            return content.partition(b":")[2].decode("utf-8"), mode
    return content.decode("utf-8"), "static"


def prepare(network, kind: str, content: bytes, url: str) -> bytes:
    """Only the pinned URL is stored for a service, never the fetched representation."""
    if kind == "url":
        return _internal(network, url).encode()
    _static(kind, content)
    return content


def _download(network, url, expected, remaining, deadline, session):
    _internal(network, url)
    timeout = min(5, deadline - monotonic())
    if timeout <= 0:
        raise ValueError(_UNAVAILABLE)
    # Credentials never follow links. Each approved file gets its own pinned transport.
    headers = session.headers(url) if session else {}
    transport = network.app_transport(url, cookie=headers.get("Cookie")) if session else network.transport(url)
    with httpx.Client(transport=transport, trust_env=False, timeout=timeout,
                      follow_redirects=False) as client:
        with client.stream("GET", url, headers={"Accept-Encoding": "identity", **headers}) as response:
            mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if (response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity"
                    or not (mime == expected or expected == "text/javascript" and mime == "application/javascript")):
                raise ValueError(_UNAVAILABLE)
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > min(MAX_UPLOAD, remaining):
                    raise ValueError(_TOO_BIG)
                if monotonic() > deadline:
                    raise ValueError(_UNAVAILABLE)
                raw.extend(chunk)
            if session:
                session.check_body(bytes(raw))
            return bytes(raw)


# Relative links work directly in the frame. Rebase common bundler root paths and
# discover only same-origin, explicitly pinned static resources for internal URLs.
# These substitutions are for compatibility. Sandbox and CSP enforce isolation.
_LINKS = re.compile(
    r"""(?P<before>(?:\b(?:href|src|poster)\s*=\s*|\burl\(\s*|@import\s+|"""
    r"""\b(?:from|import)\s+(?=["'])|\b(?:fetch|import|new\s+URL)\s*\(\s*(?=["']))["']?)"""
    r"""(?P<ref>[^\s'"<>()[\]{}]{1,2048})""", re.I)
_SCRIPT = {"text/html", "text/css", "text/javascript"}


def _rebase(name, raw, resolve, prefix=""):
    if _mime(name) not in _SCRIPT:
        return raw
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise ValueError("앱의 HTML·JS·CSS 파일은 UTF-8로 저장해 주세요.") from None

    # Limit work independently of file size for repeated short references.
    count = 0
    size = len(raw)

    def change(match):
        nonlocal count, size
        count += 1
        if count > 16384:
            raise ValueError(_TOO_BIG)
        ref = match["ref"]
        if ref.startswith(("#", "data:", "blob:", "//")) or "\\" in ref:
            return match[0]
        target = resolve(ref)
        if not target:
            return match[0]
        relative = posixpath.relpath(target, posixpath.dirname(name) or ".")
        if not relative.startswith("."):
            relative = "./" + relative
        path = prefix + quote(target) if prefix else quote(relative)
        size += len(path) - len(ref.split("#", 1)[0])
        if size > MAX_UPLOAD:
            raise ValueError(_TOO_BIG)
        return match["before"] + path + ("#" + ref.split("#", 1)[1] if "#" in ref else "")

    return _LINKS.sub(change, text).encode("utf-8")


def _service(network, url, session, reserved):
    _internal(network, url)
    if (session and session.service.url != url) or (not session and url in reserved):
        raise ValueError(_BAD_URL)
    origin = urlsplit(url).netloc
    pending = deque([(_INDEX, url)])
    seen = {url}
    data = {}
    deadline = monotonic() + 15
    remaining = MAX_TOTAL
    while pending:
        name, address = pending.popleft()
        raw = _download(network, address, _mime(name), remaining, deadline, session)
        if name == _INDEX:
            _static("html", raw)

        def resolve(ref):
            linked = urldefrag(urljoin(address, ref)).url
            if linked == url or not network.internal(linked) or urlsplit(linked).netloc != origin:
                return None
            if session:
                if linked not in session.service.assets:
                    return None
            elif linked in reserved:
                return None
            path = _name(unquote(urlsplit(linked).path.lstrip("/"), errors="strict"))
            mime = _mime(path) or ""
            if not (mime.startswith(("image/", "font/", "audio/", "video/"))
                    or mime in {"text/css", "text/javascript"}):
                return None
            target = "assets/" + path
            if linked not in seen:
                if len(seen) >= MAX_REMOTE:
                    raise ValueError(_UNAVAILABLE)
                seen.add(linked)
                pending.append((target, linked))
            return target

        data[name] = _rebase(name, raw, resolve)
        remaining -= len(data[name])
        if remaining < 0:
            raise ValueError(_TOO_BIG)
    return data


def files(network, kind: str, content: bytes, *, session=None, reserved=frozenset()) -> dict[str, bytes]:
    if kind == "url":
        try:
            return _service(network, content.decode("utf-8"), session, reserved)
        except (ValueError, OSError, RuntimeError, httpx.HTTPError, httpx.InvalidURL):
            raise ValueError(_UNAVAILABLE) from None
    return _static(kind, content)


def resource(files: dict[str, bytes], path: str, prefix: str = "") -> tuple[bytes, str]:
    """Look up a decoded relative path. Never derive a disk or upstream URL from it."""
    name = _name(path or _INDEX)
    mime = _mime(name)
    if not mime or name not in files:
        raise ValueError("앱 리소스를 찾을 수 없습니다.")

    def local(ref):
        if ref.startswith("/"):
            target = unquote(ref[1:].split("?", 1)[0].split("#", 1)[0])
            if target in files:
                return target
        return None

    return _rebase(name, files[name], local, prefix), mime
