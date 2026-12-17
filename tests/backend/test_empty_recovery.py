import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import threading

import pytest

from galpi.backend import runtime
from tests.backend.test_chat import chat, run, upload, env as env
from tests.backend.test_compaction import setup


CAP = 16384
RESCUE = 24576


def profile(provider, monkeypatch):
    monkeypatch.setattr(provider, "output_cap", CAP, raising=False)
    monkeypatch.setattr(provider, "recovery_output_cap", CAP, raising=False)
    monkeypatch.setattr(provider, "empty_recovery_output_cap", RESCUE, raising=False)


def output(text, label):
    return [
        dict(type="reasoning", encrypted_content=label),
        dict(type="message", role="assistant", content=[dict(type="output_text", text=text)]),
    ]


def exhausted(items=None, *, total=17000, used=CAP, reason="max_output_tokens"):
    if items is None:
        items = [dict(type="reasoning", encrypted_content="failed-attempt-only")]
    return dict(
        status="incomplete", output=items, incomplete_details={"reason": reason},
        usage={"input_tokens": 616, "output_tokens": used, "total_tokens": total},
    )


@pytest.mark.parametrize("success", [True, False])
def test_maximum_empty_retry_replaces_one_attempt_and_saves_only_success(
    env, monkeypatch, success
):
    c, provider, store = env
    profile(provider, monkeypatch)
    calls = []

    async def stream(items, tools, final, cap):
        calls.append((json.loads(json.dumps(items)), final, cap))
        if len(calls) == 1:
            failed = exhausted()
            # The SDK can present the same terminal event more than once.
            yield "response", failed
            yield "response", failed
        elif len(calls) == 2 and not success:
            yield "response", exhausted(used=RESCUE)
        else:
            yield "delta", "final body"
            yield "response", dict(status="completed", output=output("final body", "successful-state"))

    provider.stream = stream
    cid = chat(c)
    events = run(c, cid, "draft")
    assert [(final, cap) for _, final, cap in calls] == [(False, CAP), (True, RESCUE)]
    assert calls[0][0] == calls[1][0]
    assert [e["value"] for e in events if e["type"] == "retry"] == [""]
    assert events[-1]["value"]["status"] == ("completed" if success else "incomplete")
    assert events[-1]["value"]["error"] == (None if success else "max_output_tokens")
    assert any(
        e.get("finish_only") is True for e in events[-1]["value"]["receipts"]
    )
    rid = events[-1]["value"]["turn"]
    with store.db() as db:
        assert db.execute(
            "select count(*) from items where turn=? and kind='incomplete_output'",
            (rid,),
        ).fetchone()[0] == (1 if success else 2)
    run(c, cid, "next")
    replay = json.dumps(calls[-1][0])
    assert "failed-attempt-only" not in replay
    assert ("successful-state" in replay) is success


@pytest.mark.parametrize("state", [
    "normal", "partial_delta", "terminal_body", "filter", "unspent",
    "budget", "time", "network",
])
def test_full_cap_retry_only_for_confirmed_empty_exhaustion(env, monkeypatch, state):
    c, provider, _ = env
    profile(provider, monkeypatch)
    calls = []
    if state == "time":
        monkeypatch.setattr(runtime, "TURN_SECONDS", 4)

    async def stream(items, tools, final, cap):
        calls.append(cap)
        if state == "network":
            raise RuntimeError("stream_disconnected")
        if state in {"normal", "partial_delta"}:
            yield "delta", "visible"
        if state == "normal":
            yield "response", dict(status="completed", output=output("visible", "normal"))
        else:
            yield "response", exhausted(
                output("terminal visible body", "state") if state == "terminal_body" else None,
                reason="content_filter" if state == "filter" else "max_output_tokens",
                total=490000 if state == "budget" else 17000,
                used=12000 if state == "unspent" else CAP,
            )

    provider.stream = stream
    cid = chat(c)
    events = run(c, cid, "one")
    assert calls == [CAP] and not any(e["type"] == "retry" for e in events)
    assert events[-1]["value"]["status"] == (
        "completed" if state == "normal" else "failed" if state == "network" else "incomplete"
    )
    if state == "partial_delta":
        assert c.get(f"/api/chats/{cid}").json()["turns"][0]["answer"] == "visible"


@pytest.mark.parametrize("mode", ["native", "portable", "full"])
def test_retry_keeps_one_completed_tool_pair_and_the_same_context(env, monkeypatch, mode):
    c, provider, _, cid, summaries = setup(env, mode)
    profile(provider, monkeypatch)
    provider.capabilities = replace(provider.capabilities, output=CAP, native=mode == "native")
    compactions = []

    async def compact(items):
        compactions.append(items)
        return [dict(type="compaction", encrypted_content="valid-compact")], {"total_tokens": 32}

    provider.compact = compact
    call = dict(type="function_call", name="read", call_id="prior-tool",
                arguments='{"source":"missing","start":1,"count":1}')
    failed_call = call | {"call_id": "abandoned-tool"}
    calls = []

    async def stream(items, tools, final, cap):
        calls.append((json.loads(json.dumps(items)), final, cap))
        index = len(calls)
        if index == 1:
            yield "response", dict(status="completed", output=[call])
        elif index == 2:
            yield "response", exhausted([failed_call])
        else:
            yield "delta", "final"
            yield "response", dict(status="completed", output=output("final", "valid"))

    provider.stream = stream
    events = run(c, cid, "finish")
    assert events[-1]["value"]["status"] == "completed"
    assert len(calls) == 3 and calls[-1] == (calls[-2][0], True, RESCUE)
    assert [i["call_id"] for i in calls[-1][0] if i.get("call_id")] == ["prior-tool"] * 2
    assert [r["name"] for r in events[-1]["value"]["receipts"] if r.get("operation") == "client_tool"] == ["read"]
    assert len(compactions) == (mode == "native")
    assert len(summaries) == (mode == "portable")


def test_no_empty_retry_beyond_last_generation_slot(env, monkeypatch):
    c, provider, _ = env
    profile(provider, monkeypatch)
    calls = []

    async def stream(items, tools, final, cap):
        calls.append(cap)
        if final:
            yield "response", exhausted()
        else:
            yield "response", dict(status="completed", output=[
                dict(type="function_call", name="read", call_id=f"read-{len(calls)}",
                     arguments='{"source":"missing","start":1,"count":1}')
            ])

    provider.stream = stream
    assert run(c, chat(c), "get answer")[-1]["value"]["error"] == "max_output_tokens"
    assert calls == [CAP] * 5


@pytest.mark.parametrize("action", ["stop", "withdraw"])
def test_cancellation_during_empty_final_retry(env, monkeypatch, action):
    c, provider, store = env
    profile(provider, monkeypatch)
    cid, sid = chat(c), upload(c)
    c.put(f"/api/files/{sid}/permission", json={"enabled": True}).raise_for_status()
    started_retry = threading.Event()

    async def stream(items, tools, final, cap):
        if cap == RESCUE:
            assert final
            started_retry.set()
            await asyncio.Event().wait()
        yield "response", exhausted()

    provider.stream = stream
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run, c, cid, "read original", files=[sid])
        assert started_retry.wait(10)
        rid = c.get(f"/api/chats/{cid}").json()["head"]
        if action == "stop":
            c.post(f"/api/runs/{rid}/stop").raise_for_status()
        else:
            c.put(f"/api/files/{sid}/permission", json={"enabled": False}).raise_for_status()
        assert future.result(timeout=10)[-1]["value"]["status"] == "cancelled"
    with store.db() as db:
        r = db.execute("select owner,epoch,provider from turns where id=?", (rid,)).fetchone()
        assert store.replay(db, r["owner"], rid, r["epoch"], r["provider"]) == []
