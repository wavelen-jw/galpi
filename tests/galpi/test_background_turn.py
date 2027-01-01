"""An actual ASGI disconnect must not end an accepted private Galpi turn."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

import galpi
from galpi.core.app import create_app as legacy_app
from tests.core.test_app import Recorder


@pytest.mark.parametrize("outcome", ["complete", "stop", "legacy", "other_node", "drain"])
def test_disconnect_turn_lifecycle(tmp_path, monkeypatch, outcome):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "lexical")
    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES", raising=False)

    async def exercise():
        entered, release, disconnected = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Waiting(Recorder):
            async def stream(self, inputs, tools, final, cap):
                self.inputs.append(inputs)
                entered.set()
                await release.wait()
                yield "delta", "완료한 백그라운드 답변"
                yield "response", {"status": "completed", "output": []}

        provider = Waiting()
        factory = legacy_app if outcome == "legacy" else galpi.create_app
        app = factory(tmp_path / "work", provider)
        if outcome == "drain":
            from galpi.node import Node
            monkeypatch.setenv("GALPI_ROLE", "web")
            app.state.node = Node(app.state.store)
        token = app.state.store.identity("fixture")
        other = app.state.store.identity("other")
        auth = {"Authorization": "Bearer " + token}
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=auth
        ) as client:
            cid = (await client.post("/api/chats")).json()["id"]
            path = "/api/chats/" + cid
            payload = json.dumps({"text": "작성 계속", "approve": True, "parent": None}).encode()
            received = False
            async def receive():
                nonlocal received
                if not received:
                    received = True
                    return {"type": "http.request", "body": payload, "more_body": False}
                await disconnected.wait()
                return {"type": "http.disconnect"}

            async def send(message):
                if message["type"] == "http.response.body" and b'"type":"start"' in message.get("body", b""):
                    await entered.wait()
                    disconnected.set()

            scope = dict(type="http", asgi={"version": "3.0", "spec_version": "2.3"}, http_version="1.1",
                         scheme="http", method="POST", path=path+"/send", raw_path=(path+"/send").encode(),
                         root_path="", query_string=b"", server=("test", 80), client=("127.0.0.1", 1),
                         headers=[(b"host", b"test"), (b"authorization", auth["Authorization"].encode()),
                                  (b"content-type", b"application/json")])
            await asyncio.wait_for(app(scope, receive, send), timeout=5)
            chat = (await client.get(path)).json()
            rid = chat["head"]
            if outcome != "legacy":
                assert chat["turns"][-1]["status"] == "running"
                assert (await client.get("/api/chats")).json()[0]["head_status"] == "running"
                # A reconnect can inspect or stop the turn but cannot duplicate it.
                assert (await client.post(path+"/send", json={"text":"중복","approve":True,"parent":rid})).status_code == 409
                assert (await client.post(f"/api/runs/{rid}/stop", headers={"Authorization":"Bearer "+other})).status_code == 404
                if outcome == "other_node":
                    node = galpi.create_app(tmp_path / "work", provider)
                    async with node.router.lifespan_context(node), httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=node), base_url="http://peer", headers=auth
                    ) as peer:
                        assert (await peer.get(path)).json()["turns"][-1]["status"] == "running"
                        assert (await peer.post(f"/api/runs/{rid}/stop")).is_success
                elif outcome == "drain":
                    async with app.state.node.running(SimpleNamespace(accounts=True, work=app)):
                        asyncio.get_running_loop().call_later(.1, release.set)
                    assert release.is_set()
                    assert (await client.get(path)).json()["turns"][-1]["status"] == "completed"
                elif outcome == "stop":
                    assert (await client.post(f"/api/runs/{rid}/stop")).is_success
                else:
                    release.set()
            for _ in range(180):
                saved = (await client.get(path)).json()["turns"][-1]
                if saved["status"] != "running":
                    break
                await asyncio.sleep(.03)
            assert len(provider.inputs) == 1
            assert saved["status"] == ("completed" if outcome in ("complete", "drain") else "cancelled")
            assert saved["answer"] == ("완료한 백그라운드 답변" if outcome in ("complete", "drain") else "")
            assert (await client.get("/api/chats")).json()[0]["head_status"] == saved["status"]

    asyncio.run(exercise())
