"""Read-only form hints and version/merge races on synthetic collections."""

from io import BytesIO
import json
from zipfile import ZipFile
from xml.sax.saxutils import escape

import pytest

from galpi import collection_compile as compiler, collection_receipts as receipts
from galpi.backend.store import digest
from galpi.collection_validation import compare
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_collection import JOBS, manager, browsers, site


def form(value="", label="교육 실적 (필수)", *, title="교육 조사", extra="", span=1, optional="", rows=None):
    # Original synthetic manuscript. No edits to generated submissions or exports.
    fields = rows or [("기관명", "가람시"), (label, value), ("비고 (선택)", optional)]
    body = []
    for r, row in enumerate(fields):
        cells = []
        for c, cell in enumerate(row):
            cells.append(
                f'<tc><cellAddr colAddr="{c}" rowAddr="{r}"/><cellSpan colSpan="{span}" rowSpan="1"/>'
                f"<subList><p><run><t>{escape(cell)}</t></run></p></subList></tc>"
            )
        body.append("<tr>" + "".join(cells) + "</tr>")
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/content.hpf", "<package/>")
        z.writestr("Contents/header.xml", "<head/>")
        z.writestr(
            "Contents/section0.xml",
            f"<sec><p><run><t>{escape(title)}</t></run></p>"
            f"<p><run><tbl>{''.join(body)}</tbl></run></p>{extra}</sec>",
        )
    return raw.getvalue()


@pytest.mark.parametrize("value", ["0", "0명", "해당 없음", "해당없음", "교육 25명", "교육 0명"])
def test_explicit_values_and_optional_blanks(value):
    assert not list(compare(form(), form(value)))


@pytest.mark.parametrize(
    "label,before,value,hint",
    [
        ("교육 인원 (필수)", "", "", "필수"),
        ("*소속", "", "   ", "필수"),
        ("전화번호", "", "가나다", "숫자"),
        ("이메일", "", "연락처", "이메일"),
        ("참여 인원(명)", "", "이십명", "숫자"),
        ("작성일", "", "2026-02-29", "날짜"),
        ("추진 내용", "작성 예시: 설명회", "작성 예시: 설명회", "예시"),
        ("기관명", "예) 가람시", "가람시", "예시"),
    ],
)
def test_fields_pin_the_cell_and_explain(label, before, value, hint):
    found = list(compare(form(before, label), form(value, label)))
    assert len(found) == 1 and "2행 2열" in found[0]["location"] and hint in found[0]["reason"]


def test_structure_titles_headers_and_uncertain_entries():
    assert not list(compare(form(label="추진 내용"), form(label="추진 내용")))
    assert not list(compare(form(label="선택 항목"), form(label="선택 항목")))
    assert not list(compare(form("임의 문구", "기타"), form("임의 문구", "기타")))
    assert "제목" in list(compare(form(), form("20", title="다른 조사")))[0]["location"]
    assert "항목" in list(compare(form(), form("20", label="다른 항목")))[0]["reason"]
    assert "병합" in list(compare(form(), form("20", span=2)))[0]["reason"]
    assert "개수" in list(compare(form(), form("20", extra="<p><run><tbl/></run></p>")))[0]["reason"]
    column = form(rows=[("이름", "참여 인원 (필수)"), ("가람시", ""), ("누리군", "")])
    issues = list(compare(column, column))
    assert len(issues) == 2 and "3행 2열" in issues[1]["location"]


@pytest.fixture
def project(manager, request):
    user = manager.headers["X-Galpi-Workspace"]
    fields = dict(
        requestId="review", title="교육 조사", deadline="2027-01-01", names=json.dumps(["가람시", "누리군"])
    )
    item = manager.post(JOBS, data=fields, files={"file": ("교육.hwpx", getattr(request, "param", None) or form())}).json()
    job = item["id"]
    target = item["targets"][0]["id"]
    store = manager.web.work.state.store
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        receipts.connect(db, job, dict(title="교육 조사", addresses={"test@example.org": "가람시"}))

    def deliver(body, n, *, reason="", agency=target):
        message = dict(
            sender="test@example.org",
            stamp=1000 + n,
            target=agency,
            subject="교육 조사 정정",
            threaded=True,
            reason=reason,
            correction=True,
        )
        receipts.receive(store, user, job, message, "교육.hwpx", body, str(n))

    return JOBS + "/" + job, job, target, deliver


def test_first_incomplete_and_stale_exception_do_not_overwrite(manager, project, browsers):
    path, job, target, deliver = project
    missing = form()
    deliver(missing, 1)
    board = manager.get(path).json()
    t = board["targets"][0]
    assert t["status"] == "review" and not t["applied"] and not board["applied"]
    assert not board["compilation"] and "2행 2열" in t["request"]
    deliver(missing, 2)
    assert len(manager.get(path).json()["targets"][0]["history"]) == 1
    endpoint = path + "/" + target + "/accept"
    change = dict(id=t["review"], previous=None)
    other = browsers()
    register(other, SECOND)
    assert other.post(endpoint, json=change).status_code == 404
    assert manager.post(path + "/" + board["targets"][1]["id"] + "/accept", json=change).status_code == 404
    deliver(form("교육 20명"), 3)
    assert manager.post(endpoint, json=change).status_code == 409
    current = manager.get(path).json()
    assert current["applied"] == 1 and current["targets"][0]["status"] == "submitted"
    assert current["targets"][0]["history"][-1]["issues"] and not current["targets"][0]["review"]
    deliver(form(" ", optional="정정"), 4)
    bad = manager.get(path).json()["targets"][0]
    assert bad["review"] and bad["applied"] == current["targets"][0]["applied"]
    assert manager.get(path + "/files/" + bad["history"][0]["source"] + "/download").content.startswith(b"PK")
    choice = dict(id=bad["review"], previous=bad["applied"])
    assert manager.post(endpoint, json=dict(choice, previous=None)).status_code == 409
    accepted = manager.post(endpoint, json=choice).json()
    assert accepted["targets"][0]["history"][0]["overridden"]
    assert accepted["applied"] == 1 and manager.post(endpoint, json=choice).json() == accepted


def test_slow_merge_cannot_publish_or_lose_a_new_receipt(manager, browsers, project, monkeypatch):
    path, job, target, deliver = project
    bridge = manager.web.work.state.onedit
    old = form("교육 20명")
    new = form("교육 25명")
    deliver(old, 1)

    def intervening(_, items):
        assert items[0]["hash"] == digest(old)
        deliver(new, 2)
        return dict(hwpx=old, pages=1)

    monkeypatch.setattr(compiler, "compile_ordered", intervening)
    compiler.build(bridge, job)
    board = manager.get(path).json()
    assert board["compilation"]["status"] == "pending" and not board["compilation"]["source"]
    assert board["applied"] == 1 and len(board["targets"][0]["history"]) == 2
    monkeypatch.setattr(compiler, "compile_ordered", lambda *_: dict(hwpx=new, pages=1))
    compiler.build(bridge, job)
    output = manager.get(path).json()["compilation"]
    assert output["names"] == ["가람시"] and output["status"] == "ready" and output["pages"] == 1
    download = path + "/files/" + output["source"] + "/download"
    assert manager.get(download).content == new
    outsider = browsers()
    register(outsider, SECOND)
    assert outsider.get(download).status_code == 404
    with bridge.store.db() as db:
        assert db.execute("SELECT count(*) FROM collection_results").fetchone()[0] == 1
    deliver(form(), 3)
    assert manager.get(path).json()["compilation"] == output
    deliver(form("교육 26명"), 4)
    monkeypatch.setattr(compiler, "compile_ordered", lambda *_: dict(failed=0, error="page_number"))
    compiler.build(bridge, job)
    failed = manager.get(path).json()["compilation"]
    assert (
        failed["source"] == output["source"] and failed["failed"] == "가람시" and "쪽 번호" in failed["error"]
    )
    assert failed["status"] == "failed" and manager.get(download).content == new
    assert manager.post(path + "/compile").json()["compilation"]["status"] == "pending"


def test_candidate_with_issues_requires_explicit_selection(manager, project):
    path, job, target, deliver = project
    deliver(form(), 5, reason="확인 필요")
    board = manager.get(path).json()
    candidate = board["candidates"][0]
    assert candidate["issues"] and not board["applied"]
    change = dict(id=candidate["id"], target=target, action="apply", previous=None)
    result = manager.post(path + "/decide", json=change).json()
    assert result["applied"] == 1 and not result["candidates"]
    assert result["targets"][0]["history"][0]["overridden"]


def test_conflicting_markers_and_unmarked_blank_area_are_not_errors():
    unclear = form(rows=[("교육(필수)", ""), ("", "기타")])
    assert len(list(compare(unclear, unclear))) == 1
    conflicting = form(rows=[("종류", "인원(필수)"), ("세부(선택)", "")])
    assert not list(compare(conflicting, conflicting))
    assert list(compare(form(label="숫자만 입력"), form("1abc", label="숫자만 입력")))


def test_required_paragraph_survives_a_moved_location_but_not_removal():
    field = "<p><run><t>기관 (필수) : </t></run></p>"
    template = form("20", extra=field)
    assert "필수" in list(compare(template, form("20")))[0]["reason"]
    assert "필수" in list(compare(template, template))[0]["reason"]
    assert not list(compare(template, form("20", extra="<p/>" + field.replace(": ", ": 가람시"))))


def test_pre_upgrade_application_and_expired_worker_resume_once(manager, project, monkeypatch):
    path, job, target, deliver = project
    bridge = manager.web.work.state.onedit
    store = bridge.store
    original = form("교육 20명")
    deliver(original, 1)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM collection_runs WHERE job=?", (job,))
    compiler.backfill(store)
    compiler.backfill(store)
    assert job in compiler.due(store)
    abandoned, before = compiler.claim(store, job)
    assert compiler.claim(store, job) is None and job not in compiler.due(store)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE collection_runs SET expires=0 WHERE job=?", (job,))
    assert job in compiler.due(store)
    report = dict(hwpx=original, pages=1)
    monkeypatch.setattr(compiler, "compile_ordered", lambda *_: report)
    compiler.build(bridge, job)
    with pytest.raises(compiler.Superseded):
        compiler.publish(store, abandoned, before, report)
    compiler.backfill(store)
    assert job not in compiler.due(store)
    current = manager.get(path).json()
    assert current["compilation"]["names"] == ["가람시"]
    assert current["compilation"]["status"] == "ready"


def test_late_defective_correction_stays_a_candidate(manager, project):
    path, job, target, deliver = project
    deliver(form("교육 25명"), 20)
    deliver(form(), 10)
    board = manager.get(path).json()
    assert board["targets"][0]["status"] == "submitted"
    assert board["candidates"][0]["issues"] and board["applied"] == 1
    assert not board["targets"][0]["review"]


def test_delayed_coauthor_request_cannot_silence_new_review(manager, project, monkeypatch):
    from fastapi import HTTPException
    from galpi import collection_submit as submit

    path, job, target, deliver = project
    deliver(form("교육 20명"), 1)
    current = manager.get(path).json()["targets"][0]["applied"]
    room = "1" * 36
    data = submit.Send(
        sessionId="editor",
        room=room,
        requestId="delayed",
        previous=current,
        head=1,
        revision=1,
        generation=1,
        edition=1,
    )
    monkeypatch.setattr(submit, "authorize", lambda *_: dict(id=target, applied=current))
    pending = submit.Submission(data, target, "", "", job)
    with manager.web.db() as db:
        pending.check(db, "", "", room)
    deliver(form(), 2)
    t = manager.get(path).json()["targets"][0]
    assert t["review"] and t["applied"] == current
    with manager.web.db() as db:
        with pytest.raises(HTTPException) as stale:
            pending.check(db, "", "", room)
        assert stale.value.status_code == 409
        latest = data.model_copy(update=dict(reviewId=t["review"]))
        submit.Submission(latest, target, "", "", job).check(db, "", "", room)


def test_earlier_defective_mail_cannot_supersede_identical_later_coauthor_receipt(manager, project):
    path, job, target, deliver = project
    deliver(form("교육 20명"), 1)
    with manager.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO collection_points(submission,target,request_id,room,point,revision,source,number,submitted)
            SELECT id,target,'guest','room',1,1,source,2,1003 FROM hwpx_submissions WHERE target=?""",
            (target,),
        )
    deliver(form(), 2)
    board = manager.get(path).json()
    assert board["targets"][0]["status"] == "submitted"
    assert board["candidates"][0]["issues"] and board["applied"] == 1
