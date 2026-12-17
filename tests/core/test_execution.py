"""End-to-end through a disposable store. Deliberately no server or network."""
import asyncio
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from galpi.core.engine import generate
from tests.core.test_context import prior, store, POLICY
from galpi.backend.compaction import Capabilities
from galpi.backend.materials import ingest
from galpi.backend.store import dump


class Wire:
    capabilities = Capabilities(524288, 16384)
    key = POLICY.partition("/history=")[0]
    empty_recovery_output_cap = 24576

    def __init__(self, actions):
        self.actions = iter(actions)
        self.calls = []

    async def stream(self, inputs, tools, final, cap):
        self.calls.append((deepcopy(inputs), final, cap))
        action = next(self.actions)
        if isinstance(action, str):
            if action:
                yield "delta", action
            yield "response", dict(status="completed", output=[])
        elif isinstance(action, list):
            yield "delta", "임시 안내"
            yield "response", dict(status="completed", output=action)
        else:
            if action.get("partial"):
                yield "delta", action.pop("partial")
            yield "response", action


def read(s, i="a"):
    return dict(type="function_call", name="read", call_id=i,
                arguments=dump(dict(source=s, start=1, count=1)))


def run(st, head, wire, target=None, question="앞서 지정한 문서를 참조해줘."):
    tid = prior(st, "Tactive", head, question=question, status="running", answer="")
    opts = SimpleNamespace(history=False, target=target, correction=False, web=False)
    events = []

    async def emit(*event):
        events.append(event)

    asyncio.run(generate(st, "self", tid, opts, wire, emit))
    with st.db() as db:
        row = dict(db.execute("select * from turns where id=?", (tid,)).fetchone())
    assert events[-1][0] == "done" and sum(k == "done" for k, _ in events) == 1
    assert row["status"] == events[-1][1]["status"]
    return row, events


def test_selected_original_and_short_corrections_survive(store):
    body = "본문" * 4000 + "가운데 원문" + "문단" * 4000
    sid = parent = prior(store, "Tmain", answer=body)
    for i in range(235):
        parent = prior(store, "T"+str(i), parent, question="수정 "+str(i), answer="폭"*550)
    wire = Wire(["확인"])
    row, _ = run(store, parent, wire, sid)
    items, final, cap = wire.calls[0]
    assert row["status"] == "completed"
    assert not final and items[1]["content"] == body
    assert all(f"수정 {i}" in dump(items) for i in [0, 122, 234])
    assert "selected_answer" in dump(items[-1])


def test_index_only_has_live_tool_capacity(store):
    head = None
    ids = []
    for i in range(4):
        text = "문서번호 " + str(i) + ("흰" * 45000)
        sid = ingest(store, "self", f"manual{i}.txt", text.encode())
        ids.append(sid)
        with store.db() as db:
            db.execute("update sources set approved=1 where id=?", (sid,))
        head = prior(store, "Tdoc"+str(i), head, attachments=dump([sid]))
    wire = Wire([[read(ids[0])], "최종 답변"])
    row, events = run(store, head, wire)
    items, final, _ = wire.calls[0]
    assert not final and "문서번호 0" not in dump(items)
    assert ids[0] in dump(items) and "Only file index" in dump(items)
    assert "문서번호 0" in wire.calls[1][0][-1]["output"]
    assert row["answer"] == "최종 답변" and ("retry", "") in events
    assert row["status"] == "completed"


def exhausted(**extra):
    return dict(status="incomplete", output=[], incomplete_details={"reason":"max_output_tokens"},
                usage={"input_tokens":50,"output_tokens":16384,"total_tokens":16434}, **extra)


def test_limit_recovery_once_after_reads(store):
    parent = prior(store, "Tone")
    wire = Wire([[read(parent)],exhausted(),"성공"])
    row, _ = run(store, parent, wire)
    assert row["answer"] == "성공" and row["status"] == "completed"
    assert wire.calls[1][0] == wire.calls[2][0]
    assert wire.calls[-1][1:] == (True,24576)
    assert sum(x.get("type") == "function_call_output" for x in wire.calls[-1][0]) == 1


@pytest.mark.parametrize("calls,count,answer", [
    ([""], 1, ""),
    ([exhausted(partial="일부")], 1, "일부"),
    ([exhausted(), exhausted()], 2, ""),
])
def test_never_claim_success_for_empty_or_partial(store, calls, count, answer):
    wire = Wire(calls)
    row, _ = run(store, None, wire)
    assert len(wire.calls) == count and row["status"] == "incomplete" and row["answer"] == answer


def test_duplicate_tool_rejected_before_execution(store):
    wire = Wire([[read("T1"),read("T1")]])
    row, _ = run(store, prior(store, "T1"), wire)
    assert row["status"] == "failed" and not row["answer"]
    assert not any(r.get("operation") == "client_tool" for r in json.loads(row["receipts"]))


def test_never_silently_clip_current(store):
    wire = Wire([])
    row, events = run(store, None, wire, question="가"*199000)
    assert not wire.calls and row["status"] == "incomplete"
    assert events[-1][1]["error"] == "source_recovery_budget"


class Recover(Wire):
    def recovery_size(self, _):
        return 12000

    async def recover_tool_only(self, items, cap):
        async for event in self.stream(items, [], True, cap):
            yield event


def marker():
    return dict(status="incomplete", output=[], finish_reason="stop", partial="\n",
                incomplete_details={"reason": "provider_tool_text_only"},
                usage={"input_tokens":115000, "output_tokens":220, "total_tokens":115220})


@pytest.mark.parametrize("last,status", [("회복한 본문", "completed"), (marker(), "incomplete")])
def test_tool_only_finishes_once_and_never_replays_a_lookup(store, last, status):
    class Final(Recover):
        capabilities = Capabilities(524288, 16384)

        async def stream(self, inputs, tools, final, cap):
            async for kind, item in super().stream(inputs, tools, final, cap):
                if kind == "response" and len(self.calls) == 1:
                    item["usage"] = {"total_tokens": 120000}
                yield kind, item

    head = prior(store, "T1")
    wire = Final([[read(head)], marker(), last])
    row, events = run(store, head, wire, question="길"*66000)
    assert [x[1] for x in wire.calls] == [False, True, True]
    assert len([x for x in events if x[0]=="tool"]) == 1
    assert row["status"] == status and row["answer"].strip() == (last if isinstance(last,str) else "")
    assert sum(r.get("operation")=="tool_text_recovery" for r in json.loads(row["receipts"])) == 1


def test_no_markup_recovery_on_generic_empty_stop_or_first_call(store):
    wire = Recover([marker()])
    row, _ = run(store, None, wire)
    assert row["status"] == "incomplete" and len(wire.calls)==1
