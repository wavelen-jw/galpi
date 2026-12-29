"""Private weekly plans, from explicit owner-only inputs to a new personal edition."""

from datetime import date
import json
import os
from urllib.parse import quote
from uuid import uuid4

import pytest

from galpi import collection_weekly, weekly_plan as plans
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import ROOT, manager, browsers, site
from tests.galpi.test_collection_review import form
from tests.galpi.test_sharing import upload
from tests.galpi.test_teams import API

PATH = API + "/weekly/plan"


@pytest.fixture
def day(monkeypatch):
    monkeypatch.setattr(collection_weekly, "today", lambda: date(2027, 1, 7))
    monkeypatch.setattr(plans.writer, "render", lambda _, base, title, dates, tasks:
                        (form(tasks[0]["title"], title=title), bool(base)))


def space(client, title="기획"):
    return client.post(LUNA + "/workspaces", json=dict(title=title)).json()["name"]


def hwpx(client, folder, name="주간업무계획.hwpx", text="1월 13일 점검"):
    raw = form(text, label="계속 업무", title="주간업무계획")
    r = client.post(LUNA + "/files", headers={"x-filename": quote(name)}, params={"workspace": folder}, content=raw)
    assert r.is_success, r.text
    return r.json()["id"]


def options(client, folder):
    result = client.get(PATH)
    assert result.is_success, result.text
    return next(s for s in result.json()["spaces"] if s["id"] == folder)


def command(client, folder, *sources, previous=""):
    group = options(client, folder)
    return dict(workspace=folder, version=group["version"], requestId=uuid4().hex,
                sources=list(sources), previous=previous, model=client.get(PATH).json()["model"], fullText=True)


def answer(text="1월 13일 점검", refs=("D1:6",)):
    return json.dumps(dict(tasks=[dict(title="시설 점검", details=[text], refs=list(refs))], questions=[]))


def test_no_request_without_consent_or_for_a_different_account_workspace_or_revision(manager, day, browsers):
    client, other = manager, browsers()
    register(other, SECOND)
    folder = space(client)
    file = hwpx(client, folder)
    decoy = hwpx(client, space(client, "다른 업무"))
    cross = hwpx(other, space(other))
    edit = command(client, folder, file, previous=file)
    assert options(client, folder)["previous"] == file
    assert client.post(PATH, json=dict(edit, fullText=False)).status_code == 403
    assert client.post(PATH, json=dict(edit, model="different")).status_code == 503
    for bad in (decoy, cross):
        assert client.post(PATH, json=dict(edit, sources=[file, bad])).status_code == 403
    assert other.post(PATH, json=edit).status_code == 409
    newer = hwpx(client, folder, text="1월 14일 행사")
    assert client.post(PATH, json=edit).status_code == 409
    assert client.put(LUNA + "/files/" + newer + "/permission", json=dict(enabled=False)).is_success
    only, = options(client, folder)["files"]
    assert only["id"] == newer and not only["allowed"]
    assert client.post(PATH, json=command(client, folder, file)).status_code == 403
    assert not client.web.models.allowed["luna"].inputs


def test_immutable_inputs_retry_and_next_week(manager, day, monkeypatch):
    folder = space(manager)
    previous = hwpx(manager, folder)
    older = hwpx(manager, folder, "이전 주간보고.hwpx", "기한 지난 행사")
    note = upload(manager, "minutes.txt", "1월 14일 설명회 개최\nperson@example.org", folder)
    model = manager.web.models.allowed["luna"]
    model.replies = [answer("1월 13일 점검 및 1월 14일 설명회", ("D1:6", "D2:1")), answer()]
    create = command(manager, folder, note, previous, previous=previous)
    response = manager.post(PATH, json=create)
    assert response.is_success, response.text
    first = response.json()
    assert first["workspace"] == folder and first["template"]
    assert (first["start"], first["end"]) == ("2027-01-11", "2027-01-17")
    assert first["source"] not in (previous, note, older)
    assert first["tasks"][0]["evidence"][0]["location"] == "표 1 행 2 열 2"
    assert manager.post(PATH, json=create).json() == first
    assert len(model.inputs) == 1
    sent = model.inputs[0][0]["content"].split(plans.MARKER)[1]
    assert "기한 지난 행사" not in sent and "person@example" not in sent
    assert "1월 13일 점검" in sent and "1월 14일 설명회" in sent
    again = manager.post(PATH, json=command(manager, folder, previous, previous=previous))
    assert again.is_success, again.text
    second = again.json()
    assert second["name"] != first["name"] and second["source"] != first["source"]
    assert all(f["id"] not in (first["source"], second["source"]) for f in options(manager, folder)["files"])
    assert manager.put(LUNA + "/files/" + note + "/permission", json=dict(enabled=False)).is_success
    record = next(p for p in options(manager, folder)["plans"] if p["source"] == first["source"])
    assert [e["source"] for e in record["tasks"][0]["evidence"]] == [previous]
    monkeypatch.setattr(collection_weekly, "today", lambda: date(2027, 1, 14))
    assert options(manager, folder)["previous"] == second["source"]
    assert len(model.inputs) == 2


def test_shared_input_never_publishes_a_plan_to_a_team(manager, day, browsers):
    from tests.galpi.test_sharing import invite
    viewer = browsers()
    register(viewer, SECOND)
    folder = space(manager)
    item = upload(manager, "minutes.txt", "1월 13일 점검", folder)
    team = manager.post(API + "/bind", json={"workspace": folder}).json()["team"]
    invite(manager, viewer, API + "/" + team, "view")
    manager.web.models.allowed["luna"].replies = [answer(refs=["D1:1"])]
    r = manager.post(PATH, json=command(manager, folder, item))
    assert r.is_success, r.text
    assert not r.json()["workspace"]
    assert options(manager, folder)["plans"][0]["source"] == r.json()["source"]
    child, = [t for t in viewer.get(API).json() if t["parent"] == team]
    assert [d["head"] for d in viewer.get(API + "/" + child["id"]).json()["docs"]] == [item]
    assert viewer.get(LUNA + "/files/" + r.json()["source"] + "/download").status_code == 404
    assert viewer.get(PATH).json()["spaces"] == []


def test_failed_generation_or_stale_selection_cannot_publish(manager, day, monkeypatch):
    folder = space(manager)
    base = hwpx(manager, folder)
    edit = command(manager, folder, base, previous=base)
    model = manager.web.models.allowed["luna"]
    model.replies = [answer("1월 13일 99곳 점검"), answer(refs=["D1:99"]), answer("1월 6일 행사"),
                     json.dumps(dict(tasks=[], questions=[]))]
    for problem in ("evidence", "evidence", "evidence", "empty"):
        response = manager.post(PATH, json=edit)
        assert response.status_code == 422 and response.json()["detail"] == "weekly_plan_" + problem
    assert not options(manager, folder)["plans"]

    async def delayed(*args):
        assert manager.put(LUNA + "/files/" + base + "/permission", json=dict(enabled=False)).is_success
        return answer()

    monkeypatch.setattr(plans.insight, "complete", delayed)
    assert manager.post(PATH, json=edit).status_code == 409
    assert not options(manager, folder)["plans"]


def test_cross_year_monday_through_sunday(monkeypatch):
    monkeypatch.setattr(collection_weekly, "today", lambda: date(2026, 12, 27))
    assert plans.period() == dict(today="2026-12-27", start="2026-12-28", end="2027-01-03")


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_plan_migration_usable_twice_and_cleanup_on_deletion():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    sql = (ROOT / "scripts/galpi_weekly_plan_upgrade.sql").read_text()
    ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl in SCHEMA_FILE.read_text()
    namespace = "plan_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", namespace))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", namespace))
            db.execute("CREATE TABLE sources(id TEXT PRIMARY KEY)")
            db.execute((ROOT / "scripts/galpi_weekly_compare_upgrade.sql").read_text())
            db.execute("INSERT INTO weekly_comparisons(job,baseline) VALUES('job','signed')")
            db.execute(sql)
            db.execute("""BEGIN;
                       INSERT INTO weekly_plans(source,space,week,request,plan) VALUES ('id','w','2027-01-11','key','{}');
                       INSERT INTO sources VALUES ('id'); COMMIT;""")
            db.execute(sql)
            assert db.execute("SELECT source FROM weekly_plans").fetchall() == [("id",)]
            db.execute("DELETE FROM sources")
            assert not db.execute("SELECT source FROM weekly_plans").fetchall()
            assert db.execute("SELECT baseline FROM weekly_comparisons").fetchall() == [("signed",)]
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", namespace))



def test_target_week_and_source_date_checked_separately():
    data = {"start": "2027-01-11"}
    sources = {"D1": dict(source="f", name="업무.hwpx", lines=[
        "시설 15곳은 2027. 1. 13.(수) 점검", "지난 1월 8일 준비 완료", "점검일 미정"
    ], locations=[])}
    submitted = plans.parse(answer("1월 13일 점검", ["D1:1"]), sources, data)
    assert submitted["tasks"][0]["details"] == ["1월 13일 점검"]
    for text in ("1월 15일 점검", "1월 8일 준비", "점검(1.8.)", "2026년 1월 13일 점검"):
        with pytest.raises(ValueError):
            plans.parse(answer(text, ["D1:1", "D1:2"]), sources, data)


def test_oversize_does_not_truncate_or_call_and_provider_change_excludes_private_inputs(manager, day, monkeypatch):
    folder = space(manager)
    file = hwpx(manager, folder)
    material = command(manager, folder, file, previous=file)
    monkeypatch.setattr(plans.reading, "room", lambda *args: -1)
    response = manager.post(PATH, json=material)
    assert response.status_code == 422 and response.json()["detail"] == "weekly_plan_size"
    with manager.web.db() as db:
        db.execute("INSERT INTO galpi_originals VALUES(?,?,?)",
                   (file, "@account-" + manager.headers["X-Galpi-Workspace"], "solar"))
    assert not options(manager, folder)["files"][0]["allowed"]
    assert manager.post(PATH, json=material).status_code == 409
    assert not manager.web.models.allowed["luna"].inputs
