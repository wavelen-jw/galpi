"""Department drafts from the applied editions of a weekly round or selected personal HWPX."""

import json
import os
from urllib.parse import quote
from uuid import uuid4

import pytest

from galpi import weekly_department as department
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import ROOT, browsers, invitation, manager, site
from tests.galpi.test_collection_review import form
from tests.galpi.test_collection_weekly import clock
from tests.galpi.test_editions import files
from tests.galpi.test_sharing import upload
from tests.galpi.test_teams import API
from tests.galpi.test_weekly_comparison import create, document, submit
from tests.galpi.test_weekly_plan import hwpx, space

PATH = API + "/weekly/department"
VISIT = "3월 17일 민원창구 합동 점검"
NAMES = ("가람 주무관", "누리 주무관", "다온 주무관")


@pytest.fixture
def model(manager, clock, monkeypatch):
    # Keep the actual selection, validation, publication and versioning paths.
    def render(bridge, base, title, dates, tasks):
        return form(" ".join(t for task in tasks for t in task["details"]), title=title), False

    monkeypatch.setattr(department.weekly_plan.writer, "render", render)
    return manager.web.models.allowed["luna"]


def view(client, **scope):
    result = client.get(PATH, params=scope)
    assert result.is_success, result.text
    return result.json()


def draft(page, *sources, job="", workspace=""):
    return dict(job=job, workspace=workspace, title="민원지원과", version=page["version"],
                model=page["model"], fullText=True, requestId=uuid4().hex,
                sources=list(sources) or [f["id"] for f in page["files"] if f["allowed"]])


def detail(text=VISIT, *refs):
    return dict(text=text, refs=list(refs) or ["D1:6"])


def reply(*details, questions=()):
    return json.dumps(dict(tasks=[dict(title="민원창구 점검", details=details or [detail()])], questions=questions))


def write(manager, command):
    response = manager.post(PATH, json=command)
    assert response.is_success, response.text
    return response.json()


def download(sid):
    return LUNA + "/files/" + sid + "/download"


def test_only_manager_can_send_a_weekly_round_and_no_silent_subset(manager, model, browsers):
    guest, stranger = browsers(), browsers()
    register(stranger, SECOND)
    ordinary = create(manager, weekly=False)
    assert manager.get(PATH, params=dict(job=ordinary["id"])).status_code == 404
    board = create(manager, names=NAMES)
    scope = dict(job=board["id"])
    assert guest.post("/work/guest", json=invitation(board["targets"][0])).json()["collection"]
    for i in range(2):
        submit(manager, board, document(project="창구 점검", plan=VISIT), index=i)
    command = draft(view(manager, **scope), **scope)
    assert len(command["sources"]) == 2
    assert not view(stranger)["rounds"]
    for client, status in ((guest, 401), (stranger, 404)):
        assert client.get(PATH, params=scope).status_code == status
        assert client.post(PATH, json=command).status_code == status
    assert manager.post(PATH, json=dict(command, fullText=False)).status_code == 403
    assert manager.post(PATH, json=dict(command, model="another")).status_code == 503
    ids = command["sources"]
    for bad in (ids[:1], ids + ids[:1], [ids[0], board["targets"][1]["draft"]]):
        assert manager.post(PATH, json=dict(command, sources=bad)).status_code in (403, 422)
    assert not model.inputs


def test_applied_only_merge_with_both_citations_correction_and_edited_history(manager, model, clock):
    board = create(manager, names=NAMES)
    scope = dict(job=board["id"])
    first = submit(manager, board, document(project="창구 점검", plan=VISIT, note="동행 여부 미정"))
    second = submit(manager, board, document(project="현장 확인", plan=VISIT), index=1)
    held = submit(manager, board, document(plan="미승인 수정본 99곳"), number=2)
    assert held["review"] and held["applied"] == first["applied"]
    # Reopen an earlier round. Its reporting period must not shift with the wall clock.
    clock("2027-03-22")
    page = view(manager, **scope)
    assert (page["start"], page["end"]) == ("2027-03-15", "2027-03-21")
    assert [f["applied"] for f in page["files"][:2]] == [first["applied"], second["applied"]]
    assert page["files"][0]["allowed"] and page["files"][0]["reason"] == "이전본 반영"
    waiting = page["files"][2]
    assert not waiting["allowed"] and not waiting["id"] and waiting["reason"] == "자료 대기"
    model.replies = [reply(detail(VISIT, "D1:8", "D2:8"), questions=[detail("동행 여부 확인", "D1:12")])]
    command = draft(page, **scope)
    plan = write(manager, command)
    assert plan["current"] and plan["names"] == list(NAMES[:2]) and not plan["changed"]
    assert write(manager, command) == plan and len(model.inputs) == 1
    sent = model.inputs[0][0]["content"].split(department.MARKER)[1]
    assert all(text not in sent for text in (*NAMES, "synthetic@example.org", "미승인 수정본"))
    docs = json.loads(sent)["documents"]
    assert set(docs) == {"D1", "D2"} and all(VISIT in d["8"] for d in docs.values())
    task, = plan["tasks"]
    assert task["merged"] and task["details"] == [VISIT]
    assert {e["source"] for e in task["evidence"]} == set(command["sources"])
    assert {e["location"] for e in task["evidence"]} == {"표 1 행 3 열 2"}
    assert plan["questions"][0]["evidence"][0]["text"] == "동행 여부 미정"

    original = manager.get(download(plan["source"])).content
    assert original.startswith(b"PK")
    doc = files(manager)[plan["source"]]
    edited = form("현장 담당자가 직접 고친 문장")
    change = manager.post(LUNA + "/files", params=dict(workspace=plan["workspace"]), content=edited, headers={
        "x-filename": quote(doc["name"]), "x-version-base": doc["id"], "x-version-token": doc["historyToken"]})
    assert change.is_success, change.text
    amended = change.json()["id"]
    revised = VISIT + " 및 5곳 추가 확인"
    submit(manager, board, document(project="창구 점검", plan=revised), number=3)
    latest = view(manager, **scope)
    previous, = latest["plans"]
    assert previous["source"] == amended and previous["edited"]
    assert not previous["current"] and previous["changed"] == [NAMES[0]]
    assert manager.post(PATH, json=dict(command, requestId=uuid4().hex)).status_code == 409
    model.replies = [reply(detail(revised, "D1:8", "D2:8"))]
    updated = write(manager, draft(latest, **scope))
    assert updated["current"] and updated["source"] not in (amended, plan["source"])
    assert len(model.inputs) == 2
    assert manager.get(download(amended)).content == edited
    assert manager.get(download(plan["source"])).content == original
    assert files(manager)[amended]["newest"] == amended


def test_only_explicit_workspace_hwpx_and_revocation_hides_citations(manager, model, browsers):
    stranger = browsers()
    register(stranger, SECOND)
    folder = space(manager)
    scope = dict(workspace=folder)
    selected = hwpx(manager, folder, "민원계획.hwpx", VISIT)
    ignored = hwpx(manager, folder, "별도계획.hwpx", "선택하지 않은 과제")
    note = upload(manager, "minutes.txt", "일반 메모", folder)
    other = hwpx(manager, space(manager, "다른 업무"))
    foreign = hwpx(stranger, space(stranger))
    page = view(manager, **scope)
    assert {f["id"] for f in page["files"] if f["allowed"]} == {selected, ignored}
    command = draft(page, selected, **scope)
    for invalid in (note, other, foreign):
        assert manager.post(PATH, json=dict(command, sources=[selected, invalid])).status_code == 403
    assert not model.inputs
    model.replies = [reply()]
    plan = write(manager, command)
    assert plan["current"] and not plan["tasks"][0]["merged"]
    saved, = manager.get(API + "/weekly/tasks").json()["saved"]
    assert (saved["level"], saved["workspace"], saved["source"]) == ("department", folder, plan["source"])
    assert not stranger.get(API + "/weekly/tasks").json()["saved"]
    assert plan["tasks"][0]["evidence"][0]["source"] == selected
    assert stranger.get(download(plan["source"])).status_code == 404
    sent = model.inputs[0][0]["content"].split(department.MARKER)[1]
    assert VISIT in sent and "선택하지 않은 과제" not in sent and "일반 메모" not in sent
    assert manager.put(LUNA + "/files/" + selected + "/permission", json=dict(enabled=False)).is_success
    revoked = view(manager, **scope)
    old, = revoked["plans"]
    assert not old["current"] and not old["tasks"][0]["evidence"]
    assert manager.post(PATH, json=draft(revoked, selected, **scope)).status_code == 403
    assert len(model.inputs) == 1


def test_bad_citations_numbers_dates_or_duplicate_details_never_published(manager, model):
    folder = space(manager)
    item = hwpx(manager, folder, text=VISIT + " / 지난 3월 10일 5곳 점검")
    scope = dict(workspace=folder)
    command = draft(view(manager, **scope), item, **scope)
    failures = [reply(detail(VISIT, "D2:6")), reply(detail(VISIT, "D1:99")),
                reply(detail("99곳 합동 점검")), reply(detail("3월 10일 5곳 점검")),
                reply(detail(), detail()), reply(questions=[detail("일정 확인", "D2:6")])]
    model.replies = failures.copy()
    for _ in failures:
        response = manager.post(PATH, json=command)
        assert response.status_code == 422 and response.json()["detail"] == "weekly_plan_evidence"
    assert not view(manager, **scope)["plans"]


def test_distinct_actions_grouped_under_a_project_are_not_a_merged_event(manager, model):
    folder = space(manager)
    first = "3월 17일 본관 점검"
    second = "3월 18일 별관 점검"
    one = hwpx(manager, folder, "본관.hwpx", first)
    two = hwpx(manager, folder, "별관.hwpx", second)
    command = draft(view(manager, workspace=folder), workspace=folder)
    refs = {sid: f"D{i}:6" for i, sid in enumerate(command["sources"], 1)}
    model.replies = [
        reply(detail(first, refs[two]), detail(second, refs[one])),
        reply(detail(first, refs[one]), detail(second, refs[two])),
    ]
    # Dates are real but the first answer attributes each one to the wrong document.
    assert manager.post(PATH, json=command).status_code == 422
    task, = write(manager, command)["tasks"]
    assert not task["merged"] and task["details"] == [first, second]


def test_long_document_title_preserved_and_download_names_fit_the_library(manager, model):
    scope = dict(workspace=space(manager))
    hwpx(manager, scope["workspace"], text=VISIT)
    command = draft(view(manager, **scope), **scope)
    command["title"] = "민원/복지 협업 " + "지방자치단체 " * 27 + "주간업무계획"
    model.replies = [reply(), reply()]
    first = write(manager, command)
    again = write(manager, dict(command, requestId=uuid4().hex))
    assert first["source"] != again["source"]
    assert first["name"].endswith(" 2027-03-15.hwpx") and again["name"].endswith(" 2027-03-15 (2).hwpx")
    for doc in (first, again):
        assert len(doc["name"]) <= 200 and "/" not in doc["name"] and doc["title"] == command["title"]
    assert "협업" not in model.inputs[0][0]["content"]


def test_conflict_without_any_confirmed_action_shows_both_originals_without_a_file(manager, model):
    scope = dict(workspace=space(manager))
    for day in (17, 18):
        hwpx(manager, scope["workspace"], f"담당자{day}.hwpx", f"3월 {day}일 시청 설명회 개최")
    model.replies = [json.dumps(dict(tasks=[], questions=[
        detail("3월 17일 또는 3월 18일 설명회 날짜 확인", "D1:6", "D2:6")]))]
    command = draft(view(manager, **scope), **scope)
    result = write(manager, command)
    assert result["reviewOnly"] and "source" not in result
    assert {q["source"] for q in result["questions"][0]["evidence"]} == set(command["sources"])
    assert not view(manager, **scope)["plans"]


def test_same_action_different_projects_and_temporary_model_outage(manager, model, monkeypatch):
    scope = dict(workspace=space(manager))
    hwpx(manager, scope["workspace"], text="청사 정비 및 도로 보수 각각 3월 17일 결과 제출")
    model.replies = [json.dumps(dict(tasks=[dict(title=project, details=[detail("3월 17일 결과 제출")])
                                           for project in ("청사 정비", "도로 보수")], questions=[]))]
    result = write(manager, draft(view(manager, **scope), **scope))
    assert len(result["tasks"]) == 2
    monkeypatch.setattr(department.collection_report, "model", lambda *args: ("", "", None))
    page = view(manager, **scope)
    assert not page["model"] and not page["files"][0]["allowed"]
    assert page["plans"][0]["current"] and not page["plans"][0]["changed"]
    assert not page["plans"][0]["tasks"][0]["evidence"]


def test_revocation_or_submission_during_generation_discards_result(manager, model, monkeypatch):
    folder = space(manager)
    item = hwpx(manager, folder, text=VISIT)
    board = create(manager, names=NAMES)
    submit(manager, board, document(project="창구 점검", plan=VISIT))

    async def delayed(provider, items, check):
        if "workspace" in scope:
            assert manager.put(LUNA + "/files/" + item + "/permission", json=dict(enabled=False)).is_success
            return reply()
        submit(manager, board, document(project="창구 점검", plan="3월 18일 점검"), number=2)
        return reply(detail(VISIT, "D1:8"))

    monkeypatch.setattr(department.insight, "complete", delayed)
    for scope in (dict(workspace=folder), dict(job=board["id"])):
        command = draft(view(manager, **scope), **scope)
        assert manager.post(PATH, json=command).status_code == 409
        assert not view(manager, **scope)["plans"]


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="isolated PostgreSQL required")
def test_department_migration_is_repeatable_and_preserves_personal_plans():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    sql = (ROOT / "scripts/galpi_weekly_department_upgrade.sql").read_text()
    ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
    assert ddl and ddl in SCHEMA_FILE.read_text()
    namespace = "dept_" + uuid4().hex
    with postgres() as db:
        db.autocommit = True
        db.execute(statement("CREATE SCHEMA {}", namespace))
        try:
            db.execute(statement("SET search_path TO {},pg_temp", namespace))
            db.execute("CREATE TABLE sources(id TEXT PRIMARY KEY)")
            db.execute((ROOT / "scripts/galpi_weekly_plan_upgrade.sql").read_text())
            db.execute("INSERT INTO sources VALUES('staff')")
            db.execute("""INSERT INTO weekly_plans(source,space,week,request,plan)
                       VALUES('staff','folder','2027-03-15','prior','{}')""")
            db.execute(sql)
            db.execute("""BEGIN;
                       INSERT INTO weekly_department_plans(source,job,space,week,request,plan)
                       VALUES('dept','round','','2027-03-15','key','{}');
                       INSERT INTO sources VALUES('dept'); COMMIT;""")
            db.execute(sql)
            assert db.execute("SELECT source FROM weekly_department_plans").fetchall() == [("dept",)]
            db.execute("DELETE FROM sources WHERE id='dept'")
            assert not db.execute("SELECT source FROM weekly_department_plans").fetchall()
            assert db.execute("SELECT source FROM weekly_plans").fetchall() == [("staff",)]
        finally:
            db.rollback()
            db.execute(statement("DROP SCHEMA {} CASCADE", namespace))
