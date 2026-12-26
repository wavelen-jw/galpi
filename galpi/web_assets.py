"""Precompress only the current public Vite assets, never user or API data."""

from email.utils import formatdate
import gzip
from hashlib import sha256
from html.parser import HTMLParser
from mimetypes import guess_type
from pathlib import Path
import re
from stat import S_ISREG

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
        if tag == "script" and values.get("type") == "module":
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


def _gzip_allowed(headers):
    for line in headers.getlist("accept-encoding"):
        for item in line.split(","):
            token, sep, q = item.lower().strip().partition(";")
            if token.strip() == "gzip":
                if not sep:
                    return True
                weight = re.fullmatch(r"q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)", q.strip())
                return bool(weight and float(weight[1]) > 0)
    return False


async def asset_response(static, packed, path, request):
    if (path in packed and request.method in ("GET", "HEAD")
            and "range" not in request.headers and _gzip_allowed(request.headers)):
        body, headers = packed[path]
        response = Response(body if request.method == "GET" else b"", headers=headers)
        if static.is_not_modified(response.headers, request.headers):
            response = NotModifiedResponse(response.headers)
    else:
        response = await static.get_response(path.removeprefix("/work/"), request.scope)
    if path in packed:
        response.headers.add_vary_header("Accept-Encoding")
    return response
