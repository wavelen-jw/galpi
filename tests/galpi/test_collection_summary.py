"""Manager-only list status, counts and current-report identity."""

import json

import pytest

from tests.galpi.test_accounts import SECOND, register
from tests.galpi.test_collection import JOBS, browsers, manager, site, start
from tests.galpi.test_collection_report import job
from tests.galpi.test_collection_review import form, project


def test_manager_list_combines_unapplied_and_pending_review_once(manager, browsers, project, job):
    path, key, _, deliver = project
    _, _, refresh = job
    other = browsers()
    register(other, SECOND)
    assert browsers().get(JOBS).status_code == 401
    assert other.get(JOBS).json() == []
    targets = manager.get(path).json()["targets"]

    def summary(applied, attention, state, count):
        assert manager.get(JOBS).json() == [
            dict(id=key, title="교육 조사", deadline="2027-01-01", total=2, applied=applied,
                 attention=attention, reportStatus=state, reportCount=count)
        ]

    summary(0, 2, "waiting", 0)
    deliver(form(), 1)
    summary(0, 2, "waiting", 0)
    deliver(form("교육 20명"), 2)
    summary(1, 1, "pending", 0)
    refresh()
    summary(1, 1, "ready", 1)
    deliver(form("교육 30명"), 3, agency=targets[1]["id"])
    summary(2, 0, "pending", 1)
    refresh()
    summary(2, 0, "ready", 2)
    deliver(form(" ", optional="잘못된 정정"), 4)
    summary(2, 1, "ready", 2)
    deliver(form("교육 25명"), 5)
    summary(2, 0, "pending", 2)
    refresh()
    summary(2, 0, "ready", 2)
    assert other.get(JOBS).json() == []
    another = start(manager).json()
    assert [j["id"] for j in manager.get(JOBS).json()] == [another["id"], key]


def test_review_and_retry_status_in_list(manager, project, job, monkeypatch):
    from galpi import collection_report

    _, _, _, deliver = project
    _, change, refresh = job

    def status():
        return manager.get(JOBS).json()[0]["reportStatus"]

    deliver(form("교육 20명"), 1)
    refresh()
    assert change("save", edits={"metrics": "교육 20명"}).is_success
    assert status() == "pending"
    refresh()
    deliver(form("교육 25명"), 2)
    with monkeypatch.context() as patch:
        patch.setattr(collection_report, "render", lambda *_: dict(error="overflow"))
        assert refresh()["status"] == status() == "failed"
    assert change("retry").is_success
    assert status() == "pending"
    assert refresh()["status"] == status() == "review"
    assert change("accept", line="metrics").is_success
    assert refresh()["status"] == status() == "ready"


@pytest.mark.parametrize("field", ["target", "applied", "source", "hash", "duplicate", "missing"])
def test_ready_state_requires_exact_current_publication(manager, project, job, field):
    _, key, _, deliver = project
    status, change, refresh = job
    deliver(form("교육 20명"), 1)
    source = refresh()["current"]["source"]
    with manager.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        items = json.loads(db.execute("SELECT manifest FROM collection_reports WHERE job=?", (key,)).fetchone()[0])
        if field == "duplicate":
            items.append(items[0])
        elif field == "missing":
            items.clear()
        else:
            items[0][field] = "other"
        db.execute("UPDATE collection_reports SET manifest=? WHERE job=?", (json.dumps(items), key))
    assert manager.get(JOBS).json()[0]["reportStatus"] == "failed"
    invalid = status()
    assert invalid["status"] == "failed" and invalid["error"]
    assert change("confirm").status_code == 409
    assert change("retry").is_success
    replacement = refresh()
    assert replacement["status"] == "ready" and replacement["current"]["source"] != source
    assert manager.get(JOBS).json()[0]["reportStatus"] == "ready"
