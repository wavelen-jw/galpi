"""Exact, revocable conversation references. No reference grants access by itself."""
import json
import pytest

from astra_agent.tests.test_context import store, prior, scene, read, POLICY
from astra_agent.tests.test_execution import Wire, run, read as call


@pytest.mark.parametrize("side", ["question", "answer"])
@pytest.mark.parametrize("search_first", [False, True])
def test_one_number_per_turn_interval(store, side, search_first):
    text = "cobalt 문장📌"
    tid = prior(store, "Tnote", **{side: text})
    _, ev = scene(store, tid)
    locate = tid + "@" + side + ":0-" + str(len(text))

    def lookup():
        hits = ev.tool("search", dict(collection="conversations", query="cobalt", source=None), dense=False)
        return next(h for h in hits if h["range_source"] == locate)

    def exact():
        return read(ev, locate)

    first, second = (lookup, exact) if search_first else (exact, lookup)
    number = first()["ref"]
    original = ev.refs.copy()
    assert second()["ref"] == number and ev.refs[:len(original)] == original
    result = read(ev, number)
    assert result["body"] == text and result["role"] == side
    assert not {"question", "answer"}.intersection(result)
    part = read(ev, locate.rsplit("-", 1)[0] + "-3")
    assert part["ref"] != number and read(ev, part["ref"])["body"] == "cob"
    assert ev.cite("Tother", side + ":0-" + str(len(text)), "same title") != number
    with store.db() as db:
        db.execute("insert into withheld values('self',?)", (tid,))
    with pytest.raises(PermissionError):
        read(ev, number)


def test_selected_answer_via_tool_and_unchanged_other_side(store):
    tid = prior(store, "Tnote", question="question", answer="original answer")
    wire = Wire([[call("S1")], "done"])
    row, _ = run(store, tid, wire, target=tid)
    assert row["status"] == "completed"
    from_tool = next(i for i in wire.calls[-1][0] if i.get("type") == "function_call_output")
    hit = json.loads(from_tool["output"])
    assert hit["role"] == "answer" and hit["body"] == "original answer" and "question" not in hit
    assert len(json.loads(row["refs"])) == 1


@pytest.mark.parametrize("denied", ["owner", "workspace", "destination", "sibling", "cancelled", "epoch", "policy"])
def test_reference_checks_current_grant_again(store, denied):
    overrides = {"owner": dict(owner="other"), "workspace": dict(workspace="unrelated"),
                 "destination": dict(provider="elsewhere/v1/history=0/web=0"),
                 "cancelled": dict(status="cancelled"),
                 "policy": dict(provider=POLICY.replace("history=0", "history=1"))}
    tid = prior(store, "Torigin", **overrides.get(denied, {}))
    head = prior(store, "Tnext", None if denied == "sibling" else tid)
    _, ev = scene(store, head)
    if denied == "epoch":
        with store.db() as db:
            db.execute("update users set epoch=epoch+1 where id='self'")
    for loc in ("answer", "record", "answer:0-3"):
        with pytest.raises((PermissionError, ValueError)):
            read(ev, ev.cite(tid, loc, "previous answer"))

