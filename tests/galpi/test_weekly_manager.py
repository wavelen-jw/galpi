"""Opt-in manager schedules over real weekly rounds and synthetic receipts."""

import asyncio
from datetime import datetime
import os
from uuid import uuid4

import pytest

from galpi import collection_weekly as weekly, weekly_auto, weekly_manager
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_collection import ROOT, browsers, manager, site
from tests.galpi.test_collection_weekly import clock, change, current
from tests.galpi.test_weekly_comparison import create, document, submit, week
from tests.galpi.test_weekly_department import PATH, detail, draft, model, reply, view, write
from tests.galpi.test_weekly_organization import _tasks
from tests.galpi.test_weekly_plan_hwpx import bridge
from tests.galpi.test_weekly_revision import BEFORE, OTHER, correction, record, post, SAVE

AUTO = PATH + "/automation"


@pytest.fixture
def at(clock, monkeypatch):
    def move(hour=11, minute=0, day=11):
        instant = datetime(2027, 3, day, hour, minute, tzinfo=weekly.KST)
        monkeypatch.setattr(weekly_auto, "now", lambda: instant)
        clock(instant.date().isoformat())
    move(10, 59)
    return move


def schedule(manager, board, level="department", **changes):
    job = board["id"]
    page = view(manager, job=job, level=level)
    body = dict(job=job, level=level, version=page["version"], action="save", expected=page["automation"]["expected"],
                fullText=True, model=page["model"], weekday=3, time="11:00", early=True, updates=True)
    return dict(body, **changes)


def tick(manager, workers=1):
    async def run():
        await asyncio.gather(*(weekly_manager.tick(manager.web.work) for _ in range(workers)))
    asyncio.run(run())


def status(manager):
    item, = _tasks(manager)["managed"]
    return item["automation"]


def test_consent_ownership_pause_and_existing_draft(manager, model, at, browsers):
    board = create(manager, names=("총괄",))
    job = board["id"]
    record(manager, board, 1, BEFORE)
    body = schedule(manager, board)
    stranger = browsers()
    register(stranger, SECOND)
    assert stranger.post(AUTO, json=body).status_code == 404
    for update, code in [({"fullText": False}, 403), ({"model": "other"}, 503), ({"version": ""}, 409)]:
        assert manager.post(AUTO, json=dict(body, **update)).status_code == code
    post(manager, AUTO, body)
    assert manager.post(AUTO, json=body).status_code == 409
    assert change(manager, current(manager), "pause").is_success
    at()
    tick(manager)
    assert status(manager)["state"] == "paused" and not model.inputs
    assert change(manager, current(manager), "resume").is_success
    model.replies = [reply(detail(BEFORE, "D1:8"))]
    manual = write(manager, draft(view(manager, job=job), job=job))
    tick(manager)
    assert len(model.inputs) == 1 and status(manager)["source"] == manual["source"]
    post(manager, AUTO, dict(job=job, level="department", action="remove", expected=status(manager)["expected"]))
    assert not view(manager, job=job)["automation"]["enabled"]
    assert view(manager, job=job)["plans"][0]["source"] == manual["source"]


def test_partial_deadline_wait_and_failed_retry(manager, model, at):
    board = create(manager)
    post(manager, AUTO, schedule(manager, board))
    tick(manager)
    assert status(manager)["state"] == "waiting"
    record(manager, board, 1, BEFORE)
    tick(manager)
    assert not model.inputs
    at()
    model.replies = ["invalid"]
    tick(manager, 2)
    assert status(manager)["state"] == "failed" and len(model.inputs) == 1
    tick(manager)
    assert len(model.inputs) == 1
    model.replies = [reply(detail(BEFORE, "D1:8"))]
    post(manager, AUTO, dict(job=board["id"], level="department", expected=status(manager)["expected"], action="retry"))
    tick(manager, 2)
    tick(manager)
    assert status(manager)["state"] == "ready" and len(model.inputs) == 2
    assert view(manager, job=board["id"])["plans"][0]["automatic"]
    record(manager, board, 2, "")
    tick(manager)
    assert len(model.inputs) == 2


def test_all_early_burst_and_no_unapproved_replacement(manager, model, at):
    board = create(manager, names=("기획",))
    post(manager, AUTO, schedule(manager, board, updates=False))
    record(manager, board, 1, BEFORE)
    tick(manager)
    assert not model.inputs and status(manager)["state"] == "pending"
    record(manager, board, 2, OTHER)
    tick(manager)
    assert not model.inputs
    model.replies = [reply(detail(OTHER, "D1:8"))]
    tick(manager, 2)
    original = status(manager)["source"]
    assert original and len(model.inputs) == 1
    record(manager, board, 3, BEFORE.replace("40명", "82명"))
    tick(manager, 2)
    assert status(manager)["state"] == "changed" and status(manager)["source"] == original
    assert len(model.inputs) == 1


def test_unclear_and_authorization_do_not_create_files(manager, model, at):
    board = create(manager)
    record(manager, board, 1, BEFORE)
    post(manager, AUTO, schedule(manager, board))
    model.replies = ['{"tasks":[],"questions":[{"text":"점검 인원 확인","refs":["D1:8"]}]}']
    at()
    tick(manager, 2)
    assert status(manager)["questions"][0]["text"] == "점검 인원 확인"
    assert not view(manager, job=board["id"])["plans"]
    with manager.web.work.state.store.db() as db:
        db.execute("UPDATE hwpx_targets SET name='타 부서' WHERE collection=?", (board["id"],))
    assert status(manager)["state"] == "blocked" and not status(manager)["questions"]
    tick(manager)
    assert len(model.inputs) == 1


def test_reused_receipt_and_delayed_correction(manager, at, bridge, monkeypatch):
    monkeypatch.setattr(manager.web.work.state, "onedit", bridge, raising=False)
    model = manager.web.models.allowed["luna"]
    board = create(manager, names=("민원과",))
    job = board["id"]
    record(manager, board, 1, BEFORE)
    post(manager, AUTO, schedule(manager, board))
    model.replies = [reply(detail(BEFORE, "D1:8"))]
    at()
    tick(manager)
    original = status(manager)["source"]
    record(manager, board, 2, BEFORE.replace("40명", "50명"))
    tick(manager)
    record(manager, board, 3, BEFORE.replace("40명", "55명"))
    tick(manager)
    assert len(model.inputs) == 1
    model.replies = [correction()]
    tick(manager, 2)
    assert status(manager)["state"] == "proposal"
    page = view(manager, job=job)
    snap, = page["plans"]
    assert snap["source"] == original
    prepared = snap["revision"]["prepared"]
    tick(manager)
    post(manager, SAVE, dict(job=job, level="department", version=page["version"], model=page["model"],
                             base=original, fullText=True, requestId=prepared["requestId"], key=prepared["key"],
                             accept=[c["id"] for c in prepared["changes"]]))
    tick(manager)
    assert status(manager)["state"] == "ready" and status(manager)["source"] != original
    assert len(model.inputs) == 2


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_upgrade_preserves_preexisting_weekly_documents():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    scripts = ROOT / "scripts"
    sql = (scripts / "galpi_weekly_manager_upgrade.sql").read_text()
    assert sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0] in SCHEMA_FILE.read_text()
    namespace = "weekly_manager_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", namespace))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", namespace))
            db.execute("CREATE TABLE sources(id TEXT PRIMARY KEY)")
            db.execute((scripts / "galpi_weekly_department_upgrade.sql").read_text())
            db.execute("INSERT INTO sources VALUES ('stored')")
            db.execute("""INSERT INTO weekly_department_plans(source,job,space,week,request,plan)
                          VALUES ('stored','job','','2027-01-11','request','{}')""")
            db.execute(sql)
            db.execute("""INSERT INTO weekly_manager_schedules(series,manager,level,version,config)
                          VALUES ('series','manager','bureau','v1','{}')""")
            db.execute(sql)
            assert db.execute("SELECT version FROM weekly_manager_schedules").fetchall() == [("v1",)]
            db.execute("DELETE FROM weekly_manager_schedules")
            assert db.execute("SELECT source FROM weekly_department_plans").fetchall() == [("stored",)]
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", namespace))


@pytest.mark.parametrize("interrupt", ["pause", "remove", "new"])
def test_change_during_initial_call_cannot_publish_stale_plan(manager, model, at, monkeypatch, interrupt):
    board = create(manager)
    record(manager, board, 1, BEFORE)
    post(manager, AUTO, schedule(manager, board))
    at()
    seen = []

    async def delayed(*args, **kwargs):
        seen.append(True)
        if len(seen) == 1:
            if interrupt == "pause":
                assert change(manager, current(manager), "pause").is_success
            elif interrupt == "remove":
                post(manager, AUTO, dict(action="remove", expected=status(manager)["expected"],
                                         job=board["id"], level="department"))
            else:
                submit(manager, board, document(project="교육", plan=OTHER), index=1)
            return reply(detail(BEFORE, "D1:8"))
        return reply(detail(BEFORE, "D1:8"), detail(OTHER, "D2:8"))

    monkeypatch.setattr(weekly_manager.department.insight, "complete", delayed)
    tick(manager)
    assert not view(manager, job=board["id"])["plans"]
    tick(manager)
    plans = view(manager, job=board["id"])["plans"]
    if interrupt == "new":
        assert len(seen) == 2 and len(plans) == 1 and len(plans[0]["names"]) == 2
    else:
        assert len(seen) == 1 and not plans


def test_stalled_dispatch_needs_explicit_retry_and_job_does_not_leak_to_next_week(manager, model, at, clock):
    board = create(manager)
    post(manager, AUTO, schedule(manager, board))
    record(manager, board, 1, BEFORE)
    at()
    store = manager.web.work.state.store
    user = manager.headers["X-Galpi-Workspace"]
    assert weekly_manager._claim(store, user, board["id"])
    assert status(manager)["state"] == "writing"
    at(11, 11)
    tick(manager, 2)
    assert status(manager)["state"] == "failed" and not model.inputs
    at(day=15)
    following = week(manager, clock)
    assert following["id"] != board["id"] and status(manager)["state"] == "waiting"
    tick(manager)
    assert not model.inputs
    assert not view(manager, job=following["id"])["plans"]
    assert not view(manager, job=board["id"])["plans"]
