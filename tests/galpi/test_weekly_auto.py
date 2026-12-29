"""Scheduled personal plans retain consent for selected document families only."""

import asyncio
from datetime import datetime
import json
import os
from uuid import uuid4

import pytest

from galpi import collection_weekly, weekly_auto, weekly_plan
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import ROOT, browsers, manager, site
from tests.galpi.test_weekly_handoff import edit
from tests.galpi.test_weekly_organization import _tasks
from tests.galpi.test_weekly_plan import PATH, answer, command, day, hwpx, options, space

SCHEDULE = PATH + "/schedule"


@pytest.fixture
def at(day, monkeypatch):
    instant = datetime(2027, 1, 7, 6, 59, tzinfo=collection_weekly.KST)  # Thursday
    monkeypatch.setattr(weekly_auto, "now", lambda: instant)
    monkeypatch.setattr(collection_weekly, "today", lambda: instant.date())

    def advance(date=7, hour=7, minute=0):
        nonlocal instant
        instant = instant.replace(day=date, hour=hour, minute=minute)

    return advance


def _request(client, folder, *items, previous="", expected=""):
    data = command(client, folder, *items, previous=previous)
    data.pop("requestId")
    return dict(data, action="save", expected=expected, weekday=3, time="07:00", usePrevious=bool(previous))


def _post(client, data):
    result = client.post(SCHEDULE, json=data)
    assert result.is_success, result.text
    return result.json()


def _action(client, folder, action):
    current = options(client, folder)["schedule"]
    body = dict(action=action, workspace=folder, expected=current["version"])
    if action == "skip":
        body["expectedNext"] = current["next"]
    assert _post(client, body)["ok"]


def _tick(client, workers=1):
    async def run():
        await asyncio.gather(*(weekly_auto.tick(client.web.work) for _ in range(workers)))

    asyncio.run(run())


def _sent(model, index=0):
    return json.loads(model.inputs[index][0]["content"].split(weekly_plan.MARKER)[1])


def test_schedule_is_versioned_and_requires_current_personal_consent(manager, browsers, at):
    guest, second = browsers(), browsers()
    register(second, SECOND)
    folder = space(manager)
    own = hwpx(manager, folder, "일정.hwpx")
    foreign = hwpx(second, space(second))
    elsewhere = hwpx(manager, space(manager, "다른 부서"))
    request = _request(manager, folder, own)
    assert guest.post(SCHEDULE, json=request).status_code == 401
    assert not second.post(SCHEDULE, json=request).is_success
    for change in (dict(fullText=False), dict(model="other"), dict(version="stale"),
                   dict(sources=[own, foreign]), dict(sources=[elsewhere]), dict(time="24:03"), dict(weekday=7)):
        assert not manager.post(SCHEDULE, json=dict(request, **change)).is_success
    assert not _tasks(manager)["schedules"]
    saved = _post(manager, request)
    assert saved["workspace"] == folder and saved["version"] and saved["state"] == "waiting"
    assert saved["next"] == "2027-01-07"
    assert saved == options(manager, folder)["schedule"]
    assert _tasks(manager)["schedules"] == [saved] and not _tasks(second)["schedules"]
    remove = dict(action="remove", workspace=folder, expected=saved["version"])
    assert not second.post(SCHEDULE, json=remove).is_success
    assert not manager.post(SCHEDULE, json=request).is_success
    updated = _post(manager, dict(request, expected=saved["version"], time="08:30"))
    assert updated["version"] != saved["version"]
    assert manager.post(SCHEDULE, json=remove).status_code == 409
    at()
    _tick(manager)
    assert not manager.web.models.allowed["luna"].inputs


def test_only_selected_current_editions_once_across_workers_and_late_polls(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    revised, _ = edit(manager, dict(workspace=folder, source=note), "1월 14일 이관")
    hwpx(manager, folder, "별도 문서.hwpx", "1월 15일 비공개 회의")
    assert manager.put(LUNA + "/workspaces", json=dict(workspace=folder, title="새 이름")).is_success
    model = manager.web.models.allowed["luna"]
    model.replies = [answer("1월 14일 이관"), answer("1월 20일 설명회")]
    _tick(manager)
    assert not model.inputs
    at()
    _tick(manager, workers=2)
    at(hour=9)
    _tick(manager)
    assert len(model.inputs) == 1
    document, = _sent(model)["documents"].values()
    assert "1월 14일 이관" in document["6"] and not _sent(model)["previous"]
    plan, = options(manager, folder)["plans"]
    current, = _tasks(manager)["schedules"]
    assert current["title"] == "새 이름" and plan["automatic"]
    assert current["sources"] == [revised["source"]]
    assert current["state"] == "ready" and current["source"] == plan["source"]
    assert current["next"] == "2027-01-14" and plan["start"] == "2027-01-11"
    edit(manager, revised, "1월 20일 설명회")
    at(14, 10)
    _tick(manager)
    assert len(model.inputs) == 2
    assert not _sent(model, 1)["previous"] and len(_sent(model, 1)["documents"]) == 1
    plans = options(manager, folder)["plans"]
    assert len(plans) == 2
    _action(manager, folder, "remove")
    assert options(manager, folder)["plans"] == plans


def test_opted_in_previous_plan_rolls_forward_with_the_owners_edits(manager, at):
    folder = space(manager)
    previous = hwpx(manager, folder)
    note = hwpx(manager, folder, "회의.hwpx", "다음 회의 일정은 미정")
    _post(manager, _request(manager, folder, note, previous, previous=previous))
    model = manager.web.models.allowed["luna"]
    model.replies = [answer(), answer("1월 20일 재점검")]
    at()
    _tick(manager)
    first, = options(manager, folder)["plans"]
    edited, _ = edit(manager, first, "직접 검토한 1월 20일 재점검")
    assert _tasks(manager)["schedules"][0]["source"] == edited["source"]
    at(14)
    _tick(manager)
    assert len(model.inputs) == 2 and _sent(model)["previous"] == "D1"
    second = _sent(model, 1)
    assert second["previous"] == "D1" and second["start"] == "2027-01-18"
    assert len(second["documents"]) == 2
    assert "직접 검토한 1월 20일 재점검" in second["documents"]["D1"]["6"]
    assert "다음 회의 일정은 미정" in second["documents"]["D2"]["6"]


def test_registration_after_due_uses_the_selected_previous_at_the_first_actual_slot(manager, at):
    folder = space(manager)
    previous = hwpx(manager, folder, text="1월 20일 현장 점검")
    at(minute=1)
    saved = _post(manager, _request(manager, folder, previous, previous=previous))
    assert saved["next"] == "2027-01-14" and saved["previous"] == previous
    model = manager.web.models.allowed["luna"]
    model.replies = [answer("1월 20일 현장 점검")]
    _tick(manager)
    assert not model.inputs
    at(14)
    _tick(manager)
    assert len(model.inputs) == 1
    data = _sent(model)
    assert (data["today"], data["start"], data["end"]) == ("2027-01-14", "2027-01-18", "2027-01-24")
    assert data["previous"] == "D1" and "1월 20일 현장 점검" in data["documents"]["D1"]["6"]
    plan, = options(manager, folder)["plans"]
    assert plan["template"] and plan["start"] == data["start"]


def test_skip_during_generation_only_affects_the_next_slot(manager, at, monkeypatch):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    calls = []

    async def delayed(*args, **kwargs):
        current, = _tasks(manager)["schedules"]
        calls.append(current["state"])
        stale = dict(action="skip", workspace=folder, expected=current["version"], expectedNext="2027-01-07")
        assert manager.post(SCHEDULE, json=stale).status_code == 409
        _action(manager, folder, "skip")
        return answer()

    monkeypatch.setattr(weekly_plan.insight, "complete", delayed)
    at()
    _tick(manager)
    plan, = options(manager, folder)["plans"]
    current, = _tasks(manager)["schedules"]
    assert current["state"] == "ready" and current["source"] == plan["source"]
    assert current["next"] == "2027-01-21"
    at(14)
    _tick(manager)
    assert calls == ["running"] and _tasks(manager)["schedules"][0]["state"] == "skipped"


def test_retry_preserves_future_skip_and_allows_skipping_a_second_slot(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    model = manager.web.models.allowed["luna"]
    model.replies = [answer(refs=["D1:99"]), answer()]
    at()
    _tick(manager)
    assert _tasks(manager)["schedules"][0]["state"] == "failed"
    _action(manager, folder, "skip")
    assert _tasks(manager)["schedules"][0]["next"] == "2027-01-21"
    _action(manager, folder, "retry")
    _tick(manager)
    ready, = _tasks(manager)["schedules"]
    assert ready["state"] == "ready" and ready["next"] == "2027-01-21"
    _action(manager, folder, "skip")
    updated, = _tasks(manager)["schedules"]
    assert updated["source"] == ready["source"] and updated["next"] == "2027-01-28"
    for date in (14, 21):
        at(date)
        _tick(manager)
        assert _tasks(manager)["schedules"][0]["state"] == "skipped"
    assert len(model.inputs) == 2 and len(options(manager, folder)["plans"]) == 1


def test_manual_draft_preempts_scheduled_generation_and_remains_editable(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    model = manager.web.models.allowed["luna"]
    model.replies = [answer()]
    response = manager.post(PATH, json=command(manager, folder, note))
    assert response.is_success, response.text
    edited, raw = edit(manager, response.json(), "검토한 계획")
    at()
    _tick(manager)
    assert len(model.inputs) == 1
    result, = _tasks(manager)["schedules"]
    assert result["state"] == "existing" and result["source"] == edited["source"]
    assert len(options(manager, folder)["plans"]) == 1
    assert manager.get(LUNA + "/files/" + edited["source"] + "/download").content == raw


def test_pause_skip_and_remove_do_not_grant_an_extra_run(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    _action(manager, folder, "pause")
    paused, = _tasks(manager)["schedules"]
    assert paused["paused"]
    at()
    _tick(manager)
    at(14, 6)
    resume = _request(manager, folder, note, expected=paused["version"])
    assert not manager.post(SCHEDULE, json=dict(resume, fullText=False)).is_success
    assert not _post(manager, resume)["paused"]
    _action(manager, folder, "skip")
    skipped, = _tasks(manager)["schedules"]
    assert skipped["state"] == "skipped" and skipped["next"] == "2027-01-21"
    at(14)
    _tick(manager)
    _action(manager, folder, "remove")
    at(21)
    _tick(manager)
    assert not _tasks(manager)["schedules"] and not manager.web.models.allowed["luna"].inputs


def test_failed_draft_requires_retry_and_cannot_fall_back_to_older_permission(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "회의.hwpx")
    _post(manager, _request(manager, folder, note))
    latest, _ = edit(manager, dict(workspace=folder, source=note), "1월 14일 설명회")
    url = LUNA + "/files/" + latest["source"] + "/permission"
    assert manager.put(url, json=dict(enabled=False)).is_success
    at()
    _tick(manager)
    failed, = _tasks(manager)["schedules"]
    assert failed["state"] == "failed" and failed["message"]
    assert manager.put(url, json=dict(enabled=True)).is_success
    model = manager.web.models.allowed["luna"]
    model.replies = [answer("1월 14일 설명회")]
    _tick(manager)
    assert not model.inputs
    _action(manager, folder, "retry")
    _tick(manager)
    assert len(model.inputs) == 1 and "1월 14일 설명회" in _sent(model)["documents"]["D1"]["6"]
    assert _tasks(manager)["schedules"][0]["state"] == "ready"


@pytest.mark.parametrize("revoke", ["permission", "pause", "remove"])
def test_revocation_during_generation_discards_the_result(manager, at, monkeypatch, revoke):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    calls = []

    async def delayed(*args, **kwargs):
        calls.append(True)
        if revoke == "permission":
            assert manager.put(LUNA + "/files/" + note + "/permission", json=dict(enabled=False)).is_success
        else:
            _action(manager, folder, revoke)
        return answer()

    monkeypatch.setattr(weekly_plan.insight, "complete", delayed)
    at()
    _tick(manager)
    _tick(manager)
    assert calls == [True] and not options(manager, folder)["plans"]
    if revoke == "permission":
        assert _tasks(manager)["schedules"][0]["state"] == "failed"
    elif revoke == "pause":
        assert _tasks(manager)["schedules"][0]["paused"]
    else:
        assert not _tasks(manager)["schedules"]


def test_recreated_workspace_does_not_inherit_consent(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    archived = manager.post(LUNA + "/workspace-bin", json=dict(workspace=folder))
    assert archived.is_success, archived.text
    assert space(manager, folder) == folder
    hwpx(manager, folder, "일정.hwpx")
    at()
    _tick(manager)
    assert not _tasks(manager)["schedules"] and not manager.web.models.allowed["luna"].inputs


def test_suspended_account_cannot_send_selected_files(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    with manager.web.work.state.store.db() as db:
        db.execute("INSERT INTO settings(name,value) VALUES(?,'1')",
                   ("work.suspended." + manager.headers["X-Galpi-Workspace"],))
    at()
    _tick(manager)
    assert not manager.web.models.allowed["luna"].inputs


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_upgrade_preserves_plans_and_claims_and_cascades_only_run_cleanup():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    scripts = ROOT / "scripts"
    sql = (scripts / "galpi_weekly_auto_upgrade.sql").read_text()
    ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl in SCHEMA_FILE.read_text()
    namespace = "weekly_auto_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", namespace))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", namespace))
            db.execute("CREATE TABLE sources(id TEXT PRIMARY KEY)")
            db.execute((scripts / "galpi_weekly_plan_upgrade.sql").read_text())
            db.execute("INSERT INTO sources VALUES ('plan')")
            db.execute("""INSERT INTO weekly_plans(source,space,week,request,plan)
                          VALUES ('plan','work','2027-01-11','request','{}')""")
            db.execute(sql)
            db.execute("""INSERT INTO weekly_plan_schedules(manager,space,version,weekday,clock,next_due,config)
                          VALUES ('user','work','v1',3,'07:00','2027-01-14','{}')""")
            db.execute("""INSERT INTO weekly_plan_runs(manager,space,week,state,token,started,source)
                          VALUES ('user','work','2027-01-11','ready','token',1,'plan')""")
            db.execute(sql)
            assert db.execute("SELECT version FROM weekly_plan_schedules").fetchall() == [("v1",)]
            assert db.execute("SELECT token FROM weekly_plan_runs").fetchall() == [("token",)]
            db.execute("DELETE FROM weekly_plan_schedules")
            assert not db.execute("SELECT source FROM weekly_plan_runs").fetchall()
            assert db.execute("SELECT source FROM weekly_plans").fetchall() == [("plan",)]
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", namespace))


def test_late_first_run_from_private_plan_of_shared_folder(manager, browsers, at):
    from tests.galpi.test_sharing import invite
    from tests.galpi.test_teams import API

    viewer = browsers()
    register(viewer, SECOND)
    folder = space(manager)
    memo = hwpx(manager, folder, "회의.hwpx", "1월 13일 점검, 1월 27일 재점검")
    team = manager.post(API + "/bind", json={"workspace": folder}).json()["team"]
    invite(manager, viewer, API + "/" + team, "view")
    model = manager.web.models.allowed["luna"]
    model.replies = [answer(), answer("1월 27일 재점검", refs=["D2:6"])]
    response = manager.post(PATH, json=command(manager, folder, memo))
    assert response.is_success, response.text
    first = response.json()
    assert first["workspace"] == ""
    at(14, 8)
    selected = first["source"]
    _post(manager, _request(manager, folder, memo, selected, previous=selected))
    at(21)
    _tick(manager)
    assert len(model.inputs) == 2 and _sent(model, 1)["previous"] == "D1"
    latest, = _tasks(manager)["schedules"]
    assert latest["state"] == "ready" and latest["source"] != selected
    assert not _tasks(viewer)["schedules"]
    assert viewer.get(LUNA + "/files/" + latest["source"] + "/download").status_code == 404


def test_server_back_online_does_not_backfill_missed_weeks(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx", "1월 27일 합동 점검")
    _post(manager, _request(manager, folder, note))
    model = manager.web.models.allowed["luna"]
    model.replies = [answer("1월 27일 합동 점검")]
    at(21, 6)
    _tick(manager)
    assert not model.inputs
    assert _tasks(manager)["schedules"][0]["next"] == "2027-01-21"
    at(21, 12)
    _tick(manager)
    assert len(model.inputs) == 1 and _sent(model)["start"] == "2027-01-25"


def test_interrupted_claim_does_not_dispatch_twice_or_accept_a_late_save(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "일정.hwpx")
    _post(manager, _request(manager, folder, note))
    store = manager.web.work.state.store
    at()
    key, = weekly_auto._pending(store)
    interrupted = weekly_auto._claim(store, key)
    assert interrupted
    at(hour=8)
    _tick(manager)
    failed, = _tasks(manager)["schedules"]
    assert failed["state"] == "failed" and "중단" in failed["message"]
    model = manager.web.models.allowed["luna"]
    assert not model.inputs
    _action(manager, folder, "retry")
    model.replies = [answer()]
    _tick(manager)
    assert len(model.inputs) == 1 and _tasks(manager)["schedules"][0]["state"] == "ready"
    with store.db() as db, pytest.raises(weekly_plan.HTTPException) as stale:
        interrupted.verify(db)
    assert stale.value.status_code == 409
