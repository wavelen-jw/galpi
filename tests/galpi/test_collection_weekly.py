"""Synthetic weekly runs, backed by the ordinary collection and submission stores."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
import json
import os
from uuid import uuid4

import pytest

from galpi import collection, collection_receipts as receipts, collection_weekly as weekly, guest_edit
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_collection import JOBS, ROOT, browsers, manager, site
from tests.galpi.test_collection_review import form

BASE = JOBS.removesuffix("/collections") + "/weekly"
CONTACTS = {"정보통신과": ["it@example.org"], "민원서비스과": ["service@example.org"]}
TEMPLATE = form()


@pytest.fixture
def clock(manager, monkeypatch):
    # Both the calendar worker and the existing deadline check use this date.
    def move(day):
        current = date.fromisoformat(day)
        monkeypatch.setattr(weekly, "today", lambda: current)
        monkeypatch.setattr(collection, "today", lambda: current)

    move("2027-03-08")
    return move


def create(manager, *, deadline="2027-03-11", time="16:00"):
    fields = dict(requestId="weekly", title="주간업무보고", deadline=deadline,
                  names=json.dumps(list(CONTACTS)), contacts=json.dumps(CONTACTS))
    if time is not None:
        fields["weekly"] = json.dumps(dict(time=time))
    return manager.post(JOBS, data=fields, files={"file": ("주간.hwpx", TEMPLATE)})


def current(manager):
    value = manager.get(BASE).json()
    assert value["today"] == weekly.today().isoformat()
    series, = value["series"]
    return series


def change(manager, series, action, **kwargs):
    return manager.post(BASE + "/" + series["id"], json=dict(
        action=action, version=series["version"], **kwargs))


def rounds(manager):
    return {r["week"]: r for r in current(manager)["rounds"]}


def test_three_weeks_no_duplicate_work_and_submission_isolation(manager, clock, browsers):
    board = create(manager).json()
    assert create(manager).json()["id"] == board["id"]
    series = current(manager)
    assert board["weekly"]["series"] == series["id"]
    assert board["weekly"]["week"] == "2027-03-08"
    assert (series["next"], series["deadline"], series["time"]) == ("2027-03-15", "2027-03-18", "16:00")

    # Deposit a synthetic first-week reply, without ever accessing a mail service.
    store = manager.web.work.state.store
    user = manager.headers["X-Galpi-Workspace"]
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        receipts.connect(db, board["id"], dict(title=board["title"], addresses={"it@example.org": "정보통신과"}))
    message = dict(sender="it@example.org", stamp=1000, target=board["targets"][0]["id"],
                   subject=board["title"], threaded=True, reason="", correction=False)
    reply = form("교육 20명")
    receipts.receive(store, user, board["id"], message, "실적.hwpx", reply, "reply-1")
    first = JOBS + "/" + board["id"]
    original = manager.get(first).json()["targets"][0]["history"][0]["source"]

    assert change(manager, series, "once", deadline="2027-03-17", time="14:30").is_success
    assert change(manager, series, "skip").status_code == 409
    for monday in ("2027-03-15", "2027-03-22"):
        clock(monday)
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(weekly.tick, [store, store]))
        weekly.tick(store)

    weeks = rounds(manager)
    assert set(weeks) == {"2027-03-08", "2027-03-15", "2027-03-22"}
    assert len(manager.get(JOBS).json()) == 3
    boards = [manager.get(JOBS + "/" + weeks[day]["job"]).json() for day in sorted(weeks)]
    assert [(b["deadline"], b["weekly"]["time"]) for b in boards] == [
        ("2027-03-11", "16:00"), ("2027-03-17", "14:30"), ("2027-03-25", "16:00")]
    targets = [t for b in boards for t in b["targets"]]
    for field in ("id", "team", "doc", "token", "draft"):
        assert all(t[field] for t in targets)
        assert len({t[field] for t in targets}) == 6
    assert boards[0]["applied"] == 1
    download = "/files/" + original + "/download"
    assert manager.get(first + download).content == reply
    guest = browsers()
    for b in boards[1:]:
        assert b["applied"] == 0 and not b["mail"] and not b["sent"]
        path = JOBS + "/" + b["id"]
        assert manager.get(path + download).status_code == 404
        assert manager.get(path + "/roster").json()["contacts"] == CONTACTS
        assert [t["name"] for t in b["targets"]] == list(CONTACTS)
        for target in b["targets"]:
            assert target["status"] == "waiting" and target["history"] == []
            assert manager.get(path + "/files/" + target["draft"] + "/download").content == TEMPLATE
        mismatch = dict(doc=b["targets"][0]["doc"], token=board["targets"][0]["token"])
        assert guest.post("/work/guest", json=mismatch).status_code == 410
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM collection_dispatch").fetchone()
        assert not db.execute("SELECT 1 FROM collection_closures").fetchone()


def test_attach_existing_job_scope_skip_pause_and_resume(manager, clock, browsers):
    other, guest = browsers(), browsers()
    register(other, SECOND)
    board = create(manager, time=None).json()
    assert manager.get(BASE).json()["series"] == []
    data = dict(job=board["id"], time="16:00")
    assert guest.get(BASE).status_code == 401
    assert other.post(BASE, json=data).status_code == 404
    assert manager.post(BASE, json=data).is_success
    assert manager.post(BASE, json=data).status_code == 409
    assert manager.get(JOBS + "/" + board["id"]).json()["targets"] == board["targets"]
    series = current(manager)
    assert other.get(BASE).json()["series"] == []
    assert change(other, series, "pause").status_code == 404
    assert change(manager, series, "skip").is_success
    assert current(manager)["next"] == "2027-03-22"
    clock("2027-03-15")
    store = manager.web.work.state.store
    weekly.tick(store)
    assert rounds(manager)["2027-03-15"]["state"] == "skipped"
    assert change(manager, current(manager), "pause").is_success
    assert current(manager)["paused"]
    clock("2027-03-22")
    weekly.tick(store)
    assert len(manager.get(JOBS).json()) == 1
    assert change(manager, current(manager), "resume").is_success
    assert not current(manager)["paused"] and current(manager)["next"] == "2027-03-29"
    clock("2027-03-29")
    weekly.tick(store)
    assert len(manager.get(JOBS).json()) == 2
    assert rounds(manager)["2027-03-29"]["job"] != board["id"]


def test_closed_cannot_be_attached_from_an_outdated_tab(manager, clock):
    job = create(manager, time=None).json()["id"]
    with manager.web.work.state.store.db() as db:
        db.execute("INSERT INTO collection_closures(job,closed,receipt) VALUES(?,1,?)",
                   (job, json.dumps({"id": "sealed"})))
    assert manager.post(BASE, json=dict(job=job, time="15:10")).status_code == 423
    assert not manager.get(BASE).json()["series"]


def test_holiday_exception_and_permanent_schedule(manager, clock):
    # A one-time adjustment for Buddha's Birthday must not move later deadlines.
    clock("2027-05-03")
    assert create(manager, deadline="2027-05-06").is_success
    assert current(manager)["deadline"] == "2027-05-13"
    assert change(manager, current(manager), "once", deadline="2027-05-12", time="13:30").is_success
    store = manager.web.work.state.store
    clock("2027-05-10")
    weekly.tick(store)
    assert rounds(manager)["2027-05-10"]["deadline"] == "2027-05-12"
    assert current(manager)["deadline"] == "2027-05-20"
    assert change(manager, current(manager), "schedule", deadline="2027-05-21", time="12:00").is_success
    clock("2027-05-17")
    weekly.tick(store)
    assert rounds(manager)["2027-05-17"]["deadline"] == "2027-05-21"
    assert current(manager)["deadline"] == "2027-05-28"


def test_new_base_applies_to_future_weeks_and_suspension_blocks_sharing(manager, clock):
    original = create(manager).json()
    new_template = form("다른 회의 자료")
    fields = dict(requestId="other", title="다음 회의", deadline="2027-03-12",
                  names=json.dumps(["기획과"]), contacts=json.dumps({"기획과": ["plan@example.org"]}))
    base = manager.post(JOBS, data=fields, files={"file": ("새 서식.hwpx", new_template)}).json()
    assert change(manager, current(manager), "schedule", deadline="2027-03-19",
                  time="10:00", base=base["id"]).is_success
    store = manager.web.work.state.store
    suspended = "work.suspended." + manager.headers["X-Galpi-Workspace"]
    with store.db() as db:
        db.execute("INSERT INTO settings(name,value) VALUES(?,'1')", (suspended,))
    clock("2027-03-15")
    weekly.tick(store)
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM hwpx_collections").fetchone()[0] == 2
        db.execute("DELETE FROM settings WHERE name=?", (suspended,))
    weekly.tick(store)
    path = JOBS + "/" + rounds(manager)["2027-03-15"]["job"]
    target, = manager.get(path).json()["targets"]
    assert target["name"] == "기획과"
    assert manager.get(path + "/roster").json()["contacts"] == {"기획과": ["plan@example.org"]}
    assert manager.get(path + "/files/" + target["draft"] + "/download").content == new_template
    assert manager.get(JOBS + "/" + original["id"]).json()["targets"] == original["targets"]


def test_late_restart_and_retry_one_missing_link(manager, clock, monkeypatch):
    assert create(manager, time="25:77").status_code == 422
    assert not manager.get(JOBS).json()
    assert create(manager).is_success
    store = manager.web.work.state.store
    clock("2027-03-19")  # The previous day's deadline already passed.
    weekly.tick(store)
    assert rounds(manager)["2027-03-15"]["state"] == "missed"
    assert len(manager.get(JOBS).json()) == 1

    clock("2027-03-23")  # Mid-week restart, still in time for this week's deadline.
    issue = guest_edit.issue
    issued = []

    def fail_second(*args, **kwargs):
        issued.append(True)
        if len(issued) >= 2:
            raise OSError("link temporarily unavailable")
        return issue(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(guest_edit, "issue", fail_second)
        weekly.tick(store)
    path = JOBS + "/" + rounds(manager)["2027-03-22"]["job"]
    good, missing = manager.get(path).json()["targets"]
    assert good["token"] and missing["token"] is None
    assert not rounds(manager)["2027-03-22"]["ready"]
    weekly.tick(store)
    assert rounds(manager)["2027-03-22"]["ready"]
    old, fixed = manager.get(path).json()["targets"]
    assert old == good and fixed["id"] == missing["id"] and fixed["token"]
    assert len(manager.get(JOBS).json()) == 2


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_weekly_upgrade_can_repeat():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    sql = (ROOT / "scripts/galpi_collection_weekly_upgrade.sql").read_text()
    ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl.replace("IF NOT EXISTS ", "") in SCHEMA_FILE.read_text().replace("IF NOT EXISTS ", "")
    ns = "weekly_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", ns))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", ns))
            db.execute((ROOT / "scripts/galpi_collections_upgrade.sql").read_text())
            db.execute("""INSERT INTO hwpx_collections(id,manager,title,deadline,template,request_id,fingerprint)
                       VALUES ('old', 'owner', '기존 업무', '2027-03-11', 'doc', 'request', 'key')""")
            db.execute(sql)
            db.execute(sql)
            assert db.execute("SELECT title FROM hwpx_collections").fetchone() == ("기존 업무",)
            for table in ("weekly_series", "weekly_rounds"):
                assert db.execute(statement("SELECT count(*) FROM {}", table)).fetchone()[0] == 0
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", ns))
