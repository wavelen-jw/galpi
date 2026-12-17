import asyncio
from dataclasses import replace
import json
import threading
from concurrent.futures import ThreadPoolExecutor
import pytest

from tests.backend.test_chat import env as env, chat, run, upload
from galpi.backend.compaction import Capabilities, read_checkpoint
from galpi.backend.local import Local, chat_messages
from galpi.backend.store import dump


def setup(env, mode="portable", n=5):
    c, p, s = env
    p.compaction_mode = "full"
    p.capabilities = Capabilities(100000, 1024, native=False)
    p.compact_at = 13000
    summaries = []

    async def summarize(packet, cap):
        summaries.append(json.loads(packet))
        return dict(
            status="completed",
            text="Historical datum 372, deadline Friday.",
            usage={"total_tokens": 200},
        )

    p.summarize = summarize
    cid = chat(c)
    for i in range(n):
        p.next = ["receipt " + str(i) + " repeated " * 690]
        run(c, cid, "visible " + str(i), workspace="alpha")
    p.compaction_mode = mode
    return c, p, s, cid, summaries


def packet(s):
    with s.db() as db:
        return json.loads(
            db.execute(
                "select body from items where kind='portable' order by rowid desc limit 1"
            ).fetchone()[0]
        )


def test_repeated_boundaries_full_restore_and_tool_pairs(env):
    c, p, s, cid, summary = setup(env)
    call = dict(
        type="function_call",
        call_id="pair",
        name="read",
        arguments=dump(dict(source="missing", start=1, count=1)),
    )
    p.next = [[call], "new answer"]
    assert run(c, cid, "next")[-1]["value"]["status"] == "completed"
    assert len(summary) == 1 and "receipt 0" not in str(p.inputs[-2])
    q = packet(s)
    assert len(q["turns"]) == 3 and q["scope"]["workspace"] == "alpha"
    assert [i.get("call_id") for i in p.inputs[-1] if i.get("call_id")] == [
        "pair",
        "pair",
    ]
    run(c, cid, "follow up")
    q2 = packet(s)
    assert q2["previous"] == q["fingerprint"] and len(summary) == 2
    p.compaction_mode = "full"
    run(c, cid, "verbatim")
    assert "receipt 0" in str(p.inputs[-1]) and q["summary"] not in str(p.inputs[-1])


@pytest.mark.parametrize("result", ["incomplete", "bad_handle", "error", "budget"])
def test_rejected_summary_preserves_full(env, result):
    c, p, s, cid, _ = setup(env)
    if result == "budget":
        p.capabilities = replace(p.capabilities, window=31000)

    async def broken(packet, cap):
        if result == "error":
            raise TimeoutError()
        return dict(
            status="incomplete" if result == "incomplete" else "completed",
            text="[S77]",
            reason="max_output_tokens",
            usage={"total_tokens": 88},
        )

    p.summarize = broken
    done = run(c, cid, "finish")[-1]["value"]
    assert done["status"] == "completed"
    assert any(
        r.get("operation") in {"portable", "portable_failure", "portable_budget"}
        for r in done["receipts"]
    )
    with s.db() as db:
        assert not db.execute("select 1 from items where kind='portable'").fetchone()
    if result != "budget":
        assert "receipt 0" in str(p.inputs[-1])


@pytest.mark.parametrize(
    "code,status,should_use",
    [
        ("compaction_not_supported", 400, True),
        ("permission_denied", 403, False),
        ("model_not_found", 404, False),
        ("timeout", 503, False),
    ],
)
def test_auto_fallback_only_on_capability(env, code, status, should_use):
    c, p, s, cid, summaries = setup(env, "auto")
    p.capabilities = replace(p.capabilities, native=True)

    class Error(RuntimeError):
        pass

    async def fail(items):
        e = Error(code)
        e.code = code
        e.status_code = status
        raise e

    p.compact = fail
    d = run(c, cid, "try")[-1]["value"]
    assert bool(summaries) == should_use and (d["status"] == "completed") == should_use
    if should_use:
        p.compaction_mode = "native"
        assert run(c, cid, "explicit")[-1]["value"]["status"] == "failed"


def test_native_complete_window_and_selected_boundary(env):
    c, p, s, cid, _ = setup(env, "native", 7)
    p.capabilities = replace(p.capabilities, native=True)
    raw = {"type": "compaction", "encrypted_content": "opaque-local-test"}

    async def compact(old):
        assert "receipt 4" not in str(old)
        return [{"role": "user", "content": "retained element"}, raw], {
            "total_tokens": 200
        }

    p.compact = compact
    target = c.get("/api/chats/" + cid).json()["turns"][4]["id"]
    d = run(c, cid, "edit", target=target)[-1]["value"]
    assert d["status"] == "completed"
    assert p.inputs[-1][0]["content"] == "retained element" and p.inputs[-1][1] == raw
    assert "receipt 4" in str(p.inputs[-1])


def test_branch_model_workspace_destination_and_withheld(env):
    c, p, s, cid, _ = setup(env)
    run(c, cid, "checkpoint")
    cp = packet(s)
    with s.db() as db:
        writer = dict(
            db.execute("select * from turns where id=?", (cp["writer"],)).fetchone()
        )
        owner = writer["owner"]
        epoch = writer["epoch"]

        def read(key, head=writer["id"], scope="alpha", identity=owner):
            row = writer | dict(provider=key, workspace=scope, owner=identity)
            rows = s.admitted(db, identity, head, epoch, key, scope)
            return read_checkpoint(db, row, rows, len(rows)), s.replay_rows(
                db, rows, True
            )

        assert read(writer["provider"])[0]
        sibling = c.post(
            "/api/chats/" + cid + "/branch", json={"before": writer["id"]}
        ).json()["id"]
        assert not read(
            writer["provider"], c.get("/api/chats/" + sibling).json()["head"]
        )[0]
        s.add_items(
            db,
            writer["id"],
            "output",
            [{"type": "reasoning", "encrypted_content": "opaque-private"}],
        )
        cp2, items = read(writer["provider"].replace("wire/", "other/"))
        assert cp2 and "opaque-private" not in str(items)
        for key in (
            "other/wire/history=0/web=0",
            writer["provider"].replace("history=0", "history=1"),
        ):
            assert not read(key)[0]
        assert not read(writer["provider"], scope="beta")[0]
        assert not read(writer["provider"], identity="another-user")[0]
        db.execute("insert into withheld values(?,?)", (owner, cp["turns"][0]))
        assert not read(writer["provider"])[0]


@pytest.mark.parametrize(
    "action",
    [
        "correction",
        "revoke",
        "memory_delete",
        "memory_off",
        "delete_chat",
        "destination",
    ],
)
def test_invalidation_erases_portable(env, action):
    c, p, s, cid, _ = setup(env)
    sid = upload(c)
    c.put(f"/api/files/{sid}/permission", json={"enabled": True})
    mid = c.put(
        "/api/memories/new",
        json=dict(body="approved", scope="global", confirmed=True, active=True),
    ).json()["id"]
    # Permission changes invalidate the old answers; create eligible completed history in the new epoch.
    p.compaction_mode = "full"
    for i in range(4):
        p.next = ["valid long answer " * 600]
        run(c, cid, "fresh")
    p.compaction_mode = "portable"
    run(c, cid, "summarize")
    assert packet(s)
    p.compaction_mode = "full"
    if action == "correction":
        run(c, cid, "corrected", correction=True)
    elif action == "revoke":
        c.put(f"/api/files/{sid}/permission", json={"enabled": False})
    elif action == "memory_delete":
        c.delete("/api/memories/" + mid)
    elif action == "memory_off":
        c.put("/api/personalize", json={"enabled": False})
    elif action == "destination":
        s.bind_destination("new")
    else:
        c.delete("/api/chats/" + cid)
    with s.db() as db:
        assert not db.execute("select 1 from items where kind='portable'").fetchone()


def test_cancel_during_summary_does_not_commit(env):
    c, p, s, cid, _ = setup(env)
    started = threading.Event()

    async def pending(packet, cap):
        started.set()
        await asyncio.Event().wait()

    p.summarize = pending
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(run, c, cid, "do it")
        assert started.wait(6)
        tid = c.get("/api/chats/" + cid).json()["head"]
        c.post(f"/api/runs/{tid}/stop").raise_for_status()
        assert job.result(timeout=8)[-1]["value"]["status"] == "cancelled"
    with s.db() as db:
        assert not db.execute("select 1 from items where kind='portable'").fetchone()
    p.compaction_mode = "full"
    assert run(c, cid, "resume")[-1]["value"]["status"] == "completed"


def test_count_error_bounds_and_short_single_call(env):
    c, p, s, cid, summary = setup(env, "full", 0)
    p.capabilities = replace(p.capabilities, exact_count=True)

    async def count(*args):
        raise RuntimeError("count unavailable")

    p.count_input = count
    p.compact_at = 100
    d = run(c, cid, "short")[-1]["value"]
    assert d["status"] == "completed" and len(p.inputs) == 1 and not summary
    assert any(r.get("operation") == "count_failure" for r in d["receipts"])


def test_local_chat_codec_keeps_parallel_call_ids_and_skips_opaque(monkeypatch):
    monkeypatch.setenv("CHATNEXT_LOCAL_PROTOCOL", "chat")
    p = Local("http://127.0.0.1:8910/v1", "thinkingmachines/Inkling-2-Small")
    assert p.key.rsplit("/", 1)[0] == "local/http://127.0.0.1:8910/v1"
    calls = [
        dict(type="function_call", name="read", call_id=k, arguments="{}")
        for k in ("a", "b")
    ]
    results = [
        dict(type="function_call_output", call_id=k, output="{}") for k in ("a", "b")
    ]
    chat = chat_messages(
        [{"type": "reasoning", "encrypted_content": "never-forward"}, *calls, *results]
    )
    assert [t["id"] for t in chat[1]["tool_calls"]] == ["a", "b"] and chat[-1][
        "tool_call_id"
    ] == "b"
    assert "never-forward" not in str(chat)


def test_first_pressure_after_tool_result_keeps_live_pair(env):
    c, p, _, cid, summaries = setup(env)
    p.compact_at = 3200
    p.capabilities = replace(p.capabilities, exact_count=True)

    async def count(items, tools):
        has_pair = any(i.get("call_id") == "current-pair" for i in items)
        has_original = "receipt 0" in str(items)
        return 9000 if has_pair and has_original else 2400

    p.count_input = count
    p.next = [[dict(type="function_call", name="read", call_id="current-pair",
                    arguments=dump(dict(source="missing", start=1, count=1)))], "done"]
    end = run(c, cid, "cross threshold after tool output")[-1]["value"]
    first, last = p.inputs[-2:]
    assert end["status"] == "completed" and len(summaries) == 1, end
    assert "receipt 0" in str(first) and "Historical summary" in str(last)
    assert [i["type"] for i in last if i.get("call_id") == "current-pair"] == [
        "function_call", "function_call_output",
    ]


def test_native_window_is_reused_in_full_on_second_compaction(env):
    c, p, _, cid, _ = setup(env, "native", 7)
    p.capabilities = replace(p.capabilities, native=True)
    previous = [dict(role="user", content="first native result"),
                dict(type="compaction", encrypted_content="opaque-native")]
    submitted = []

    async def compact(items):
        submitted.append(items)
        return previous, {"total_tokens": 200}

    p.compact = compact
    for _ in range(2):
        assert run(c, cid, "continue")[-1]["value"]["status"] == "completed"
    assert submitted[1][:len(previous)] == previous
    assert "receipt 0" not in str(submitted[1])


def test_explicit_native_unverified_rejects_before_generation(env):
    c, p, _, cid, summaries = setup(env, "native", 0)
    result = run(c, cid, "simple")[-1]["value"]
    assert result["status"] == "failed" and result["error"] == "native_compaction_not_verified"
    assert not p.inputs and not summaries


def test_unapproved_summary_destination_blocks_count_and_generate(env):
    c, p, _, cid, summaries = setup(env)
    p.capabilities = replace(p.capabilities, exact_count=True, window=24000)
    p.summary_destination = "other-endpoint"
    counted = []

    async def count_input(items, tools):
        return 14000

    async def count_summary(packet):
        counted.append(packet)
        return 2000

    p.count_input = count_input
    p.count_summary = count_summary
    result = run(c, cid, "do not transfer")[-1]["value"]
    assert result["status"] == "failed" and result["error"] == "summary_destination_not_approved"
    assert not counted and not summaries
