"""Agency drafts combine the current bureau editions and retain lower-level histories."""

import json

import pytest

from galpi import collection_text, weekly_department as plans
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import browsers, invitation, manager, site
from tests.galpi.test_collection_weekly import clock
from tests.galpi.test_weekly_bureau import bureau
from tests.galpi.test_weekly_comparison import create, document, submit
from tests.galpi.test_weekly_department import PATH, VISIT, detail, download, draft, model, reply, view, write
from tests.galpi.test_weekly_plan import hwpx, space

UNITS = ("기획조정실", "시민안전국", "교통국")
TITLE = "가온시 주간업무계획"


def agency(page, *sources, **scope):
    return dict(draft(page, *sources, **scope), level="agency", title=TITLE)


def test_bureau_names_from_filenames_are_suggestions_only():
    for unit in ("혁신국", "재난안전본부", "기획조정실"):
        filename = f"{unit}_주간업무계획 2027-03-15 (2).hwpx"
        assert plans.suggested_unit(filename, filename=True, level="agency") == unit
    for filename in ("지원.hwpx", "신청.hwpx", "국별 주간계획.hwpx", "혁신국·복지국 업무.hwpx", "주간업무계획.hwpx"):
        assert not plans.suggested_unit(filename, filename=True, level="agency")


def test_direct_decision_and_joint_action_use_only_the_cited_bureaus(manager, model):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    decision = "3월 15일 통학로 개선안 시장 결재"
    event = "3월 17일 통학로 12곳 합동 점검"
    for i, action in enumerate((decision, event + " 및 시설물 확인", event + " 및 신호체계 확인")):
        submit(manager, board, document(project="통학로 개선", plan=action), index=i)
    page = view(manager, level="agency", **scope)
    assert [f["unit"] for f in page["files"]] == list(UNITS)
    command = agency(page, **scope)
    joint = event + " 및 시설물·신호체계 확인"
    model.replies = [json.dumps(dict(tasks=[dict(title="통학로 개선", details=[
        detail(decision, "D1:8"), detail(joint, "D3:8", "D2:8", "D3:8")])], questions=[]))]
    plan = write(manager, command)
    assert write(manager, command) == plan and len(model.inputs) == 1
    prompt = model.inputs[0][0]["content"]
    prefix = plans.AGENCY_PROMPT + plans.AGENCY_MARKER
    assert prompt.startswith(prefix)
    packet = json.loads(prompt[len(prefix):])
    assert packet.keys() == {"start", "end", "documents"}
    assert list(packet["documents"]) == ["D1", "D2", "D3"]
    assert all(term not in prompt for term in (*UNITS, TITLE, "@example.org", *command["sources"]))
    task, = plan["tasks"]
    assert task["mergedDetails"] == [1]
    assert task["details"] == [f"(기획조정실) {decision}", f"(시민안전국·교통국) {joint}"]
    assert {q["source"] for q in task["evidence"]} == set(command["sources"])
    raw = manager.get(download(plan["source"])).content
    body = "\n".join(collection_text.paragraphs(collection_text.roots(raw)))
    assert all(line in body for line in task["details"]) and body.count("12곳") == 1


def test_agency_requires_manager_and_consent_for_all_applied_editions(manager, model, browsers):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    for i in range(2):
        submit(manager, board, document(project="점검", plan=VISIT), index=i)
    page = view(manager, level="agency", **scope)
    command = agency(page, **scope)
    assert len(command["sources"]) == 2 and page["files"][2]["reason"] == "자료 대기"
    guest, other = browsers(), browsers()
    register(other, SECOND)
    assert guest.post("/work/guest", json=invitation(board["targets"][0])).json()["collection"]
    for client, code in ((guest, 401), (other, 404)):
        assert client.get(PATH, params=dict(level="agency", **scope)).status_code == code
        assert client.post(PATH, json=command).status_code == code
    assert manager.post(PATH, json=dict(command, fullText=False)).status_code == 403
    assert manager.post(PATH, json=dict(command, sources=command["sources"][:1])).status_code == 422
    assert manager.post(PATH, json=dict(command, level="bureau")).status_code == 409
    assert not model.inputs


def test_schedule_conflict_and_correction_keep_original_and_previous_valid_submission(manager, model):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    event = "3월 18일 시청 합동 설명회"
    for i, action in enumerate((VISIT, event, "3월 19일 시청 합동 설명회")):
        submit(manager, board, document(project="민원 개선", plan=action), index=i)
    page = view(manager, level="agency", **scope)
    visit = detail(VISIT, "D1:8")
    model.replies = [reply(visit, questions=[detail("3월 18일 또는 3월 19일 개최 여부", "D2:8", "D3:8")]),
                     reply(visit, detail(event, "D2:8", "D3:8"))]
    original = write(manager, agency(page, **scope))
    raw = manager.get(download(original["source"])).content
    conflict, = original["questions"]
    assert {q["name"] for q in conflict["evidence"]} == set(UNITS[1:])
    assert "설명회" not in "".join(collection_text.paragraphs(collection_text.roots(raw)))
    submit(manager, board, document(project="민원 개선", plan=event), index=2, number=2)
    assert manager.post(PATH, json=agency(page, **scope)).status_code == 409
    revised = view(manager, level="agency", **scope)
    assert revised["plans"][0]["changed"] == [UNITS[2]]
    updated = write(manager, agency(revised, **scope))
    assert not updated["questions"] and updated["tasks"][0]["details"][1] == f"(시민안전국·교통국) {event}"
    invalid = submit(manager, board, document(plan="3월 20일 행사 변경"), index=2, number=3)
    assert invalid["review"]
    latest = view(manager, level="agency", **scope)
    assert latest["files"][2]["reason"] == "이전본 반영"
    current, older = latest["plans"]
    assert current["current"] and not older["current"] and current["source"] == updated["source"]
    assert manager.get(download(older["source"])).content == raw and len(model.inputs) == 2


def test_local_unit_override_cannot_add_unselected_sources_or_unfounded_details(manager, model):
    scope = dict(workspace=space(manager))
    selected = hwpx(manager, scope["workspace"], "별첨.hwpx", VISIT + " / 지난 3월 10일 18명 참석")
    unused = hwpx(manager, scope["workspace"], "복지국.hwpx", "선택하지 않은 원고")
    page = view(manager, level="agency", **scope)
    command = agency(page, selected, **scope)
    for key, label in ((unused, "복지국"), (selected, "name@example.org"), (selected, "혁신국\n3월 20일 현장 점검")):
        assert manager.post(PATH, json=dict(command, units={key: label})).status_code == 422
    assert not model.inputs
    command["units"] = {selected: "혁신국"}
    # An out-of-week date and a count used as a day are both invalid despite matching numbers.
    invalid = [detail(VISIT, "D2:6"), detail(VISIT, "D1:90"), detail("3월 10일 점검"),
               detail("3월 18일 점검"), detail("99곳 점검")]
    model.replies = [reply(item) for item in invalid] + [reply()]
    for _ in invalid:
        error = manager.post(PATH, json=command)
        assert error.status_code == 422 and error.json()["detail"] == "weekly_plan_evidence"
    assert not view(manager, level="agency", **scope)["plans"]
    saved = write(manager, command)
    assert saved["tasks"][0]["details"] == [f"(혁신국) {VISIT}"]
    assert all(term not in str(model.inputs) for term in ("혁신국", "별첨.hwpx", "선택하지 않은 원고"))
    assert manager.put(LUNA + "/files/" + selected + "/permission", json=dict(enabled=False)).is_success
    old, = view(manager, level="agency", **scope)["plans"]
    assert not old["current"] and not old["tasks"][0]["evidence"]


def test_approved_lower_level_plans_flow_up_only_and_histories_remain_separate(manager, model):
    author = dict(workspace=space(manager, "주간 계획"))
    target = dict(workspace=space(manager, "기관 취합"))
    hwpx(manager, author["workspace"], "민원과.hwpx", VISIT)

    def office(page, *sources, **scope):
        return dict(draft(page, *sources, **scope), level="office", title="시민지원실 주간업무계획")

    levels = {"department": draft, "bureau": bureau, "office": office, "agency": agency}
    pages = {level: view(manager, level=level, **author) for level in levels}
    assert len({p["version"] for p in pages.values()}) == len(levels)
    model.replies = [reply()] * (len(levels) + 1)
    outputs = {}
    for level, build in levels.items():
        doc = write(manager, build(pages[level], **author))
        outputs[level] = doc["source"]
        move = manager.put(LUNA + "/files/" + doc["source"] + "/workspace",
                           json=dict(previous=doc["workspace"], **target))
        assert move.is_success, move.text
    for level, source in outputs.items():
        saved, = view(manager, level=level, **author)["plans"]
        assert saved["source"] == source
    disabled = view(manager, level="agency", **target)
    assert not any(f["allowed"] for f in disabled["files"])
    assert manager.post(PATH, json=agency(disabled, outputs["bureau"], **target)).status_code == 403
    for source in outputs.values():
        assert manager.put(LUNA + "/files/" + source + "/permission", json=dict(enabled=True)).is_success
    allowed = {"department": set(), "bureau": {outputs["department"]},
               "office": {outputs["department"], outputs["bureau"]},
               "agency": {outputs["department"], outputs["bureau"], outputs["office"]}}
    for level, build in levels.items():
        page = view(manager, level=level, **target)
        assert {f["id"] for f in page["files"]} == allowed[level]
        for blocked in set(outputs.values()) - allowed[level]:
            assert manager.post(PATH, json=build(page, blocked, **target)).status_code == 403
    upper = write(manager, agency(view(manager, level="agency", **target), outputs["bureau"], **target))
    task, = upper["tasks"]
    assert task["details"] == [f"(시민서비스국) {VISIT}"]
    assert {e["source"] for e in task["evidence"]} == {outputs["bureau"]}
    assert len(model.inputs) == len(levels) + 1


def test_only_redundant_closers_after_a_complete_manuscript_are_ignored(manager, model):
    scope = dict(workspace=space(manager))
    hwpx(manager, scope["workspace"], "혁신국.hwpx", VISIT)
    page = view(manager, level="agency", **scope)
    command = agency(page, **scope)
    model.replies = [reply(detail("근거 없는 방문 99곳")) + '"}', reply() + '"}']
    error = manager.post(PATH, json=command)
    assert error.status_code == 422 and error.json()["detail"] == "weekly_plan_evidence"
    assert not view(manager, level="agency", **scope)["plans"]
    plan = write(manager, command)
    assert plan["tasks"][0]["details"] == [f"(혁신국) {VISIT}"]
    assert len(model.inputs) == 2


def test_reject_partial_manuscripts_extra_values_and_commentary():
    for text in (reply()[:-1], reply() + reply(), reply() + " 추가 지시",
                 reply() + '""', "[]", reply() + '"tasks":[]}'):
        with pytest.raises(json.JSONDecodeError):
            plans.weekly_plan.manuscript(text)
