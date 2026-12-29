"""Local transport tests for bounded Solar cutoff recovery."""
import asyncio
import json

import httpx2
import pytest

from galpi.core import solar
from tests.core.test_context import prior, store
from tests.core.test_execution import Recover, marker, read, run
from tests.core.test_solar import QUESTION, TOOLS, _collect, _response, transport


class Long(Recover):
    length_recovery_cap = 32768
    empty_recovery_output_cap = 0


def cut(body="", **overrides):
    output = [dict(type="lab_reasoning")]
    if body:
        output.append(dict(type="message", content=[dict(text=body)]))
    data = dict(status="incomplete", partial=body, finish_reason="length", output=output,
                incomplete_details={"reason": "max_output_tokens"},
                usage=dict(input_tokens=1000, output_tokens=16384, total_tokens=17384))
    return data | overrides


@pytest.mark.parametrize("partial", ["", "수정 전 표|", " "])
@pytest.mark.parametrize("fails", [True, False])
def test_single_retry_streamed_and_empty(store, partial, fails):
    wire = Long([cut(partial), cut("미완") if fails else "완성"])
    row, events = run(store, None, wire)
    assert len(wire.calls) == 2 and wire.calls[1][1:] == (True, 32768)
    assert wire.calls[0][0] == wire.calls[1][0]
    assert row["status"] == ("incomplete" if fails else "completed")
    if not fails:
        assert row["answer"] == "완성" and events.count(("retry", "")) == 1
    elif partial.strip():
        assert row["answer"] == partial and ("retry", "") not in events
        assert ("delta", "미완") not in events
    reports = json.loads(row["receipts"])
    assert sum(r.get("operation") == "output_recovery" for r in reports) == 1


@pytest.mark.parametrize("first", [
    cut(usage={}), cut(finish_reason="stop"), cut(discarded_tool_markup=1),
    cut(output=[read("T1")]),
    cut(usage={"input_tokens": 100, "output_tokens": 16384, "total_tokens": 100}),
    cut(usage={"input_tokens": 250000, "output_tokens": 16384, "total_tokens": 266384}),
    marker(), "정상",
])
def test_no_invalid_recovery(store, first):
    wire = Long([first])
    row, _ = run(store, None, wire)
    assert len(wire.calls) == 1
    assert row["status"] == ("completed" if first == "정상" else "incomplete")


def test_retry_after_read_once(store):
    tid = prior(store, "Tnote", question="첫 질문", answer="도서관")
    wire = Long([[read(tid)], cut("중간"), "최종"])
    row, events = run(store, tid, wire)
    assert len(wire.calls) == 3 and wire.calls[-1][1:] == (True, 32768)
    assert row["answer"] == "최종"
    assert sum(k == "tool" for k, _ in events) == 1
    assert sum(i.get("type") == "function_call_output" for i in wire.calls[2][0]) == 1


def test_empty_replacement_keeps_partial(store):
    wire = Long([cut("진행 중"), ""])
    row, events = run(store, None, wire)
    assert row["answer"] == "진행 중" and row["status"] == "incomplete"
    assert not any(k == "retry" for k, _ in events)


def test_cancellation_no_replacement(store):
    class Stop(Long):
        async def stream(self, *args):
            if self.calls:
                raise asyncio.CancelledError()
            async for event in super().stream(*args):
                yield event

    wire = Stop([cut("일부")])
    row, _ = run(store, None, wire)
    assert row["status"] == "cancelled" and row["answer"] == "일부"


def test_revocation_during_replacement(store):
    class Pull(Long):
        async def stream(self, *args):
            async for kind, item in super().stream(*args):
                if len(self.calls) == 2 and kind == "response":
                    with store.db() as db:
                        db.execute("update users set epoch=epoch+1 where id='self'")
                yield kind, item

    wire = Pull([cut("부분"), "숨김"])
    row, events = run(store, None, wire)
    assert row["status"] == "cancelled" and not row["answer"]
    assert ("delta", "숨김") not in events


def test_output_ceiling_with_and_without_tools(tmp_path, transport):
    requests, responses = transport
    p = solar.provider(tmp_path / "meter", api_key="synthetic-only", limit_usd=.3)
    for final, cap in [(False, 32769), (True, 0), (True, 32769)]:
        with pytest.raises(solar.ProviderProblem, match="invalid_output_cap"):
            _collect(p.stream(QUESTION, TOOLS, final, cap))
    responses.append(_response({"content": "공개"}))
    _collect(p.stream(QUESTION, TOOLS, True, 32768))
    assert len(requests) == 1
    body = json.loads(requests[0])
    assert body["max_tokens"] == 32768 and "tools" not in body and body["reasoning_effort"] == "high"


@pytest.mark.parametrize("last,remedies,status", [
    (cut(tool_results_as_reference=True), ["정상"], "completed"),
    (cut("미완", tool_results_as_reference=True), [cut("보완 실패")], "incomplete"),
    (marker(), ["회복"], "completed"),
    (marker(), [marker()], "incomplete"),
    ("단번에 완료", [], "completed"),
    (cut(output=[read("T0")]), [], "incomplete"),
])
def test_terminal_after_four_tool_rounds(store, last, remedies, status):
    tid = prior(store, "Tnote")
    wire = Long([[read(tid, str(i))] for i in range(4)] + [last] + remedies)
    row, events = run(store, tid, wire)
    assert len(wire.calls) == 5 + len(remedies)
    assert [final for _, final, _ in wire.calls] == [False] * 4 + [True] * (1 + len(remedies))
    assert sum(k == "tool" for k, _ in events) == 4
    assert row["status"] == status
    if remedies:
        assert wire.calls[4][0] == wire.calls[5][0]
        assert sum(x.get("operation") in ("output_recovery", "tool_text_recovery")
                   for x in json.loads(row["receipts"])) == 1
    if isinstance(last, dict) and last.get("tool_results_as_reference"):
        assert wire.calls[-1][2] == 32768
        assert not json.loads(row["receipts"])[-1]["text_recovery"]
        assert row["answer"] == ("정상" if status == "completed" else "미완")


def test_other_provider_no_sixth_request(store):
    tid = prior(store, "Tnote")
    wire = Recover([[read(tid, str(i))] for i in range(4)] + [marker()])
    row, _ = run(store, tid, wire)
    assert len(wire.calls) == 5 and row["status"] == "incomplete"


@pytest.mark.parametrize("quota,second,expected", [
    (.20, "정상 완성본", "completed"),
    (.20, "", "incomplete"),
    (.060, None, "failed"),
])
def test_real_stream_contract_on_cutoff(store, tmp_path, transport, quota, second, expected):
    """SSE to storage and UI, including the second-call reserve."""
    requests, responses = transport
    p = solar.provider(tmp_path / "meter", api_key="synthetic-only", limit_usd=quota)
    # Simulate a caller with a smaller first budget. The default starts at 32k.
    p.capabilities = solar.Capabilities(p.profile.window, 16384)
    first = _response({"content": "쓰던 부분"}, finish="length").text
    first = first.replace('"completion_tokens": 8', '"completion_tokens": 16384')
    first = first.replace('"total_tokens": 20', '"total_tokens": 16396')
    responses.append(httpx2.Response(200, text=first))
    if second is not None:
        responses.append(_response({"content": second}))
    row, events = run(store, None, p)
    assert row["status"] == expected
    assert row["answer"] == (second or "쓰던 부분")
    assert len(requests) == 1 + (second is not None)
    assert events.count(("retry", "")) == bool(second)
    bodies = [json.loads(x) for x in requests]
    if len(bodies) == 2:
        assert bodies[0]["messages"] == bodies[1]["messages"]
        assert bodies[1]["max_tokens"] == 32768 and "tools" not in bodies[1]
    else:
        assert events[-1][1]["error"] == "evaluation_budget_limit"
    assert sum(k == "done" for k, _ in events) == 1


def test_full_length_does_not_repeat_the_same_solar_call(store, tmp_path, transport):
    requests, responses = transport
    p = solar.provider(tmp_path / "meter", api_key="synthetic-only", limit_usd=.2)
    first = _response({"content": "원고 일부"}, finish="length").text
    first = first.replace('"completion_tokens": 8', '"completion_tokens": 32768')
    first = first.replace('"total_tokens": 20', '"total_tokens": 32780')
    responses.append(httpx2.Response(200, text=first))
    row, events = run(store, None, p)
    assert row["status"] == "incomplete" and row["answer"] == "원고 일부"
    assert len(requests) == 1 and json.loads(requests[0])["max_tokens"] == 32768
    assert not any(k == "retry" for k, _ in events)


def test_real_stream_protocol_error_never_retries(store, tmp_path, transport):
    requests, responses = transport
    p = solar.provider(tmp_path / "meter", api_key="synthetic-only", limit_usd=.2)
    responses.append(_response({"content": "일부"}, finish="length", done=False))
    row, events = run(store, None, p)
    assert len(requests) == 1 and row["status"] == "failed"
    assert not any(k == "retry" for k, _ in events)
