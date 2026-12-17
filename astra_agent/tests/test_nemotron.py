"""Private model selection must not leak to other apps or reuse prior embeddings."""
import asyncio
from contextlib import closing

import numpy as np
from fastapi.testclient import TestClient

from astra_agent.app import create_app
from astra_agent.indexing import HistoryIndex
from astra_agent.nemotron import CONTRACT, selected
from astra_agent.tests.test_app import Recorder, send
from astra_agent.tests.test_context import prior, store
from astra_agent.tests.test_indexing import drain
from chatnext import embeddings, materials


def test_default_and_concurrent_contexts(monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    original = embeddings.contract()

    async def read(active):
        if active:
            with selected():
                await asyncio.sleep(0)
                return await asyncio.to_thread(embeddings.contract)
        await asyncio.sleep(0)
        return embeddings.contract()

    async def run():
        return await asyncio.gather(read(True), read(False))

    assert asyncio.run(run()) == [CONTRACT, original]
    assert embeddings.contract().model == embeddings.KANANA
    assert CONTRACT.key != original.key and CONTRACT.dim == 2048
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    with selected():
        assert embeddings.encoder() is None


def test_app_and_background_use_same_model(tmp_path, monkeypatch):
    monkeypatch.delenv("CHATNEXT_EMBEDDING", raising=False)
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)
    monkeypatch.setattr(embeddings, "encoder", lambda: True)
    monkeypatch.setattr(materials, "encoder", lambda: True)

    def stub(texts, role):
        assert embeddings.contract() == CONTRACT
        return [np.ones(CONTRACT.dim, np.float32) for _ in texts]

    monkeypatch.setattr(materials, "embed", stub)
    app = create_app(tmp_path / "fresh", Recorder())
    st = app.state.store
    with TestClient(app) as client:
        client.headers["Authorization"] = "Bearer " + st.identity("org")
        assert client.get("/api/embedding-index").json()["contract"] == CONTRACT.key
        path = "/api/chats/" + client.post("/api/chats").json()["id"]
        send(client, path, "기록")
        drain(st.history_index)
        with st.db() as db:
            assert db.execute("select count(*) from record_vectors where contract=? and length(vec)=8192",
                              (CONTRACT.key,)).fetchone()[0] == 2
        assert embeddings.contract().model == embeddings.KANANA


def test_prior_dimension_not_reused(store, monkeypatch):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "kanana")
    first = embeddings.contract()
    key = prior(store,"T1")
    monkeypatch.setattr(materials, "encoder", lambda: True)
    monkeypatch.setattr(materials, "embed", lambda texts, role: [
        np.ones(embeddings.contract().dim, np.float32) for _ in texts])
    for new in (False, True):
        def check():
            with closing(HistoryIndex(store)) as index:
                index.submit("self", key, 1)
                drain(index)
                assert not index.errors
            with store.db() as db:
                return [tuple(r) for r in db.execute("select contract,length(vec) from record_vectors")]

        if new:
            with selected():
                assert check() == [(CONTRACT.key, 8192)] * 2
        else:
            assert check() == [(first.key, first.dim * 4)] * 2
