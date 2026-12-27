import asyncio
import json
import sqlite3
import threading

import numpy as np
import pytest

from galpi.backend import materials, reindex, runtime
from galpi.backend.store import Store
from tests.backend.test_chat import chat, env, run, upload


def search(call_id, query="deposit"):
    return dict(
        type="function_call",
        call_id=call_id,
        name="search",
        arguments=json.dumps(dict(query=query, collection="documents", source=None)),
    )


def test_timeout_returns_authorized_lexical_hits_without_late_handles(env, monkeypatch):
    client, provider, store = env
    sid = upload(client)
    client.put("/api/files/" + sid + "/permission", json={"enabled": True}).raise_for_status()
    cid = chat(client)
    done = threading.Event()
    release = threading.Event()
    original = runtime.Evidence.tool

    def slow(self, name, args, *, dense=True, check=None):
        if not dense:
            return original(self, name, args, dense=False, check=check)
        release.wait(3)
        self.cite("late", "late", "late")
        done.set()
        return []

    monkeypatch.setattr(runtime.Evidence, "tool", slow)
    monkeypatch.setattr(runtime, "DENSE_SEARCH_SECONDS", 0.03)
    provider.next = [[search("first"), search("second")], "Answer using [S2]"]
    try:
        result = run(client, cid, "read")
    finally:
        release.set()
    assert done.wait(3)
    assert result[-1]["value"]["status"] == "completed"
    calls = [i for i in provider.inputs[-1] if i.get("type") == "function_call_output"]
    assert [c["call_id"] for c in calls] == ["first", "second"]
    for c in calls:
        value = json.loads(c["output"])
        assert value["search_mode"] == "lexical_only_after_timeout"
        hits = value["results"]
        if isinstance(hits, dict):
            hits = hits["passages"]
        assert [(h["source"], h["ref"]) for h in hits] == [(sid, "S2")]
    with store.db() as db:
        refs = json.loads(db.execute("select refs from turns").fetchone()[0])
    assert len(refs) == 2 and refs[1]["source"] == sid


def test_exhausted_exploration_closes_all_call_ids_and_preserves_final_generation(env, monkeypatch):
    client, provider, _ = env
    monkeypatch.setattr(runtime, "TURN_SECONDS", 3)
    monkeypatch.setattr(runtime, "ANSWER_RESERVE_SECONDS", 2.92)
    choices = []
    original = provider.stream

    async def delayed(inputs, tools, final, cap):
        choices.append(final)
        if len(choices) == 1:
            await asyncio.sleep(0.12)
        async for event in original(inputs, tools, final, cap):
            yield event

    provider.stream = delayed
    provider.next = [[search("a"), search("b")], "Evidence was unavailable."]
    result = run(client, chat(client), "request")
    assert result[-1]["value"]["status"] == "completed"
    assert choices == [False, True]
    replies = [i for i in provider.inputs[-1] if i.get("type") == "function_call_output"]
    assert [i["call_id"] for i in replies] == ["a", "b"]
    assert all(json.loads(i["output"])["error"] == "exploration_time_budget" for i in replies)


def test_revocation_during_search_discards_late_result_and_cancels_delivery(env, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    client, provider, store = env
    sid = upload(client)
    client.put("/api/files/" + sid + "/permission", json={"enabled": True}).raise_for_status()
    cid = chat(client)
    entered, release, done = (threading.Event() for _ in range(3))

    def late_result(self, *args, **kwargs):
        entered.set()
        release.wait(5)
        self.cite(sid, "late", "late")
        done.set()
        return ["discard this result"]

    monkeypatch.setattr(runtime.Evidence, "tool", late_result)
    provider.next = [[search("pending")], "must never be called"]
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(run, client, cid, "look up", files=[sid])
        try:
            assert entered.wait(3)
            client.put("/api/files/" + sid + "/permission", json={"enabled": False}).raise_for_status()
            assert request.result(3)[-1]["value"]["status"] == "cancelled"
        finally:
            release.set()
    assert done.wait(3) and len(provider.inputs) == 1
    with store.db() as db:
        row = db.execute("select answer,refs from turns").fetchone()
        assert row["answer"] == "" and json.loads(row["refs"]) == []
        assert db.execute("select count(*) from items").fetchone()[0] == 0


@pytest.mark.parametrize("mode", ["interactive", "reindex", "revoke_during_reindex"])
def test_encoder_leaves_sqlite_writer_available(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("CHATNEXT_EMBEDDING", "e5")
    monkeypatch.setattr(materials, "encoder", lambda: True)
    monkeypatch.setattr(reindex, "encoder", lambda: True)
    store = Store(tmp_path)
    store.identity("lab")
    store.bind_destination("test")
    with store.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
        db.execute(
            """insert into turns(id,owner,question,answer,status,attachments,epoch,provider,created,workspace)
               values('T1',?,'old question','old answer','completed','[]',0,'test/local',0,'lab')""",
            (owner,),
        )
    roles = []

    def encode(texts, role):
        with sqlite3.connect(tmp_path / "chat.sqlite", timeout=0) as writer:
            writer.execute("begin immediate")
            if mode == "revoke_during_reindex":
                writer.execute("update users set epoch=epoch+1 where id=?", (owner,))
        roles.append(role)
        return [np.ones(materials.contract().dim, np.float32) for _ in texts]

    monkeypatch.setattr(materials, "embed", encode)
    if mode == "interactive":
        with store.db() as db:
            assert materials.record_order(db, owner, 0, "memo", [dict(id="m", title="memo", body="one")])
        assert roles == ["query", "passage"]
    elif mode == "reindex":
        assert reindex.rebuild(store, owner, "lab", "test")["updated_records"] == 2
        assert roles == ["passage"]
    else:
        with pytest.raises(PermissionError, match="permissions_changed"):
            reindex.rebuild(store, owner, "lab", "test")
        with store.db() as db:
            assert db.execute("select count(*) from record_vectors").fetchone()[0] == 0
