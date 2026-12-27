"""Precompress only the current public Vite assets, never user or API data."""

from email.utils import formatdate
import gzip
import json
from hashlib import sha256
from html.parser import HTMLParser
from mimetypes import guess_type
from pathlib import Path
import re
from stat import S_ISREG
import zlib

from starlette.responses import Response
from starlette.staticfiles import NotModifiedResponse


class _EntryLinks(HTMLParser):
    """Follow only the entry module and stylesheet actually referenced by Vite."""

    def __init__(self, assets):
        super().__init__()
        self.assets = assets
        self.links = {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if "crossorigin" not in values or values["crossorigin"] not in (None, "", "anonymous"):
            return
        if tag == "script" and values.get("type") == "module" and "async" not in values:
            path, suffix, hint = values.get("src"), ".js", "modulepreload"
        elif tag == "link" and values.get("rel") == "stylesheet" and "media" not in values:
            path, suffix, hint = values.get("href"), ".css", "preload; as=style"
        else:
            return
        if path and path in self.assets and path.endswith(suffix) and suffix not in self.links:
            self.links[suffix] = f"<{path}>; rel={hint}; crossorigin"


def entry_hints(static, assets):
    """Build once from the current hashed public assets. No lazy chunks or API data."""
    try:
        source, info = static.lookup_path("index.html")
        if not info or not S_ISREG(info.st_mode) or info.st_size > 16384:
            return ()
        with Path(source).open("rb") as stream:
            html = stream.read(info.st_size + 1)
        if len(html) != info.st_size:
            return ()
        parser = _EntryLinks(assets)
        parser.feed(html.decode("utf-8"))
        parser.close()
        return tuple(parser.links.values())
    except (OSError, ValueError):
        return ()


def precompress(static, paths, budget=8 * 1024 * 1024):
    """Bound startup work by uncompressed size. Fallback stays with StaticFiles."""
    packed = {}
    for path in sorted(paths):
        try:
            source, info = static.lookup_path(path.removeprefix("/work/"))
            if not info or not S_ISREG(info.st_mode) or not 1024 <= info.st_size <= budget:
                continue
            with Path(source).open("rb") as stream:
                data = stream.read(info.st_size + 1)
        except OSError:
            continue
        if len(data) != info.st_size:
            continue
        budget -= len(data)
        body = gzip.compress(data, compresslevel=5, mtime=0)
        if len(body) < len(data):
            packed[path] = body, {
                "Content-Type": guess_type(path)[0] or "application/octet-stream",
                "Content-Encoding": "gzip",
                "Content-Length": str(len(body)),
                "Last-Modified": formatdate(info.st_mtime, usegmt=True),
                "ETag": '"' + sha256(body).hexdigest() + '"',
            }
    return packed


def encoding_allowed(headers, coding):
    for line in headers.getlist("accept-encoding"):
        for item in line.split(","):
            token, sep, q = item.lower().strip().partition(";")
            if token.strip() == coding:
                if not sep:
                    return True
                weight = re.fullmatch(r"q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)", q.strip())
                return bool(weight and float(weight[1]) > 0)
    return False


def packed_engine(static, directory=Path("dist")):
    """Bind one optional build output to the already verified, common engine.

    Older packages, missing files and stale encodings fall back to the original.
    A deployment stamp cannot add a path or introduce a new editor asset.
    """
    try:
        stamp = json.loads((directory / "onedit-live.encoding.json").read_bytes())
        if not isinstance(stamp, dict):
            return None
        sha = stamp.get("wasm")
        if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha):
            return None
        key = f"assets/{sha}-rhwp_bg.wasm"
        raw = static.get(key)
        if not raw or sha256(raw).hexdigest() != sha:
            return None
        path = directory / "onedit-live.wasm.br"
        if path.is_symlink() or not 0 < path.stat().st_size < len(raw):
            return None
        packed = path.read_bytes()
        if sha256(packed).hexdigest() == stamp.get("br"):
            return raw, packed
    except (OSError, ValueError):
        pass
    return None


def packed_editor_code(static, directory=Path("dist"), budget=8 * 1024 * 1024):
    """Verify each optional transport copy against the already pinned runtime."""
    packed = {}
    for key, raw in static.items():
        if not 1024 <= len(raw) <= budget or not re.fullmatch(
            r"assets/[a-f0-9]{64}-[\w.-]+\.(?:js|css)", key, re.ASCII
        ):
            continue
        path = directory / ("onedit-live." + sha256(raw).hexdigest() + ".gz")
        try:
            info = path.lstat()
            if not S_ISREG(info.st_mode) or not 0 < info.st_size < len(raw):
                continue
            with path.open("rb") as stream:
                body = stream.read(info.st_size + 1)
            if len(body) != info.st_size:
                continue
            decoder = zlib.decompressobj(zlib.MAX_WBITS | 16)
            if decoder.decompress(body, len(raw)+1) != raw or not decoder.eof or decoder.unused_data:
                continue
        except (OSError, zlib.error):
            continue
        packed[key] = raw, body
        budget -= len(raw)
    return packed


def editor_response(raw, media_type, engine, request_headers, headers=None, *, code=None):
    """Only after the caller's own authorization and inventory checks."""
    if request_headers is None:
        return Response(raw, media_type=media_type, headers=headers)
    if engine is not None and raw is engine[0]:
        coding, variant = "br", engine[1]
    elif code is not None and raw is code[0]:
        coding, variant = "gzip", code[1]
    else:
        return Response(raw, media_type=media_type, headers=headers)
    encoded = "range" not in request_headers and encoding_allowed(request_headers, coding)
    response = Response(variant if encoded else raw, media_type=media_type, headers=headers)
    response.headers.add_vary_header("Accept-Encoding")
    if encoded:
        response.headers["Content-Encoding"] = coding
    return response


async def asset_response(static, packed, path, request):
    if (path in packed and request.method in ("GET", "HEAD")
            and "range" not in request.headers and encoding_allowed(request.headers, "gzip")):
        body, headers = packed[path]
        response = Response(body if request.method == "GET" else b"", headers=headers)
        if static.is_not_modified(response.headers, request.headers):
            response = NotModifiedResponse(response.headers)
    else:
        response = await static.get_response(path.removeprefix("/work/"), request.scope)
    if path in packed:
        response.headers.add_vary_header("Accept-Encoding")
    return response
