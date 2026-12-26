"""Synchronous transport to the administrator's trusted Galpi embedding service."""

import json
import os
import ssl
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import numpy as np

from galpi.backend.embeddings import Contract, EmbeddingError


MAX_BATCH = 512
MAX_REQUEST_BYTES = 32 * 1024 * 1024


def _endpoint():
    try:
        endpoint = os.environ["GALPI_EMBED_API_URL"]
        url = urlsplit(endpoint)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.port == 0 or "?" in endpoint or "#" in endpoint or "\\" in endpoint
                or any(c.isspace() or not c.isprintable() for c in endpoint)):
            raise ValueError
        return httpx.URL(endpoint)
    except (KeyError, ValueError, httpx.InvalidURL):
        raise EmbeddingError("invalid_embedding_api_configuration") from None


def read_token() -> str:
    """Read a private, single-line bearer from a host-controlled path."""
    try:
        path = Path(os.environ["GALPI_EMBED_API_TOKEN_FILE"])
        if not path.is_absolute() or not path.is_file() or path.stat().st_mode & 0o077:
            raise ValueError
        with path.open("rb") as file:
            raw = file.read(4099)
        token = raw.decode("ascii").removesuffix("\n").removesuffix("\r")
        if not 1 <= len(token) <= 4096 or not token.isprintable() or " " in token:
            raise ValueError
        return token
    except (KeyError, OSError, ValueError):
        raise EmbeddingError("invalid_embedding_api_configuration") from None


class EmbeddingAPI:
    """Keep the connection pool with the encoder. The server applies role prefixes."""

    def __init__(self, contract: Contract, *, transport: httpx.BaseTransport | None = None):
        self.contract = contract
        self._url = _endpoint()
        ca = os.environ.get("GALPI_EMBED_API_CA_FILE")
        try:
            tls = ssl.create_default_context(cafile=ca) if ca else True
        except (OSError, ValueError):
            raise EmbeddingError("invalid_embedding_api_configuration") from None
        self._client = httpx.Client(
            verify=tls,
            headers={"Authorization": "Bearer " + read_token(), "Accept-Encoding": "identity",
                     "Content-Type": "application/json"},
            transport=transport, trust_env=False, follow_redirects=False,
            timeout=httpx.Timeout(12, connect=3),
        )

    def close(self):
        self._client.close()

    def encode(self, texts, role: str) -> np.ndarray:
        if (role not in ("query", "passage") or not isinstance(texts, (list, tuple))
                or len(texts) > MAX_BATCH or not all(isinstance(t, str) for t in texts)):
            raise EmbeddingError("invalid_embedding_api_input")
        count, dim = len(texts), self.contract.dim
        if not count:
            return np.empty((0, dim), dtype=np.float32)
        payload = {"contract": self.contract.key, "role": role, "input": texts}
        # Bound the response before JSON decoding, even without Content-Length.
        limit = 4096 + 32 * count * dim
        buf = bytearray()
        try:
            raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
            if len(raw) > MAX_REQUEST_BYTES:
                raise EmbeddingError("invalid_embedding_api_input")
            with self._client.stream("POST", self._url, content=raw) as response:
                if response.status_code != 200:
                    raise EmbeddingError("embedding_api_unavailable")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise EmbeddingError("invalid_embedding_api_response")
                for chunk in response.iter_bytes():
                    if len(buf) + len(chunk) > limit:
                        raise EmbeddingError("embedding_api_response_too_large")
                    buf.extend(chunk)
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            raise EmbeddingError("embedding_api_unavailable") from None

        try:
            data = json.loads(buf)
            if not isinstance(data, dict) or data.get("contract") != self.contract.key:
                raise ValueError
            rows = data.get("embeddings")
            if (not isinstance(rows, list) or len(rows) != count
                    or any(not isinstance(row, list) or len(row) != dim
                           or any(type(x) not in (int, float) for x in row) for row in rows)):
                raise ValueError
            vectors = np.asarray(rows, dtype=np.float64)
            if not np.isfinite(vectors).all() or (np.abs(vectors) > 1.0001).any():
                raise ValueError
            norms = np.linalg.norm(vectors, axis=1, keepdims=True)
            if not np.allclose(norms, 1, rtol=0, atol=1e-4):
                raise ValueError
            return (vectors / norms).astype(np.float32)
        except (ValueError, OverflowError, RecursionError):
            raise EmbeddingError("invalid_embedding_api_response") from None
