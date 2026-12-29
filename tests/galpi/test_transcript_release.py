"""Final authorization covers every byte, including the first stream chunk."""
import json
import pytest
from tests.galpi.test_clovanote_connector import (
    notes_lab, settings, browsers, site, connect, stages, _thread,
)


@pytest.mark.parametrize("outcome", ["withdrawn", "changed", "unavailable", "cancelled", "ok"])
def test_private_reply_after_final_check(notes_lab, monkeypatch, outcome):
    member, portal, model = notes_lab
    c = member()
    _, _, selected = stages(c, connect(c))
    path = _thread(c)
    original = model.stream
    secret = "합성 비공개 검토안"
    model.replies = [secret]

    async def delayed(*args, **kwargs):
        async for event in original(*args, **kwargs):
            yield event
            if event[0] == "delta":
                with c.web.db() as db:
                    assert not db.execute("SELECT 1 FROM turns WHERE answer LIKE ?", ("%"+secret+"%",)).fetchone()
                if outcome == "cancelled":
                    with c.web.db() as db:
                        db.execute("UPDATE run_leases SET cancelled=1 WHERE turn IN (SELECT id FROM turns WHERE status='running')")
                elif outcome == "changed":
                    portal.data["staff"]["note-1"]["scripts"][0]["text"] = "변경된 발언"
                elif outcome != "ok":
                    portal.status = 403 if outcome == "withdrawn" else 503

    monkeypatch.setattr(model, "stream", delayed)
    response = c.post(path + "/send", json=dict(text="회의 내용", model="luna", approve=True,
                      auto_tools=True, use_attached=True, connectors=[selected["token"]]))
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    done = events[-1]["value"]
    assert len(model.inputs) == 1
    if outcome != "cancelled":
        assert any(e["type"] == "phase" and e["value"] == "source_recheck" for e in events)
    with c.web.db() as db:
        row = db.execute("SELECT status,answer,refs FROM turns WHERE id=?", (done["turn"],)).fetchone()
        if outcome == "ok":
            assert done["status"] == row[0] == "completed" and row[1] == secret
            assert [e["value"] for e in events if e["type"] == "delta"] == [secret]
        else:
            assert done["status"] == row[0] == "cancelled"
            assert not row[1] and not json.loads(row[2]) and secret not in response.text
            assert not db.execute("SELECT 1 FROM items WHERE turn=?", (done["turn"],)).fetchone()
