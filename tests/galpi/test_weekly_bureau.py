"""Bureau plans use the selected department editions, with attribution resolved locally."""

import json

from galpi import collection_text, weekly_department as plans
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import browsers, invitation, manager, site
from tests.galpi.test_collection_weekly import clock
from tests.galpi.test_weekly_comparison import create, document, submit
from tests.galpi.test_weekly_department import PATH, VISIT, detail, download, draft, model, reply, view, write
from tests.galpi.test_weekly_plan import hwpx, space

UNITS = ("민원행정과", "현장지원과", "안전관리과")
TITLE = "시민서비스국 주간업무계획"


def bureau(page, *sources, **scope):
    return dict(draft(page, *sources, **scope), level="bureau", title=TITLE)


def test_only_cited_units_are_attached_to_each_action_after_generation(manager, model):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    joint = VISIT + " (직원 20명)"
    other = "3월 18일 별관 점검"
    for i, action in enumerate([joint, joint, other]):
        submit(manager, board, document(project="창구 점검", plan=action), index=i)
    page = view(manager, level="bureau", **scope)
    assert [f["unit"] for f in page["files"]] == list(UNITS)
    command = bureau(page, **scope)
    model.replies = [reply(detail(joint, "D1:8", "D2:8", "D1:8"), detail(other, "D3:8"))]
    doc = write(manager, command)
    assert write(manager, command) == doc and len(model.inputs) == 1
    prompt = model.inputs[0][0]["content"]
    prefix = plans.BUREAU_PROMPT + plans.BUREAU_MARKER
    assert prompt.startswith(prefix)
    packet = json.loads(prompt[len(prefix):])
    assert packet.keys() == {"start", "end", "documents"}
    assert list(packet["documents"]) == ["D1", "D2", "D3"]
    assert all(v not in prompt for v in (*UNITS, TITLE, "@example.org", *command["sources"]))
    task, = doc["tasks"]
    assert task["mergedDetails"] == [0]
    first, second = task["details"]
    assert first.startswith("(민원행정과·현장지원과) ") and second.startswith("(안전관리과) ")
    assert first.count("20명") == 1 and "40명" not in first and joint in first
    assert first.count(UNITS[0]) == first.count(UNITS[1]) == 1 and UNITS[2] not in first
    assert other in second and UNITS[2] in second and all(unit not in second for unit in UNITS[:2])
    raw = manager.get(download(doc["source"])).content
    body = "\n".join(collection_text.paragraphs(collection_text.roots(raw)))
    assert first in body and second in body and "@example.org" not in body


def test_two_documents_from_one_unit_do_not_imply_joint_responsibility(manager, model):
    scope = dict(workspace=space(manager))
    outputs = [hwpx(manager, scope["workspace"], name, VISIT) for name in (
        "기획과 주간업무계획 2027-03-15 (2).hwpx", "기획과_일정.hwpx")]
    page = view(manager, level="bureau", **scope)
    assert {f["unit"] for f in page["files"]} == {"기획과"}
    model.replies = [reply(detail(VISIT, "D1:6", "D2:6"))]
    plan = write(manager, bureau(page, **scope))
    task, = plan["tasks"]
    assert not task["merged"] and not task["mergedDetails"]
    assert task["title"] == "민원창구 점검" and task["details"] == ["(기획과) " + VISIT]
    assert {e["source"] for e in task["evidence"]} == set(outputs)


def test_level_separates_versions_consent_and_history_including_legacy_record(manager, model):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    submit(manager, board, document(project="창구 점검", plan=VISIT))
    lower = view(manager, **scope)
    upper = view(manager, level="bureau", **scope)
    assert upper["version"] != lower["version"]
    request = draft(lower, **scope)
    assert manager.post(PATH, json=dict(request, level="bureau")).status_code == 409
    assert not model.inputs
    model.replies = [reply(detail(VISIT, "D1:8"))] * 2
    own = write(manager, request)
    assert own["tasks"][0]["details"] == [VISIT]
    # A 23rd-release manuscript does not carry a level in its packet.
    with manager.web.work.state.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        source = own["source"]
        row = db.execute("SELECT plan FROM weekly_department_plans WHERE source=?", (source,)).fetchone()
        record = json.loads(row[0])
        record.pop("level", None)
        db.execute("UPDATE weekly_department_plans SET plan=? WHERE source=?", (json.dumps(record), source))
    assert not view(manager, level="bureau", **scope)["plans"]
    top = write(manager, dict(request, version=upper["version"], level="bureau"))
    assert top["source"] != source
    assert top["tasks"][0]["details"][0].startswith(f"({UNITS[0]}) ")
    for level, expected in (("department", source), ("bureau", top["source"])):
        found, = view(manager, level=level, **scope)["plans"]
        assert found["source"] == expected and found["current"]
    assert write(manager, request)["source"] == source and len(model.inputs) == 2


def test_bureau_requires_owner_full_text_and_an_explicit_selection(manager, model, browsers):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    for i in range(2):
        submit(manager, board, document(project="창구 점검", plan=VISIT), index=i)
    command = bureau(view(manager, level="bureau", **scope), **scope)
    guest, other = browsers(), browsers()
    register(other, SECOND)
    assert guest.post("/work/guest", json=invitation(board["targets"][0])).json()["collection"]
    for client, code in ((guest, 401), (other, 404)):
        assert client.get(PATH, params=dict(level="bureau", **scope)).status_code == code
        assert client.post(PATH, json=command).status_code == code
    assert not view(other, level="bureau")["rounds"]
    assert manager.post(PATH, json=dict(command, fullText=False)).status_code == 403
    partial = dict(command, sources=command["sources"][:1])
    assert manager.post(PATH, json=partial).status_code in (403, 422)
    assert manager.post(PATH, json=dict(command, level="invalid")).status_code == 422
    assert not model.inputs


def test_selected_workspace_units_stay_local_and_cannot_extend_the_selection(manager, model):
    scope = dict(workspace=space(manager))
    chosen = hwpx(manager, scope["workspace"], "기획과.hwpx", VISIT)
    other = hwpx(manager, scope["workspace"], "다른과.hwpx", "별도 업무")
    page = view(manager, level="bureau", **scope)
    assert "기획과" in next(f["unit"] for f in page["files"] if f["id"] == chosen)
    command = bureau(page, chosen, **scope)
    for key in (other, "missing"):
        assert manager.post(PATH, json=dict(command, units={key: "지원과"})).status_code in (403, 422)
    for invalid in ("   ", "test@example.org", "기획과\n3월 19일 임의 일정"):
        assert manager.post(PATH, json=dict(command, units={chosen: invalid})).status_code == 422
    assert not model.inputs
    model.replies = [reply()]
    doc = write(manager, dict(command, units={chosen: "혁신추진단"}))
    text, = doc["tasks"][0]["details"]
    assert "혁신추진단" in text and "기획과" not in text and "다른과" not in text
    prompt = model.inputs[0][0]["content"]
    assert all(term not in prompt for term in ("혁신추진단", "기획과.hwpx", "별도 업무", chosen))
    assert manager.put(LUNA + "/files/" + chosen + "/permission", json=dict(enabled=False)).is_success
    plan, = view(manager, level="bureau", **scope)["plans"]
    assert not plan["current"] and not plan["tasks"][0]["evidence"]


def test_approved_department_manuscript_can_feed_bureau_but_not_itself(manager, model):
    folder = space(manager, "과별 취합")
    scope = dict(workspace=folder)
    author = space(manager, "담당자별 취합")
    hwpx(manager, author, "합동 점검.hwpx", VISIT)
    model.replies = [reply(), reply()]
    lower = write(manager, draft(view(manager, workspace=author), workspace=author))

    def move_and_allow(doc):
        path = LUNA + "/files/" + doc["source"]
        move = manager.put(path + "/workspace", json=dict(previous=doc["workspace"], workspace=folder))
        assert move.is_success, move.text
        assert manager.put(path + "/permission", json=dict(enabled=True)).is_success

    move_and_allow(lower)
    assert not view(manager, **scope)["files"]
    page = view(manager, level="bureau", **scope)
    chosen, = page["files"]
    assert chosen["allowed"] and chosen["id"] == lower["source"]
    top = write(manager, bureau(page, **scope))
    assert VISIT in top["tasks"][0]["details"][0]
    move_and_allow(top)
    after = view(manager, level="bureau", **scope)
    assert [f["id"] for f in after["files"]] == [lower["source"]]
    assert not view(manager, **scope)["files"]
    assert manager.post(PATH, json=bureau(after, top["source"], **scope)).status_code == 403
    assert len(model.inputs) == 2


def test_conflict_uses_both_sources_then_only_the_valid_correction(manager, model):
    board = create(manager, names=UNITS)
    scope = dict(job=board["id"])
    for i, day in enumerate((17, 18)):
        submit(manager, board, document(project="설명회", plan=f"3월 {day}일 설명회 개최"), index=i)
    command = bureau(view(manager, level="bureau", **scope), **scope)
    event = "3월 17일 설명회 개최"
    model.replies = [json.dumps(dict(tasks=[], questions=[
        detail("설명회 일자 3월 17일 또는 3월 18일 확인", "D1:8", "D2:8")])),
        reply(detail(event, "D1:8", "D2:8"))]
    held = write(manager, command)
    assert held["reviewOnly"] and {e["source"] for e in held["questions"][0]["evidence"]} == set(command["sources"])
    assert not view(manager, level="bureau", **scope)["plans"]
    submit(manager, board, document(project="설명회", plan=event), index=1, number=2)
    assert manager.post(PATH, json=command).status_code == 409
    page = view(manager, level="bureau", **scope)
    updated = write(manager, bureau(page, **scope))
    assert updated["current"] and not updated["questions"] and len(model.inputs) == 2
    bad = submit(manager, board, document(plan="접수 대기 99곳"), index=1, number=3)
    assert bad["review"]
    same = view(manager, level="bureau", **scope)
    assert same["plans"][0]["current"] and same["files"][1]["reason"] == "이전본 반영"
    submit(manager, board, document(project="설명회", plan=event + " 50명"), index=1, number=4)
    latest = view(manager, level="bureau", **scope)
    assert not latest["plans"][0]["current"] and latest["plans"][0]["changed"] == [UNITS[1]]
    assert len(model.inputs) == 2


def test_malformed_response_is_distinct_from_unfounded_content_and_preserves_last_plan(manager, model):
    scope = dict(workspace=space(manager))
    hwpx(manager, scope["workspace"], "기획과.hwpx", VISIT)
    page = view(manager, level="bureau", **scope)
    model.replies = [reply(), reply() + '"}', reply(detail("99명 현장 방문"))]
    current = write(manager, bureau(page, **scope))
    for reason in ("weekly_plan_format", "weekly_plan_evidence"):
        response = manager.post(PATH, json=bureau(page, **scope))
        assert response.status_code == 422 and response.json()["detail"] == reason
        saved, = view(manager, level="bureau", **scope)["plans"]
        assert saved["source"] == current["source"] and saved["current"]
    assert len(model.inputs) == 3
