"""Optional private Nemotron service. Separate process, no chat store or provider access."""
import json
import os
import secrets

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .backend import embeddings
from .core import nemotron
from .core.embedding_api import MAX_BATCH, MAX_REQUEST_BYTES, read_token


def create_app():
    if os.getenv("CHATNEXT_EMBED_DEVICE") not in {"cpu", "cuda"} or os.getenv("CHATNEXT_EMBEDDING") == "lexical":
        raise ValueError("local_nemotron_device_required")
    auth = b"Bearer " + read_token().encode("ascii")
    # Verify the pinned weights before accepting requests. No forwarding.
    with nemotron.selected():
        embeddings.encode([""], "query")

    def compute(texts, role):
        with nemotron.selected():
            vectors = embeddings.encode(texts, role)
        rows = []
        for vector in vectors:
            if vector is None:
                raise embeddings.EmbeddingError("missing_nemotron")
            rows.append(vector.tolist())
        return JSONResponse({"contract": nemotron.CONTRACT.key, "embeddings": rows},
                            headers={"Cache-Control": "no-store"})

    async def encode(request: Request):
        if not secrets.compare_digest(request.headers.get("authorization", "").encode("latin1"), auth):
            return Response(status_code=401)
        if request.headers.get("content-type", "").partition(";")[0] != "application/json":
            return Response(status_code=415)
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > MAX_REQUEST_BYTES:
                return Response(status_code=413)
            raw.extend(part)
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            return Response(status_code=400)
        if not isinstance(data, dict) or data.get("contract") != nemotron.CONTRACT.key:
            return Response(status_code=409)
        texts, role = data.get("input"), data.get("role")
        if (role not in ("query", "passage") or not isinstance(texts, list)
                or not 1 <= len(texts) <= MAX_BATCH or not all(isinstance(s, str) for s in texts)):
            return Response(status_code=422)
        try:
            return await run_in_threadpool(compute, texts, role)
        except embeddings.EmbeddingError:
            return Response(status_code=503)

    return Starlette(routes=[Route("/v1/encode", encode, methods=["POST"])])
