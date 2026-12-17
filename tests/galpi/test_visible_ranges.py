"""Frames are only projections. Retrieve the exact missing text in its original lane."""
from copy import deepcopy

import pytest

from galpi.core.context import Exchange, flatten
from tests.core.test_context import prior, store
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.runtime import Run
from tests.galpi.test_packing import collapsed, doc, make, previous, put, raw
from tests.galpi.test_pages import request


def test_plain_and_short_chat_still_send_same_roles_and_no_records(store):
    parent = prior(store, "T1", question="A", answer="B")
    run, frames = make(store, parent, question="C")
    messages, info = run.fit(frames, 8000, None)
    assert messages == flatten(frames)
    assert [item["role"] for item in messages] == ["user", "assistant", "user"]
    assert [item["content"][-1]["text"] for item in messages[::2]] == ["A", "C"]
    assert messages[1]["content"] == "B" and not info["reduced"]


def test_partial_refill_includes_escaped_metadata_in_the_wire_budget(store):
    from galpi.packing import _cost, refill
    source = put(store, raw(10, 100), "guide.txt")
    run, frames = make(store, previous(store, source, 1, answer="first"))
    before = collapsed(frames)
    header = doc(frames[0])
    blocks = before[id(header)]["passages"]
    # The old 24-byte surcharge would admit two passages, then overflow the
    # final escaped request and cause the engine to reject both of them.
    allowance = 24 + sum(_cost(b) for b in blocks[:2])
    initial = limits(flatten(frames))
    items, audit = refill(run, frames, before, {}, allowance)
    assert 0 < limits(items) - initial <= allowance and audit["added_blocks"] == 1
    assert header["passages"] == blocks[:1] and "Partial" in header["access"]
    assert request(run, source=header["ref"], start=2, count=1)["passages"][0]["body"] == blocks[1]["body"]


@pytest.mark.parametrize("side", ["question", "answer"])
def test_original_can_be_restored_exactly_from_disclosed_offsets(store, side):
    body = "원래 제목\n" + "상세 자료 🌱️ 및 조건\n" * 331
    parent = prior(store, "T1", **{side: body})
    run, frames = make(store, parent, question="짧은 질문")
    kept, _ = run.fit(frames, 3400, None, as_frames=True)
    assert kept[0].source == parent
    meta = kept[0].shortened[side]
    exact = getattr(kept[0], side)
    assert body.startswith(exact) and "생략" not in exact
    assert meta["omitted"] == [len(exact), len(body)] and meta["original"] == parent
    assert kept[-1].question == "짧은 질문"
    page = {"next_read": dict(source=meta["read_from"], start=1, count=1)}
    while "next_read" in page:
        request_range = page["next_read"]
        page = request(run, **request_range)
        assert page["role"] == side and page["source"] == parent and page['start'] == len(exact)
        assert page["body"] and len(page["body"]) <= 900
        exact += page["body"]
    assert exact == body
    with store.db() as db:
        db.execute("insert into withheld values('self',?)", (parent,))
    assert "error" in request(run, **request_range)


def test_recent_large_reply_and_correction_stay_together_without_reordering():
    history = [Exchange(f"T{i}",f"turn {i}", "x"*2100) for i in range(16)]
    current = "portion\n" * 568
    history.extend([Exchange("Td", "start", current), Exchange("Tc", "title variant", "yes", correction=True),
                    Exchange("Tnow", "continue", None)])
    frames, trace = Run.fit(deepcopy(history), 14800, None, as_frames=True)
    assert limits(flatten(frames)) <= 14800 and trace["reduced"]
    assert frames[-3:] == history[-3:]
    order = [h.source for h in history]
    indexes = [order.index(f.source) for f in frames]
    assert indexes == sorted(set(indexes))
    for f in frames:
        if f.answer:
            assert f.answer == history[order.index(f.source)].answer[:len(f.answer)]


def test_selected_original_and_hidden_turn_never_gain_extra_instructions():
    selected = Exchange("T0", "first", "A"*2500)
    hidden = Exchange("T1", "B"*6400, None, addressable=False)
    history = [selected, hidden, Exchange("T2", "later", "C"*1600),
               Exchange("Tnow", "current", None, selected="T0")]
    frames, _ = Run.fit(deepcopy(history), 7000, "T0", as_frames=True)
    assert frames[0] == selected and frames[-1].question == "current"
    private = next(f for f in frames if f.source == "T1")
    assert not private.answer and "read_from" not in private.shortened["question"]
    assert "T1@" not in dump(flatten(frames))
    assert limits(flatten(frames)) <= 7000
