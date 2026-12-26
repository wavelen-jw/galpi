"""Precompress only the current public Vite assets, never user or API data."""

from email.utils import formatdate
import gzip
from hashlib import sha256
from mimetypes import guess_type
from pathlib import Path
import re
from stat import S_ISREG

from starlette.responses import Response
from starlette.staticfiles import NotModifiedResponse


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
