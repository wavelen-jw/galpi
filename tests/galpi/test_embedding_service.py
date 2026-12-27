"""The optional service has its own process and accepts no chat settings."""
from contextlib import closing

from fastapi.testclient import TestClient
import numpy as np
import pytest

from galpi import embedding_service
from galpi.backend import embeddings, materials
from galpi.core import embedding_api, nemotron

AUTH = {"Authorization": "Bearer synthetic"}
REQUEST = dict(contract=nemotron.CONTRACT.key, input=["합성 질문"], role="query")


@pytest.fixture
def local(monkeypatch, tmp_path):
    token = tmp_path/"token"
    token.write_text("synthetic")
    token.chmod(0o600)
    monkeypatch.setenv("GALPI_EMBED_API_TOKEN_FILE", str(token))
    monkeypatch.setenv("CHATNEXT_EMBED_DEVICE", "cpu")
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    return token


def test_private_service_rejects_wrong_inputs_before_inference(local, monkeypatch):
    seen = []

    def infer(texts, role):
        assert embeddings.contract() == nemotron.CONTRACT
        seen.append((texts, role))
        return [np.array([0., 1.]) for text in texts]

    monkeypatch.setattr(embeddings, "encode", infer)
    app = embedding_service.create_app()
    assert seen.pop() == ([""], "query")
    with TestClient(app) as client:
        def post(payload, headers=AUTH):
            return client.post("/v1/encode", headers=headers, json=payload)

        assert post(REQUEST, {}).status_code == 401
        assert post(REQUEST, {"Authorization": "Bearer wrong"}).status_code == 401
        assert post(REQUEST | dict(contract="other")).status_code == 409
        assert post(REQUEST | dict(role="other")).status_code == 422
        assert post(REQUEST | dict(input=[])).status_code == 422
        assert post(REQUEST | dict(input=[None])).status_code == 422
        assert post(REQUEST | dict(input=[""] * 513)).status_code == 422
        assert client.post("/v1/encode", headers=AUTH, content=b"bad").status_code == 415
        assert not seen
        r = post(REQUEST)
        assert r.headers["cache-control"] == "no-store"
        assert r.json() == dict(contract=nemotron.CONTRACT.key, embeddings=[[0., 1.]])
        assert seen == [(["합성 질문"], "query")]
        monkeypatch.setattr(embedding_service, "MAX_REQUEST_BYTES", 10)
        assert post(REQUEST).status_code == 413
        assert len(seen) == 1


@pytest.mark.parametrize("device", ["api", "auto", ""])
def test_server_cannot_forward(local, monkeypatch, device):
    monkeypatch.setenv("CHATNEXT_EMBED_DEVICE", device)
    with pytest.raises(ValueError, match="local_nemotron"):
        embedding_service.create_app()


def test_explicit_client_batches_keep_contract_and_roles(local, monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBED_DEVICE", "api")
    monkeypatch.setenv("GALPI_EMBED_API_URL", "https://private.example.test/v1/encode")
    monkeypatch.setenv("CHATNEXT_EMBED_BATCH", "2")
    seen = []

    def compute(self, texts, role):
        seen.append((self.contract, texts, role))
        return np.eye(len(texts), self.contract.dim, dtype=np.float32)

    monkeypatch.setattr(embedding_api.EmbeddingAPI, "encode", compute)
    nemotron.load.cache_clear()
    try:
        with nemotron.selected(), closing(nemotron.load()):
            assert materials.contract() == nemotron.CONTRACT
            assert len(materials.embed(["가", "나", "다"], "passage")) == 3
            assert materials.embed(["라"], "query")[0].shape == (2048,)
        assert seen == [(nemotron.CONTRACT, ["가", "나"], "passage"),
                        (nemotron.CONTRACT, ["다"], "passage"), (nemotron.CONTRACT, ["라"], "query")]
    finally:
        nemotron.load.cache_clear()


def test_bad_ca_configuration(local, monkeypatch):
    monkeypatch.setenv("GALPI_EMBED_API_URL", "https://private.example.test/v1/encode")
    monkeypatch.setenv("GALPI_EMBED_API_CA_FILE", str(local))
    with pytest.raises(embeddings.EmbeddingError, match="configuration"):
        embedding_api.EmbeddingAPI(nemotron.CONTRACT)
