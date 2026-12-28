"""Build a download on the endpoint worker, after releasing the database lease."""

from pathlib import Path
import stat

from starlette.requests import Request
from starlette.responses import FileResponse, Response


def attachment_response(request: Request, path: Path, name: str) -> Response:
    # Check the object before starting any response, including range requests.
    # A valid DB row may outlive a temporary loss of the shared mount.
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            raise OSError("not_regular")
        response = FileResponse(path, filename=name, media_type="application/octet-stream",
                                stat_result=info)
        if (request.method != "GET" or "range" in request.headers or "if-range" in request.headers
                or "http.response.pathsend" in request.scope.get("extensions", {})
                or info.st_size > response.chunk_size):
            return response
        with path.open("rb") as stream:
            content = stream.read(info.st_size + 1)
        if len(content) != info.st_size:
            raise OSError("size_changed")
    except OSError:
        return Response(status_code=503, headers={"Cache-Control": "no-store"})
    return Response(content, headers=response.headers)
