"""Exercise only the client boundary. No service, model weights or real secrets."""

import json
import traceback
from contextlib import closing
from dataclasses import replace

import httpx
import numpy as np
import pytest

from galpi.backend.embeddings import EmbeddingError
from galpi.core import embedding_api
from galpi.core.embedding_api import EmbeddingAPI, read_token
from galpi.core.nemotron import CONTRACT

SMALL = replace(CONTRACT, dim=2)
URL = "https://gpu.example.test:9443/v1/encode"
TOKEN = "test-only-credential"
PRIVATE = "전송용 합성 문장"


@pytest.fixture
def configured(monkeypatch, tmp_path):
    path = tmp_path / "api-token"
    path.write_text(TOKEN + "\n")
    path.chmod(0o600)
    monkeypatch.setenv("GALPI_EMBED_API_TOKEN_FILE", str(path))
    monkeypatch.setenv("GALPI_EMBED_API_URL", URL)
    return path


def client(handler):
    return closing(EmbeddingAPI(SMALL, transport=httpx.MockTransport(handler)))


def test_server_can_read_token_without_endpoint(configured, monkeypatch):
    monkeypatch.delenv("GALPI_EMBED_API_URL")
    assert read_token() == TOKEN


def test_batch_and_request_limits_precede_send(configured, monkeypatch):
    with client(lambda _: pytest.fail("must not be sent")) as api:
        with pytest.raises(EmbeddingError, match="invalid_embedding_api_input"):
            api.encode([""] * (embedding_api.MAX_BATCH + 1), "passage")
        monkeypatch.setattr(embedding_api, "MAX_REQUEST_BYTES", 128)
        with pytest.raises(EmbeddingError, match="invalid_embedding_api_input"):
            api.encode([PRIVATE * 10], "passage")


def test_raw_roles_contract_and_order(configured, monkeypatch):
    seen = []
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid")

    def handle(req):
        assert req.method == "POST" and str(req.url) == URL
        assert req.headers["Authorization"] == "Bearer " + TOKEN
        assert req.headers["Accept-Encoding"] == "identity"
        assert all(v and v > 0 for v in req.extensions["timeout"].values())
        body = json.loads(req.content)
        seen.append(body)
        return httpx.Response(200, json={
            "contract": SMALL.key, "embeddings": [[.6, .8], [-1.00001, 0]],
        })

    with client(handle) as api:
        assert api.encode([], "query").shape == (0, 2)
        for role in ("query", "passage"):
            result = api.encode([PRIVATE, ""], role)
            assert result.shape == (2, 2) and result.dtype == np.float32
            np.testing.assert_allclose(result, [[.6, .8], [-1, 0]])
        for texts, role in [([PRIVATE], "system"), ([None], "query"), (PRIVATE, "query")]:
            with pytest.raises(EmbeddingError):
                api.encode(texts, role)
    assert seen == [{"contract": SMALL.key, "role": role, "input": [PRIVATE, ""]}
                    for role in ("query", "passage")]


@pytest.mark.parametrize("url", [
    "", "http://gpu.test/api", "https:///api", "https://u:p@gpu.test/api",
    "https://@gpu.test/api", URL + "?access=token", URL + "#fragment",
    URL + "?", URL + "#", "https://gpu.test:66000", "https://gpu. test/api",
])
def test_invalid_endpoint(configured, monkeypatch, url):
    monkeypatch.setenv("GALPI_EMBED_API_URL", url)
    with pytest.raises(EmbeddingError, match="configuration"):
        EmbeddingAPI(SMALL, transport=httpx.MockTransport(pytest.fail))


@pytest.mark.parametrize("mode", ["missing", "relative", "group", "empty", "header", "oversize"])
def test_private_bearer_only(configured, monkeypatch, mode):
    if mode == "missing":
        monkeypatch.delenv("GALPI_EMBED_API_TOKEN_FILE")
    elif mode == "relative":
        monkeypatch.setenv("GALPI_EMBED_API_TOKEN_FILE", "local.secret")
    elif mode == "group":
        configured.chmod(0o640)
    else:
        configured.write_text({"empty": "", "header": "a\r\nX: x", "oversize": "x"*4097}[mode])
    with pytest.raises(EmbeddingError, match="configuration"):
        EmbeddingAPI(SMALL, transport=httpx.MockTransport(pytest.fail))


@pytest.mark.parametrize("rows", [
    None, [], [1, 0], [[1]], [[0, 0]], [[1, 1]], [[1, 0], [1, 0]],
    [[0, True]], [[1, "0"]], [[float("inf"), 0]], [[float("nan"), 0]],
    [[10**350, 0]],
])
def test_bad_vectors(configured, rows):
    body = json.dumps({"contract": SMALL.key, "embeddings": rows})
    with client(lambda r: httpx.Response(200, content=body)) as api:
        with pytest.raises(EmbeddingError, match="invalid_embedding_api_response"):
            api.encode([PRIVATE], "query")


@pytest.mark.parametrize("failure", ["redirect", "timeout", "unavailable", "malformed", "contract", "limit"])
def test_failure_never_replays_or_echoes_request(configured, failure):
    requests = []

    def handle(req):
        requests.append(req.url)
        secret = (PRIVATE + TOKEN).encode()
        if failure == "timeout":
            raise httpx.ReadTimeout(secret.decode(), request=req)
        if failure == "redirect":
            return httpx.Response(307, headers={"Location": "https://other.example.test/"})
        if failure == "contract":
            return httpx.Response(200, json={"contract": CONTRACT.key, "embeddings": [[1, 0]]})
        if failure == "limit":
            def chunks():
                yield b"x" * 4096
                yield b"y" * 4096
                pytest.fail("read past response limit")
            return httpx.Response(200, content=chunks())
        return httpx.Response(503 if failure == "unavailable" else 200, content=secret)

    with client(handle) as api, pytest.raises(EmbeddingError) as exc:
        api.encode([PRIVATE], "passage")
    message = "".join(traceback.format_exception(exc.value))
    assert TOKEN not in message and PRIVATE not in message
    assert requests == [httpx.URL(URL)]
    if failure == "limit":
        assert "too_large" in str(exc.value)
