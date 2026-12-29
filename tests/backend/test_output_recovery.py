import json

import pytest
from tests.backend.test_chat import chat, run
from tests.backend.test_chat import env as env

from galpi.backend.runtime import Luna
from galpi.backend.store import digest, dump


def test_receipt_binds_the_selected_providers_guide(env, monkeypatch):
    client, provider, _ = env
    monkeypatch.setattr(provider, "instructions", Luna.instructions, raising=False)
    original = provider.stream
    settings = []

    async def observe(items, tools, final, cap):
        settings.append(digest(dump([provider.instructions, tools, provider.key]).encode()))
        async for event in original(items, tools, final, cap):
            yield event

    monkeypatch.setattr(provider, "stream", observe)
    events = run(client, chat(client), "문서의 적용 범위를 알려 줘.")
    assert events[-1]["value"]["status"] == "completed"
    assert len(settings) == 1
    assert [r["settings_sha256"] for r in events[-1]["value"]["receipts"] if "settings_sha256" in r] == settings


def test_luna_ceiling_on_first_generation_and_tool_followup(env):
    c, p, _ = env
    p.output_cap = Luna.output_cap
    p.next = [
        [
            dict(
                type="function_call",
                name="read",
                call_id="c1",
                arguments='{"source":"missing","start":1,"count":1}',
            )
        ],
        "answer",
    ]
    caps = []
    original = p.stream

    async def observed(items, tools, final, cap):
        caps.append(cap)
        async for event in original(items, tools, final, cap):
            yield event

    p.stream = observed
    events = run(c, chat(c), "자료를 읽어줘")
    assert events[-1]["value"]["status"] == "completed"
    assert caps == [32768, 32768]
    assert Luna.capabilities.output == Luna.output_cap == 32768


def test_luna_at_full_ceiling_does_not_repeat_incomplete(env):
    c, p, _ = env
    p.output_cap = Luna.output_cap
    p.recovery_output_cap = Luna.recovery_output_cap
    p.empty_recovery_output_cap = Luna.empty_recovery_output_cap
    caps = []

    async def incomplete(items, tools, final, cap):
        caps.append(cap)
        yield (
            "response",
            dict(
                status="incomplete",
                output=[],
                usage={"total_tokens": 33384, "input_tokens": 616, "output_tokens": 32768},
                incomplete_details={"reason": "max_output_tokens"},
            ),
        )

    p.stream = incomplete
    events = run(c, chat(c), "long")
    assert caps == [32768]
    assert events[-1]["value"]["status"] == "incomplete"
    assert not any(e["type"] == "retry" for e in events)


@pytest.mark.parametrize("last_status", ["completed", "incomplete"])
def test_recovery_preserves_input_replaces_deltas_and_replays_completed_only(
    env, last_status
):
    c, p, s = env
    p.recovery_output_cap = 16384
    calls = []

    async def response(items, tools, final, cap):
        index = len(calls)
        calls.append((json.loads(json.dumps(items)), cap))
        text = ["old partial", "replacement", "followup"][index]
        status = ["incomplete", last_status, "completed"][index]
        yield "delta", text
        yield (
            "response",
            dict(
                status=status,
                id=f"attempt{index}",
                usage=dict(total_tokens=101, input_tokens=100),
                incomplete_details={"reason": "max_output_tokens"}
                if status == "incomplete"
                else None,
                output=[
                    dict(type="reasoning", encrypted_content=f"private-{index}"),
                    dict(
                        type="message",
                        role="assistant",
                        content=[dict(type="output_text", text=text)],
                    ),
                ],
            ),
        )

    p.stream = response
    cid = chat(c)
    events = run(c, cid, "draft")
    assert [e["value"] for e in events if e["type"] == "retry"] == [""]
    assert calls[0][0] == calls[1][0] and [cap for _, cap in calls] == [8192, 16384]
    t = c.get("/api/chats/" + cid).json()["turns"][0]
    assert t["answer"] == "replacement" and t["status"] == last_status
    run(c, cid, "continue")
    contents = json.dumps(calls[-1][0])
    assert "old partial" not in contents and "private-0" not in contents
    assert ("private-1" in contents) == (last_status == "completed")


def test_recovery_admission_checks_reason_and_cumulative_budget(env):
    c, p, _ = env
    p.recovery_output_cap = 16384
    for reason, usage in [("max_output_tokens", 490000), ("content_filter", 12)]:
        caps = []

        async def result(items, tools, final, cap):
            caps.append(cap)
            yield (
                "response",
                dict(
                    status="incomplete",
                    output=[],
                    incomplete_details={"reason": reason},
                    usage=dict(total_tokens=usage, input_tokens=100),
                ),
            )

        p.stream = result
        events = run(c, chat(c), "a")
        assert caps == [8192] and events[-1]["value"]["status"] == "incomplete"


@pytest.mark.parametrize("action", ["stop", "withdraw"])
def test_interrupted_recovery_never_enters_next_branch(env, action):
    import asyncio
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from tests.backend.test_chat import upload

    c, p, store = env
    seen = threading.Event()
    p.recovery_output_cap = 16384
    cid = chat(c)
    sid = upload(c)
    c.put(
        "/api/files/" + sid + "/permission", json={"enabled": True}
    ).raise_for_status()

    async def response(items, tools, final, cap):
        if cap > 8192:
            seen.set()
            await asyncio.Event().wait()
        yield "delta", "unfinished"
        yield (
            "response",
            dict(
                id="short",
                status="incomplete",
                incomplete_details={"reason": "max_output_tokens"},
                usage={"input_tokens": 180, "total_tokens": 200},
                output=[dict(type="reasoning", encrypted_content="test-attempt-only")],
            ),
        )

    p.stream = response
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run, c, cid, "synthetic draft", files=[sid])
        assert seen.wait(10)
        rid = c.get("/api/chats/" + cid).json()["head"]
        if action == "stop":
            c.post("/api/runs/" + rid + "/stop").raise_for_status()
        else:
            c.put(
                "/api/files/" + sid + "/permission", json={"enabled": False}
            ).raise_for_status()
        assert future.result(timeout=10)[-1]["value"]["status"] == "cancelled"
    with store.db() as db:
        row = db.execute(
            "select owner,epoch,provider from turns where id=?", (rid,)
        ).fetchone()
        assert store.replay(db, row["owner"], rid, row["epoch"], row["provider"]) == []
        if action == "withdraw":
            assert (
                db.execute(
                    "select count(*) from items where turn=?", (rid,)
                ).fetchone()[0]
                == 0
            )
