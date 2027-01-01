import json
import os
import uuid

import pytest

from galpi import entry_timing
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_teams import panel_host
from tests.galpi.test_website import FRAME, site


def test_startup_only_accepts_bounded_timings(browsers):
    c = browsers()
    register(c)
    ops = c.web.ops
    ops.enabled = True
    path = "/work/ops/event"
    sample = dict(
        event="live.startup",
        trace="a" * 24,
        durationMs=6000,
        outcome=0,
        entryRole=1,
        admissionMs=3500,
        frameMs=5000,
        verifiedMs=7200,
        engine=2,
        longest=1,
        file="PRIVATE",
        queued=100,
        secret="PRIVATE",
        retry=1,
    )
    for invalid in (
        dict(engine=4),
        dict(entryRole=3),
        dict(entryRole=True),
        dict(frameMs=-1),
        dict(syncMs=6001),
        dict(displayMs=6001),
        dict(retry=2),
        dict(verifiedMs="PRIVATE"),
        dict(outcome=3),
        dict(compileMs=1.5),
    ):
        assert c.post(path, json={**sample, **invalid}).status_code == 400
    for outcome, status in enumerate((200, 422, 408)):
        assert c.post(path, json=dict(sample, outcome=outcome)).status_code == 204
        row = list(ops.q.queue)[-1]
        assert row[2:4] == (entry_timing.EVENT, status)
        assert json.loads(row[-1]) == dict(
            entryRole=1, engine=2, retry=1, longest=3, admissionMs=3500, frameMs=5000, verifiedMs=7200
        )
    assert "longest" not in entry_timing.parse(dict(sample, durationMs=5999))[2]
    rendered = entry_timing.parse(dict(sample, admissionMs=15, frameMs=115, displayMs=5800))[2]
    assert entry_timing.STAGES[rendered["longest"] - 1] == "화면 표시"
    assert "PRIVATE" not in str(list(ops.q.queue))


def test_entry_failure_distinguishes_sdk_rejection_from_longest_phase():
    sample = dict(entryRole=1, durationMs=4500, frameMs=3600, bridgeMs=100,
                  outcome=1, failedStage=5, sdkError=2, message="PRIVATE")
    status, _, values = entry_timing.parse(sample)
    assert status == 422
    assert entry_timing.STAGES[values["longest"] - 1] == "편집기 준비"
    assert entry_timing.STAGES[values["failedStage"] - 1] == "편집기 연결"
    assert entry_timing.SDK_ERRORS[values["sdkError"]] == "SESSION_CLOSED"
    assert entry_timing.outcome_label(status, values) == "실패 · 편집기 연결 (SESSION_CLOSED)"
    assert entry_timing.outcome_label(status, {"longest": 3}) == "실패"
    assert "PRIVATE" not in str(values)
    assert values.keys() <= entry_timing.FIELDS
    for invalid in (
        dict(outcome=0), dict(failedStage=3), dict(failedStage=8), dict(failedStage=True),
        dict(sdkError=-1), dict(sdkError=len(entry_timing.SDK_ERRORS)),
        dict(sdkError=True), dict(sdkError="PRIVATE"),
    ):
        with pytest.raises(ValueError):
            entry_timing.parse({**sample, **invalid})


def test_guest_receipt_expiry_and_eviction(monkeypatch):
    now = 1
    monkeypatch.setattr(entry_timing.time, "monotonic", lambda: now)
    keys = entry_timing.GuestReports(2)
    first, second, third = (keys.issue(str(i)) for i in range(3))
    assert keys.take(first) is None
    assert keys.take(second) == "1"
    assert keys.take(second) is None
    now += 120
    assert keys.take(third) is None


def test_guest_timing_requires_actual_admission_and_can_only_be_reported_once(panel_host, browsers):
    a, guest = panel_host.a, browsers()
    ops = a.web.ops
    ops.enabled = True
    panel_host.link.entry_metrics = True
    shell = FRAME + "/ai/live/"
    assert b'name="onedit-entry-metrics" content="timing-v1"' in a.get(shell).content
    link = a.post(panel_host.doc + "/guest-link", json={}).json()
    code = dict(doc=link["doc"], token=link["token"])
    assert "entryPermit" not in guest.post("/work/guest", json=code).json()
    assert "entryPermit" not in guest.post("/work/guest", json=dict(code, name="")).json()
    res = guest.post("/work/guest", json=dict(code, name="VIRTUAL"))
    assert res.is_success
    grant = res.json()
    headers = {"X-Galpi-Entry": grant["entryPermit"]}
    item = dict(
        event="live.drop",
        durationMs=3000,
        outcome=0,
        trace="c" * 24,
        entryRole=1,
        engine=1,
        frameMs=2050,
        user="DO_NOT_RECORD",
    )
    url = "/work/ops/guest-entry"
    assert guest.get("/work/ops", headers=headers).status_code == 403
    assert guest.post("/work/ops/event", json=item, headers=headers).status_code == 403
    assert guest.post(url, json=item).status_code == 403
    assert guest.post(url, json=item, headers={"X-Galpi-Entry": grant["sessionProof"]}).status_code == 403
    assert guest.post(url, json=item, headers=headers).status_code == 204
    assert guest.post(url, json=item, headers=headers).status_code == 403
    rows = [r for r in ops.q.queue if r[2] == entry_timing.EVENT]
    assert len(rows) == 1 and rows[0][1] == res.headers["x-galpi-trace"]
    assert json.loads(rows[0][-1]) == dict(entryRole=3, retry=0, engine=1, frameMs=2050)
    for text in ["DO_NOT_RECORD", "VIRTUAL", grant["entryPermit"], grant["sessionProof"], code["token"]]:
        assert text not in str(list(ops.q.queue))
    ops.enabled = False
    assert b"onedit-entry-metrics" not in a.get(shell).content
    assert "entryPermit" not in guest.post("/work/guest", json=dict(code, name="Test")).json()


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL")
def test_entry_dashboard_separates_timeouts_from_successful_tail(browsers, monkeypatch):
    c = browsers()
    ops = c.web.ops
    ops.marker = {"schema": "galpi_" + uuid.uuid4().hex}
    ops.enabled = True
    register(c)
    monkeypatch.setenv("GALPI_OPS_ADMINS", c.headers["X-Galpi-Workspace"])
    for outcome, ms in [(0, 1000), (0, 6000), (2, 45000), (1, 1700)]:
        status, elapsed, data = entry_timing.parse(
            dict(entryRole=2, durationMs=ms, outcome=outcome, frameMs=ms, engine=2, verifiedMs=350)
        )
        ops.record(entry_timing.EVENT, ms=elapsed, status=status, data=data)
    with ops.connect() as pg:
        ops.flush(pg, list(ops.q.queue))
    summary = c.get("/work/ops/data").json()
    assert summary["entries"] == [[2, 2, 3500, 5750, 1, 1, 1]]
    assert len(summary["longEntries"]) == 3
    page = c.get("/work/ops?view=live").text
    assert "공동편집 입장" in page
    assert "편집기 준비" in page and "저장소 재사용" in page and "시간 초과" in page
