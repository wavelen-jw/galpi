"""Review changes against two immutable receipts and the current, privately edited HWPX."""

import asyncio
import json
from urllib.parse import quote
from uuid import uuid4

import pytest

from galpi import weekly_revision as revision
from galpi.onedit import weekly_plan as writer
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import browsers, manager, site
from tests.galpi.test_collection_weekly import clock
from tests.galpi.test_editions import files
from tests.galpi.test_weekly_comparison import create, document, submit
from tests.galpi.test_weekly_department import PATH, detail, download, draft, reply, view, write
from tests.galpi.test_weekly_plan_hwpx import bridge

CHECK = PATH + "/revision"
SAVE = CHECK + "/apply"
BEFORE = "3월 17일 시민 40명 대상 민원창구 합동 점검"
OTHER = "3월 18일 민원실 현장 교육"
TITLE = "민원창구 점검"


def correction(after="55명", before="40명", **kw):
    op = dict(line="P2", before=before, after=after, oldRefs=["D1:8"], refs=["D1:8"])
    return json.dumps(dict(changes=[dict(op, **kw)], notices=[]))


def record(client, board, number, text, note=OTHER):
    return submit(client, board, document(project=TITLE, plan=text, note=note), number=number)


def command(client, board):
    job = board["id"]
    scope = view(client, job=job)
    first = scope["plans"][0]
    return dict(job=job, level="department", model=scope["model"], version=scope["version"],
                base=first["source"], fullText=True, requestId=uuid4().hex)


def post(client, path, payload):
    response = client.post(path, json=payload)
    assert response.is_success, response.text
    return response.json()


@pytest.fixture
def case(manager, bridge, clock, monkeypatch):
    monkeypatch.setattr(manager.web.work.state, "onedit", bridge, raising=False)
    model = manager.web.models.allowed["luna"]
    board = create(manager, names=("담당",))
    record(manager, board, 1, BEFORE)
    model.replies = [reply(detail(BEFORE, "D1:8"), detail(OTHER, "D1:12"))]
    scope = dict(job=board["id"])
    page = view(manager, **scope)
    plan = write(manager, draft(page, **scope))
    assert "revision" not in view(manager, **scope)["plans"][0]
    record(manager, board, 2, BEFORE.replace("40명", "55명"))
    return model, board, plan


def edit(client, plan, bridge, replacement):
    doc = files(client)[plan["source"]]
    raw = client.get(download(doc["id"])).content
    lines = writer.paragraphs(raw)
    idx = next(i for i, s in enumerate(lines) if "40명" in s)
    changed = writer.revise(bridge, raw, {idx: lines[idx].replace("40명", replacement)})
    return save_edition(client, plan, doc, changed)


def save_edition(client, plan, doc, changed):
    result = client.post(LUNA + "/files", params=dict(workspace=plan["workspace"]), content=changed, headers={
        "x-filename": quote(doc["name"]), "x-version-base": doc["id"], "x-version-token": doc["historyToken"]})
    assert result.is_success, result.text
    return changed


def test_same_count_in_a_private_replacement_needs_manager_confirmation(manager, case, bridge):
    model, board, plan = case
    doc = files(manager)[plan["source"]]
    original = manager.get(download(doc["id"])).content
    lines = writer.paragraphs(original)
    idx = next(i for i, s in enumerate(lines) if BEFORE in s)
    local = writer.revise(bridge, original, {idx: "○ 3월 17일 별관 교육 40명"})
    save_edition(manager, plan, doc, local)
    model.replies = [correction()]
    body = command(manager, board)
    preview = post(manager, CHECK, body)
    item, = preview["changes"]
    assert item["conflict"] and "별관 교육 40명" in item["before"]
    result = post(manager, SAVE, dict(body, key=preview["key"], accept=[], keep=["P2"]))
    assert result["source"] == body["base"] and manager.get(download(result["source"])).content == local
    assert "별관 교육" not in str(model.inputs)


def test_manager_keeps_private_number_and_accepts_unrelated_change_in_same_line(manager, case, bridge):
    model, board, plan = case
    local = edit(manager, plan, bridge, "43명(현장 안내 포함)")
    record(manager, board, 3, BEFORE.replace("40명", "55명").replace("민원창구", "이동창구"))
    model.replies = [json.dumps(dict(changes=[
        dict(line="P2", before=a, after=b, oldRefs=["D1:8"], refs=["D1:8"])
        for a, b in [("40명", "55명"), ("민원창구", "이동창구")]], notices=[]))]
    body = command(manager, board)
    preview = post(manager, CHECK, body)
    change, = preview["changes"]
    assert change["conflict"] and "55명" in change["after"]
    assert change["partial"] == change["before"].replace("민원창구", "이동창구")
    data = dict(body, key=preview["key"], accept=["P2"], partial=["P2"])
    for invalid in [dict(partial=["P3"]), dict(partial=["P2", "P2"]), dict(accept=[], keep=["P2"])]:
        assert manager.post(SAVE, json={**data, **invalid}).status_code == 409
    result = post(manager, SAVE, data)
    assert post(manager, SAVE, data) == result and result["current"] and result["edited"]
    output = writer.paragraphs(manager.get(download(result["source"])).content)
    assert output == [s.replace("민원창구 합동", "이동창구 합동") for s in writer.paragraphs(local)]
    assert manager.get(download(body["base"])).content == local
    record(manager, board, 4, BEFORE.replace("40명", "62명").replace("민원창구", "이동창구"))
    model.replies = [correction("62명", "55명")]
    next_change, = post(manager, CHECK, command(manager, board))["changes"]
    assert next_change["conflict"] and "43명(현장 안내 포함)" in next_change["before"]
    assert "62명(현장 안내 포함)" in next_change["after"] and "이동창구" in next_change["after"]
    assert "현장 안내 포함" not in str(model.inputs) and "43명" not in str(model.inputs)


@pytest.mark.parametrize("action", ["delete", "duplicate", "move"])
def test_manager_rearranges_tasks_before_two_corrections(manager, case, bridge, action):
    model, board, plan = case
    doc = files(manager)[plan["source"]]
    original = manager.get(download(doc["id"])).content
    title, period, *_ = writer.paragraphs(original)
    memo = "담당자 직접 추가 · 현장 인력 별도 협의"
    details = {"delete": [OTHER, memo], "duplicate": [BEFORE, memo, BEFORE, OTHER],
               "move": [OTHER, BEFORE, memo]}[action]
    local, _ = writer.render(bridge, original, title, period, [dict(title=TITLE, details=details)])
    save_edition(manager, plan, doc, local)
    record(manager, board, 3, BEFORE.replace("40명", "55명"), note=OTHER.replace("18일", "19일"))
    model.replies = [json.dumps(dict(changes=[
        dict(line="P2", before="40명", after="55명", oldRefs=["D1:8"], refs=["D1:8"]),
        dict(line="P3", before="18일", after="19일", oldRefs=["D1:12"], refs=["D1:12"]),
    ], notices=[]))]
    body = command(manager, board)
    preview = post(manager, CHECK, body)
    first, second = preview["changes"]
    assert second["id"] == "P3" and not second["conflict"]
    data = dict(body, key=preview["key"], accept=["P2", "P3"])
    expected = [s.replace("18일", "19일") for s in writer.paragraphs(local)]
    if action == "move":
        assert not first["conflict"] and not first.get("unplaced")
        expected = [s.replace("40명", "55명") for s in expected]
    else:
        assert first["unplaced"] and first["conflict"] and "55명" in first["after"]
        assert manager.post(SAVE, json=data).status_code == 409
        data.update(accept=["P3"], keep=["P2"])
    result = post(manager, SAVE, data)
    assert result["current"] and result["edited"]
    assert writer.paragraphs(manager.get(download(result["source"])).content) == expected
    assert manager.get(download(body["base"])).content == local
    assert memo not in str(model.inputs)
    if action != "move":
        record(manager, board, 4, BEFORE.replace("40명", "65명"), note=OTHER.replace("18일", "19일"))
        model.replies = [correction("65명", "55명")]
        next_body = command(manager, board)
        later = post(manager, CHECK, next_body)
        assert later["changes"][0]["unplaced"]
        kept = post(manager, SAVE, dict(next_body, key=later["key"], accept=[], keep=["P2"]))
        assert kept["current"] and kept["source"] == result["source"]


def test_partial_revision_reuses_preview_records_review_and_preserves_same_line_edits(manager, case, bridge):
    model, board, plan = case
    raw = edit(manager, plan, bridge, "40명(별도 차량 준비)")
    body = command(manager, board)
    model.replies = [correction()]
    result = post(manager, CHECK, body)
    assert result == post(manager, CHECK, body)
    assert len(model.inputs) == 2
    text = model.inputs[-1][0]["content"]
    assert "별도 차량" not in text and "synthetic@example" not in text
    assert "40명" in text and "55명" in text
    proposal, = result["changes"]
    assert not proposal["conflict"] and "55명(별도 차량 준비)" in proposal["after"]
    assert "55명" in proposal["evidence"][0]["text"]
    stale = view(manager, job=body["job"])["plans"][0]
    assert not stale["current"] and "_revision" not in stale
    fields = dict(body, key=result["key"], accept=["P2"])
    for bad in (dict(accept=[]), dict(accept=["P5"]), dict(key="another"), dict(requestId="other")):
        assert manager.post(SAVE, json={**fields, **bad}).status_code == 409
    fresh = post(manager, SAVE, fields)
    assert fresh == post(manager, SAVE, fields) and len(model.inputs) == 2
    assert fresh["current"] and fresh["edited"] and fresh["revised"]
    assert fresh["source"] != body["base"]
    updated = manager.get(download(fresh["source"])).content
    assert writer.paragraphs(updated) == [s.replace("40명", "55명") for s in writer.paragraphs(raw)]
    assert manager.get(download(body["base"])).content == raw
    assert len(view(manager, job=body["job"])["plans"]) == 2
    # Update the same sentence a second time, retaining the user's addition.
    record(manager, board, 3, BEFORE.replace("40명", "62명"))
    model.replies = [correction("62명", "55명")]
    second = command(manager, board)
    change = post(manager, CHECK, second)
    assert "62명(별도 차량 준비)" in change["changes"][0]["after"]
    assert "별도 차량" not in model.inputs[-1][0]["content"]


@pytest.mark.parametrize("keep", [True, False])
def test_conflicting_user_choice_and_repeated_correction(manager, case, bridge, keep):
    model, board, plan = case
    mine = edit(manager, plan, bridge, "43명")
    model.replies = [correction()]
    body = command(manager, board)
    preview = post(manager, CHECK, body)
    item, = preview["changes"]
    assert item["conflict"] and "43명" in item["before"] and "55명" in item["after"]
    fields = dict(body, key=preview["key"], accept=[] if keep else ["P2"], keep=["P2"] if keep else [])
    assert manager.post(SAVE, json=dict(fields, accept=[], keep=[])).status_code == 409
    assert manager.post(SAVE, json=dict(fields, accept=["P2"], keep=["P2"])).status_code == 409
    result = post(manager, SAVE, fields)
    assert result == post(manager, SAVE, fields)
    assert result["current"] and (result["source"] == body["base"]) == keep
    raw = manager.get(download(result["source"])).content
    assert (raw == mine) == keep
    record(manager, board, 3, BEFORE.replace("40명", "79명"))
    model.replies = [correction("79명", "55명")]
    another, = post(manager, CHECK, command(manager, board))["changes"]
    assert another["conflict"] == keep
    assert "79명" in another["after"]


def test_no_impact_no_file_and_fresh_data_checked(manager, case):
    model, board, plan = case
    record(manager, board, 3, BEFORE, note=OTHER + " (내부 준비물은 별도 안내)")
    body = command(manager, board)
    original = manager.get(download(plan["source"])).content
    model.replies = ['{"changes":[],"notices":[]}']
    preview = post(manager, CHECK, body)
    assert not preview["changes"]
    fields = dict(body, key=preview["key"], accept=[])
    result = post(manager, SAVE, fields)
    assert result == post(manager, SAVE, fields) and result["current"]
    assert len(view(manager, job=board["id"])["plans"]) == 1
    assert result["source"] == plan["source"] and manager.get(download(result["source"])).content == original


def test_deny_stale_preview_wrong_period_unknown_source_and_unverified_claim(manager, case, browsers):
    model, board, plan = case
    body = command(manager, board)
    other = browsers()
    register(other, SECOND)
    assert manager.post(CHECK, json=dict(body, fullText=False)).status_code == 403
    assert other.post(CHECK, json=body).status_code in (403, 404)
    for bad in (dict(version="wrong"), dict(base="wrong"), dict(level="bureau"), dict(model="wrong")):
        assert manager.post(CHECK, json={**body, **bad}).status_code in (403, 404, 409, 503)
    assert len(model.inputs) == 1
    model.replies = [correction("700명"), correction(refs=["D2:8"]), correction("4월 17일", "3월 17일"),
                     correction(oldRefs=["D1:12"]), correction()]
    for _ in range(4):
        assert manager.post(CHECK, json=body).status_code == 422
    preview = post(manager, CHECK, body)
    fields = dict(body, key=preview["key"], accept=["P2"])
    assert other.post(SAVE, json=fields).status_code in (403, 404)
    record(manager, board, 3, BEFORE.replace("40명", "79명"))
    assert manager.post(SAVE, json=fields).status_code == 409
    assert not view(manager, job=body["job"])["plans"][0]["current"]


def test_new_editor_head_and_old_consent_revocation_cancel_review(manager, case, bridge):
    model, board, plan = case
    body = command(manager, board)
    model.replies = [correction()]
    result = post(manager, CHECK, body)
    edit(manager, plan, bridge, "담당자가 정한 50명")
    assert manager.post(SAVE, json=dict(body, key=result["key"], accept=["P2"])).status_code == 409
    old = plan["tasks"][0]["evidence"][0]["source"]
    assert manager.put(LUNA + "/files/" + old + "/permission", json=dict(enabled=False)).is_success
    scope = view(manager, job=body["job"])
    assert scope["plans"][0]["revision"]["blocked"]
    assert manager.post(CHECK, json=command(manager, board)).status_code == 403
    assert len(model.inputs) == 2


@pytest.mark.parametrize("user_text, expected, conflict", [
    ("주민 85명", "주민 90명", True),
    ("주민 180명", "주민 90명", True),
    ("주민 90명", "주민 90명", False),
    ("참석 주민 80명 (현장 접수)", "참석 주민 90명 (현장 접수)", False),
    ("주민 85명 (추가 확인)", "주민 90명 (추가 확인)", True),
])
def test_overlapping_edits_never_construct_a_third_number(user_text, expected, conflict):
    assert revision._merge("주민 80명", user_text, "주민 90명") == (expected, conflict)


def test_date_and_venue_changed_but_another_task_is_untouched(manager, case, bridge):
    model, board, plan = case
    record(manager, board, 3, BEFORE.replace("17일", "20일").replace("민원창구", "이동창구"))
    model.replies = [json.dumps(dict(changes=[
        dict(line="P2", before=a, after=b, oldRefs=["D1:8"], refs=["D1:8"])
        for a, b in [("17일", "20일"), ("민원창구", "이동창구")]], notices=[]))]
    body = command(manager, board)
    preview = post(manager, CHECK, body)
    update, = preview["changes"]
    assert not update["conflict"]
    result = post(manager, SAVE, dict(body, key=preview["key"], accept=["P2"]))
    raw = manager.get(download(result["source"])).content
    assert result["tasks"][0]["details"] == ["3월 20일 시민 40명 대상 이동창구 합동 점검", OTHER]
    assert OTHER in "\n".join(writer.paragraphs(raw))
    assert writer.paragraphs(raw) == [s.replace("17일", "20일").replace("민원창구 합동", "이동창구 합동")
                                      for s in writer.paragraphs(manager.get(download(plan["source"])).content)]


def test_newer_submission_during_call_discards_preview(manager, case, monkeypatch):
    model, board, plan = case

    async def delayed(provider, items, check):
        record(manager, board, 3, BEFORE.replace("40명", "76명"))
        return correction()

    monkeypatch.setattr(revision.insight, "complete", delayed)
    assert manager.post(CHECK, json=command(manager, board)).status_code == 409
    old, = view(manager, job=board["id"])["plans"]
    assert old["source"] == plan["source"] and not old["current"]


def test_equal_counts_in_different_submissions_are_not_interchangeable(manager, bridge, clock, monkeypatch):
    monkeypatch.setattr(manager.web.work.state, "onedit", bridge, raising=False)
    model = manager.web.models.allowed["luna"]
    board = create(manager, names=("가람 주무관", "다온 주무관"))
    record(manager, board, 1, BEFORE)
    example = "3월 19일 안내 교육 40명 참석"
    submit(manager, board, document(project="교육", plan=example), index=1)
    model.replies = [json.dumps(dict(tasks=[
        dict(title=TITLE, details=[detail(BEFORE, "D1:8")]),
        dict(title="현장 교육", details=[detail(example, "D2:8")]),
    ], questions=[]))]
    scope = dict(job=board["id"])
    write(manager, draft(view(manager, **scope), **scope))
    submit(manager, board, document(project="교육", plan=example.replace("40명", "25명")), number=2, index=1)
    body = command(manager, board)
    trace = dict(oldRefs=["D2:8"], refs=["D2:8"])
    model.replies = [correction("25명", **trace), correction("25명", line="P4", **trace)]
    assert manager.post(CHECK, json=body).status_code == 422
    response = post(manager, CHECK, body)
    update, = response["changes"]
    assert update["id"] == "P4"
    assert [q["name"] for q in update["evidence"]] == ["현재 · 다온 주무관", "이전 · 다온 주무관"]
    result = post(manager, SAVE, dict(body, key=response["key"], accept=["P4"]))
    assert [task["details"][0] for task in result["tasks"]] == [BEFORE, example.replace("40명", "25명")]
    sent = json.loads(model.inputs[-1][0]["content"].split(revision.PROMPT)[1])
    assert set(sent["previous"]) == {"D2"} and set(sent["documents"]) == {"D1", "D2"}


def test_temporary_wording_change_does_not_erase_link_to_original_task(manager, case):
    model, board, _ = case
    record(manager, board, 3, BEFORE + " (준비사항 별도)")
    model.replies = ['{"changes":[],"notices":[]}', correction("78명")]
    body = command(manager, board)
    preview = post(manager, CHECK, body)
    unchanged = post(manager, SAVE, dict(body, key=preview["key"], accept=[]))
    assert unchanged["current"] and unchanged["source"] == body["base"]
    record(manager, board, 4, BEFORE.replace("40명", "78명"))
    changed = post(manager, CHECK, command(manager, board))
    assert "78명" in changed["changes"][0]["after"]


def prepare(manager, command):
    user = manager.headers["X-Galpi-Workspace"]
    committed = []

    def guard(db, *, prepared=False):
        if prepared:
            committed.append(True)

    result = asyncio.run(revision.preview(manager.web.work.state.store, user, revision.Preview(**command),
                                          None, guard=guard))
    assert committed == [True]
    return result


def test_scheduled_proposal_rebases_a_later_private_edit_and_rejects_stale_apply(manager, case, bridge):
    model, board, plan = case
    model.replies = [correction()]
    body = command(manager, board)
    preview = prepare(manager, body)
    raw = edit(manager, plan, bridge, "43명")
    view_after = view(manager, job=board["id"])["plans"][0]
    item = view_after["revision"]["prepared"]
    assert item["requestId"] == body["requestId"] and item["key"] == preview["key"]
    assert item["changes"][0]["conflict"] and "43명" in item["changes"][0]["before"]
    assert not preview["changes"][0]["conflict"]
    assert len(model.inputs) == 2
    payload = dict(body, key=item["key"], accept=["P2"])
    assert manager.post(SAVE, json=payload).status_code == 409
    assert manager.post(SAVE, json=dict(payload, base=view_after["source"], requestId="other")).status_code == 409
    fresh = post(manager, SAVE, dict(payload, base=view_after["source"], accept=[], keep=["P2"]))
    assert fresh["source"] == view_after["source"] and manager.get(download(fresh["source"])).content == raw
    assert len(model.inputs) == 2


def test_auto_reuses_privately_reviewed_response_and_revocation_hides_citations(manager, case):
    model, board, plan = case
    model.replies = [correction()]
    body = command(manager, board)
    manual = post(manager, CHECK, body)
    auto = prepare(manager, dict(body, requestId="scheduled"))
    assert manual["changes"] == auto["changes"] and len(model.inputs) == 2
    assert manager.post(CHECK, json=dict(body, requestId="new")).status_code == 409
    old = plan["tasks"][0]["evidence"][0]["source"]
    assert manager.put(LUNA + "/files/" + old + "/permission", json=dict(enabled=False)).is_success
    scope = view(manager, job=board["id"])["plans"][0]["revision"]
    assert scope["blocked"] and "prepared" not in scope
    assert manager.post(SAVE, json=dict(body, key=auto["key"], requestId="scheduled",
                                       accept=["P2"])).status_code == 403


@pytest.mark.parametrize("level", ["department", "bureau", "office", "agency"])
def test_late_submitter_before_original_in_roster_merges_then_corrects_new_task(
        manager, monkeypatch, clock, bridge, level):
    monkeypatch.setattr(manager.web.work.state, "onedit", bridge, raising=False)
    model = manager.web.models.allowed["luna"]
    names = ("누리국", "다온국") if level == "office" else ("누리과", "다온과")
    board = create(manager, names=names)
    scope = dict(job=board["id"], level=level)
    submit(manager, board, document(project=TITLE, plan=BEFORE), index=1)
    model.replies = [reply(detail(BEFORE, "D1:8"))]
    initial = write(manager, dict(draft(view(manager, **scope), job=board["id"]), level=level))
    raw = edit(manager, initial, bridge, "40명(직접 고친 안내)")
    extra = "3월 19일 별관 교육 30명 참석"
    submit(manager, board, document(project=TITLE, plan=BEFORE, note=extra), index=0)
    page = view(manager, **scope)
    saved = page["plans"][0]
    assert saved["revision"]["previous"] == [] and saved["changed"] == [names[0]]
    cmd = dict(scope, model=page["model"], base=saved["source"], version=page["version"],
               requestId=uuid4().hex, fullText=True)
    answer = dict(changes=[], merges=[dict(line="P2", refs=["D2:8", "D1:8"])],
                  additions=[dict(title="별관 교육", details=[detail(extra, "D1:12")])],
                  notices=[], questions=[])
    model.replies = [json.dumps(answer)]
    preview = prepare(manager, cmd)
    sent = json.loads(model.inputs[-1][0]["content"].split(revision.PROMPT)[1])
    assert sent["added"] == ["D1"] and not sent["previous"]
    assert not any(s in str(sent) for s in (*names, "직접 고친 안내"))
    assert len(preview["merged"]) == 1
    accept = [c["id"] for c in preview["changes"]]
    assert accept == (["A1"] if level == "department" else ["P2", "A1"])
    payload = dict(cmd, key=preview["key"], accept=accept)
    result = post(manager, SAVE, payload)
    assert result == post(manager, SAVE, payload)
    original, added = result["tasks"]
    assert original["mergedDetails"] == [0] and len(original["evidence"]) == 2
    assert added["evidence"][0]["name"] == names[0]
    lines = writer.paragraphs(manager.get(download(result["source"])).content)
    assert lines[-1].endswith(extra) and lines[-2].endswith("별관 교육")
    assert sum("40명(직접 고친 안내)" in text for text in lines) == 1
    if level != "department":
        assert f"({names[1]}·{names[0]})" in lines[-3] and f"({names[0]})" in lines[-1]
    assert manager.get(download(saved["source"])).content == raw
    submit(manager, board, document(project=TITLE, plan=BEFORE, note=extra.replace("참석", "참석 취소")),
           index=0, number=2)
    page = view(manager, **scope)
    cmd.update(version=page["version"], base=result["source"], requestId=uuid4().hex)
    model.replies = [correction("참석 취소", "참석", line="P4", oldRefs=["D1:12"], refs=["D1:12"])]
    followup = post(manager, CHECK, cmd)
    after = post(manager, SAVE, dict(cmd, key=followup["key"], accept=["P4"]))
    assert writer.paragraphs(manager.get(download(after["source"])).content) == [*lines[:-1], lines[-1] + " 취소"]


def test_current_plan_rejects_unrelated_addition_and_preserves_disputed_schedule_as_question(manager, case):
    model, board, plan = case
    cmd = command(manager, board)
    # Both invalid additions would turn a new draft into an unsupported promise.
    invalid = [dict(title="행사", details=[detail("3월 17일 교육 999명", "D1:8")]),
               dict(title="행사", details=[detail(OTHER, "D1:12")])]
    question = detail("합동 점검과 현장 교육의 담당자 확인", "D1:8", "D1:12")
    model.replies = [json.dumps(dict(changes=[], additions=[task], notices=[])) for task in invalid]
    model.replies.append(json.dumps(dict(changes=[], questions=[question], notices=[])))
    for _ in invalid:
        assert manager.post(CHECK, json=cmd).status_code == 422
    result = post(manager, CHECK, cmd)
    assert len(result["questions"][0]["evidence"]) == 2
    reviewed = post(manager, SAVE, dict(cmd, key=result["key"], accept=[]))
    assert reviewed["source"] == plan["source"] and reviewed["questions"] == result["questions"]


def test_edit_while_auto_call_is_running_never_sends_or_overwrites_private_text(
        manager, case, bridge, monkeypatch):
    model, board, plan = case
    body = command(manager, board)
    calls = []

    async def delayed(provider, items, check):
        calls.append(items)
        edit(manager, plan, bridge, "40명(직접 수정)")
        check()
        return correction()

    monkeypatch.setattr(revision.insight, "complete", delayed)
    prepare(manager, body)
    page = view(manager, job=board["id"])
    latest = page["plans"][0]
    assert latest["source"] != body["base"] and not latest["current"]
    proposal = latest["revision"]["prepared"]
    assert "55명(직접 수정)" in proposal["changes"][0]["after"]
    assert len(calls) == 1 and "직접 수정" not in str(calls)
    assert "40명(직접 수정)" in "\n".join(writer.paragraphs(manager.get(download(latest["source"])).content))


def test_already_merged_unchanged_receipts_do_not_invalidate_an_unrelated_correction():
    # Two unchanged offices cite the same seminar. Only the third changed a headcount.
    docs = {k: dict(source=k, name=k, lines=[OTHER, "별도 일정"], locations=[]) for k in ("D1", "D2", "D3")}
    evidence = revision._quotes(docs, ["D1:1", "D2:1"])
    task = dict(title="교육", details=[OTHER], evidence=evidence, merged=True, mergedDetails=[0])
    targets = {"P2": ["A", "B"]}
    lines = {"P2": (task, 1, "", OTHER)}
    current = {"A": {"id": "D1"}, "B": {"id": "D2"}, "C": {"id": "D3"}}
    edits = {"P4": [(0, 3, "55명", [], [])]}

    def merge(refs):
        answer = dict(merges=[dict(line="P2", refs=refs)])
        return revision._merges(answer, docs, {"D3"}, current, lines, targets, edits)

    assert merge(["D1:1", "D2:1"]) == ({}, [])
    assert set(edits) == {"P4"} and len(task["evidence"]) == 2
    with pytest.raises(ValueError):
        merge(["D1:1", "D2:2"])
    task["mergedDetails"] = []
    with pytest.raises(ValueError):
        merge(["D1:1", "D2:1"])


def test_upper_notice_clears_only_for_review_of_the_delivered_edition(manager, browsers, bridge, clock, monkeypatch):
    from tests.galpi.test_collection import JOBS
    from tests.galpi.test_weekly_handoff import TITLE as REQUEST, prepare as delivery, send
    from tests.galpi.test_weekly_organization import _tasks

    monkeypatch.setattr(manager.web.work.state, "onedit", bridge, raising=False)
    model = manager.web.models.allowed["luna"]
    board = create(manager, names=("개별 담당자",))
    record(manager, board, 1, BEFORE)
    model.replies = [reply(detail(BEFORE, "D1:8"), detail(OTHER, "D1:12"))]
    scope = dict(job=board["id"])
    plan = write(manager, draft(view(manager, **scope), **scope))
    receiver = browsers()
    register(receiver, SECOND)
    # The upper request uses a text outline, like the compiled plan. A form
    # requiring a specific input table would be held for review, not applied.
    template, _ = writer.render(bridge, None, REQUEST, "2027. 3. 15. ~ 3. 21.",
                                [dict(title="업무명", details=["추진 내용"])])
    fields = dict(requestId=uuid4().hex, title=REQUEST, deadline="2027-03-11",
                  names=json.dumps(["민원과"]), weekly=json.dumps(dict(time="16:00")))
    upper = receiver.post(JOBS, data=fields, files={"file": ("계획.hwpx", template)}).json()
    target, = upper["targets"]
    preview, request = delivery(manager, plan, target)
    assert not preview["issues"] and send(manager, request)["sent"]

    def waiting():
        item, = _tasks(receiver)["managed"]
        page = view(receiver, job=upper["id"], level="bureau")
        assert item.get("downstream", []) == page["downstream"]
        assert "개별 담당자" not in json.dumps(item, ensure_ascii=False)
        return page["downstream"]

    def keep():
        body = command(manager, board)
        model.replies = ['{"changes":[],"notices":[]}']
        change = post(manager, CHECK, body)
        return post(manager, SAVE, dict(body, key=change["key"], accept=[]))

    assert not waiting()
    record(manager, board, 2, BEFORE, note=OTHER+" (준비물 별도 통보)")
    assert waiting() == ["민원과"]
    assert keep()["source"] == plan["source"]
    assert not waiting()
    raw = manager.get(download(plan["source"])).content
    save_edition(manager, plan, files(manager)[plan["source"]], raw)
    same = view(manager, **scope)["plans"][0]
    assert same["source"] != plan["source"] and delivery(manager, same, target)[0]["same"]
    record(manager, board, 3, BEFORE, note=OTHER+" (준비물 별도 공지)")
    assert waiting() == ["민원과"]
    assert keep()["source"] == same["source"]
    assert not waiting()
    edited = edit(manager, same, bridge, "43명")
    assert not waiting()
    record(manager, board, 4, BEFORE, note=OTHER+" (참석자 별도 통보)")
    private = keep()
    assert waiting() == ["민원과"]
    assert private["source"] != plan["source"]
    received = view(receiver, job=upper["id"], level="bureau")["files"][0]
    assert receiver.get(download(received["id"])).content != edited
    _, correction_request = delivery(manager, private, target)
    assert send(manager, correction_request)["sent"]
    assert not waiting()
    applied = view(receiver, job=upper["id"], level="bureau")["files"][0]
    assert receiver.get(download(applied["id"])).content == edited
