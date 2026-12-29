"""Build a download on the endpoint worker, after releasing the database lease."""

from contextlib import asynccontextmanager
import os
from pathlib import Path

import anyio
from starlette.requests import Request
from starlette.responses import FileResponse, Response

from .objects import open_verified


class _CheckedFileResponse(FileResponse):
    """Serve ranges and large files from the descriptor checked before sending headers."""

    def __init__(self, path, name, stream):
        super().__init__(path, filename=name, media_type="application/octet-stream",
                         stat_result=os.fstat(stream.fileno()))
        self.stream = stream

    @asynccontextmanager
    async def _open_file(self):
        yield anyio.wrap_file(self.stream)

    async def __call__(self, scope, receive, send):
        # pathsend would reopen the path, which may now name a different object.
        extensions = dict(scope.get("extensions", {}))
        extensions.pop("http.response.pathsend", None)
        try:
            await super().__call__(dict(scope, extensions=extensions), receive, send)
        finally:
            self.stream.close()


def attachment_response(request: Request, path: Path, name: str, expected: str) -> Response:
    # An intact DB row may point to a missing, truncated or stale shared object.
    # Never return 200 or 206 for those, even if the requested range is intact.
    stream = None
    try:
        stream = open_verified(path, expected)
        response = _CheckedFileResponse(path, name, stream)
        response.headers["X-Galpi-SHA256"] = expected
        size = os.fstat(stream.fileno()).st_size
        if (request.method != "GET" or "range" in request.headers or "if-range" in request.headers
                or "http.response.pathsend" in request.scope.get("extensions", {})
                or size > response.chunk_size):
            stream = None  # the response owns it through disconnects and errors
            return response
        content = stream.read(size + 1)
        if len(content) != size:
            raise OSError("size_changed")
    except OSError:
        return Response(status_code=503, headers={"Cache-Control": "no-store"})
    finally:
        if stream is not None:
            stream.close()
    return Response(content, headers=response.headers)
