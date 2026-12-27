"""Build a download on the endpoint worker, after releasing the database lease."""

from pathlib import Path
import stat

from starlette.requests import Request
from starlette.responses import FileResponse, Response


def attachment_response(request: Request, path: Path, name: str) -> Response:
    response = FileResponse(path, filename=name, media_type="application/octet-stream")
    if (request.method != "GET" or "range" in request.headers or "if-range" in request.headers
            or "http.response.pathsend" in request.scope.get("extensions", {})):
        return response

    # A small immutable original fits in one streaming chunk. Read it on this
    # worker instead of queueing separate stat/open/read/close jobs under load.
    try:
        info = path.stat()
    except FileNotFoundError:
        return response
    if not stat.S_ISREG(info.st_mode):
        return response
    if info.st_size <= response.chunk_size:
        with path.open("rb") as stream:
            content = stream.read(info.st_size + 1)
        if len(content) != info.st_size:
            return response
        response.set_stat_headers(info)
        return Response(content, headers=response.headers)

    response.stat_result = info
    response.set_stat_headers(info)
    return response
