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

    def summary(applied, attention, state, count, value=None):
        listed = manager.get(JOBS).json()
        headline = listed[0].pop("headline", None)
        if value is None:
            assert headline is None
        else:
            assert headline.endswith(f"합계 {value}명")
        assert listed == [
            dict(id=key, title="교육 조사", deadline="2027-01-01", total=2, applied=applied,
                 attention=attention, reportStatus=state, reportCount=count, mailPending=True)
        ]

    summary(0, 2, "waiting", 0)
    deliver(form(), 1)
    summary(0, 2, "waiting", 0)
    deliver(form("교육 20명"), 2)
    summary(1, 1, "pending", 0)
    refresh()
    summary(1, 1, "ready", 1, 20)
    deliver(form("교육 30명"), 3, agency=targets[1]["id"])
    summary(2, 0, "pending", 1)
    refresh()
    summary(2, 0, "ready", 2, 50)
    deliver(form(" ", optional="잘못된 정정"), 4)
    summary(2, 1, "pending", 2)
    refresh()
    summary(2, 1, "ready", 2, 50)
    deliver(form("교육 25명"), 5)
    summary(2, 0, "pending", 2)
    refresh()
    summary(2, 0, "ready", 2, 55)
    # A total covering only one agency is not a headline for the whole job.
    deliver(form("해당 없음"), 6, agency=targets[1]["id"])
    refresh()
    summary(2, 0, "ready", 2)
    assert other.get(JOBS).json() == []
    another = start(manager).json()
    assert [j["id"] for j in manager.get(JOBS).json()] == [another["id"], key]


def test_saved_report_without_headline_still_opens(manager, project, job):
    path, key, _, deliver = project
    status, change, refresh = job
    deliver(form("교육 20명"), 1)
    current = refresh()["current"]
    assert change("confirm").is_success
    url = path + "/files/" + current["source"] + "/download"
    original = manager.get(url)
    assert original.is_success and original.content
    # Editions published before the manager list gained totals have no headline.
    with manager.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        lines = json.loads(db.execute("SELECT lines FROM collection_reports WHERE job=?", (key,)).fetchone()[0])
        assert lines[0].pop("headline").endswith("20명")
        db.execute("UPDATE collection_reports SET lines=? WHERE job=?", (json.dumps(lines), key))
    listed, = manager.get(JOBS).json()
    assert listed["reportStatus"] == "ready" and "headline" not in listed
    reopened = status()
    assert reopened["current"]["source"] == reopened["confirmed"][0]["source"] == current["source"]
    assert manager.get(url).content == original.content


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
    listed = manager.get(JOBS).json()[0]
    assert listed["reportStatus"] == "failed" and "headline" not in listed
    invalid = status()
    assert invalid["status"] == "failed" and invalid["error"]
    assert change("confirm").status_code == 409
    assert change("retry").is_success
    replacement = refresh()
    assert replacement["status"] == "ready" and replacement["current"]["source"] != source
    listed = manager.get(JOBS).json()[0]
    assert listed["reportStatus"] == "ready" and listed["headline"].endswith("20명")


def test_resubmitting_the_applied_original_clears_a_held_notice_without_changing_edition(manager, project, job):
    from galpi.collection_submit import Send, Submission

    path, key, target, deliver = project
    status, change, refresh = job
    deliver(form("교육 20명"), 1)
    first = refresh()
    assert change("confirm").is_success
    deliver(form(), 2)
    held = refresh()
    action, = (r for r in held["lines"] if r["id"] == "correction")
    assert action["section"] == "제출 현황"
    assert not any(line["section"] == "향후 조치" for line in held["lines"])
    assert all(word in action["text"] for word in ("가람시", "교육 실적 누락", "기존 20명 유지", "보완 요청"))
    point = manager.get(path).json()["targets"][0]
    data = Send(sessionId="editor", room="0"*36, requestId="match", previous=point["applied"],
                generation=1, edition=1, head=1, revision=1, reviewId=point["review"])
    with manager.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        original = db.execute(
            """SELECT s.id,s.hash,h.number FROM sources s JOIN hwpx_submissions h ON h.source=s.id
               WHERE h.id=?""", (point["applied"],)
        ).fetchone()
        Submission(data, target, "", "", key).record(db, original, [])
    assert status()["status"] == "pending"
    updated = refresh()
    assert updated["current"]["inputs"] == first["current"]["inputs"]
    assert updated["confirmed"][0]["source"] == first["current"]["source"]
    assert not any("이전본 반영" in r["text"] or r["id"] in ("comparison", "correction") for r in updated["lines"])
