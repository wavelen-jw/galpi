"""Opted-in personal plans discover eligible editions, then review later changes locally."""

import asyncio
import json

import pytest

from galpi import weekly_auto, weekly_plan
from galpi.onedit import weekly_plan as writer
from tests.galpi.test_accounts import LUNA, SECOND, register
from tests.galpi.test_collection import browsers, manager, site
from tests.galpi.test_weekly_auto import SCHEDULE, _action, _post, _request, _sent, _tick, at
from tests.galpi.test_weekly_department import download
from tests.galpi.test_weekly_handoff import edit
from tests.galpi.test_weekly_organization import _tasks
from tests.galpi.test_weekly_plan import PATH, answer, day, hwpx, options, space
from tests.galpi.test_weekly_plan_hwpx import bridge
from tests.galpi.test_weekly_revision import edit as review

UPDATE = PATH + "/update"
_RENDER = writer.render


def _discover(client, folder, *items, **kwargs):
    return dict(_request(client, folder, *items, **kwargs), discover=True)


def _deny(client, source):
    result = client.put(LUNA + "/files/" + source + "/permission", json=dict(enabled=False))
    assert result.is_success, result.text


def test_empty_discovery_consent_is_scoped_to_account_workspace_and_current_catalog(manager, browsers, at):
    second = browsers()
    register(second, SECOND)
    folder = space(manager)
    elsewhere = space(manager, "다른 과")
    own_other = hwpx(manager, elsewhere, "시설.hwpx", "1월 13일 부서 외부")
    foreign = hwpx(second, space(second), "시설.hwpx", "1월 13일 타 계정")
    request = _discover(manager, folder)
    for invalid in (dict(discover=False), dict(fullText=False), dict(model="different"),
                    dict(sources=[own_other]), dict(sources=[foreign])):
        assert not manager.post(SCHEDULE, json=dict(request, **invalid)).is_success
    assert not _tasks(manager)["schedules"]
    schedule = _post(manager, request)
    assert schedule["discover"] and not schedule["sources"]
    doc = hwpx(manager, folder, "시설.hwpx")
    assert manager.post(SCHEDULE, json=dict(request, expected=schedule["version"])).status_code == 409
    assert not _tasks(second)["schedules"]
    model = manager.web.models.allowed["luna"]
    model.replies = [answer()]
    _tick(manager)
    assert not model.inputs
    at()
    _tick(manager, workers=2)
    _tick(manager)
    assert len(model.inputs) == 1
    document, = _sent(model)["documents"].values()
    assert "1월 13일 점검" in document["6"]
    plan, = options(manager, folder)["plans"]
    assert plan["tasks"][0]["evidence"][0]["source"] == doc
    assert plan["scan"]["workspace"] == folder
    assert second.get(download(plan["source"])).status_code == 404


def test_independent_discovery_reservations_with_identically_named_files(manager, at):
    active, paused = space(manager, "교통"), space(manager, "문화")
    _post(manager, _discover(manager, active))
    _post(manager, _discover(manager, paused))
    one = hwpx(manager, active, "일정.hwpx", "1월 13일 점검")
    two = hwpx(manager, paused, "일정.hwpx", "1월 14일 공연")
    _action(manager, paused, "pause")
    schedules = {s["workspace"]: s for s in _tasks(manager)["schedules"]}
    assert schedules[active]["sources"] == [one] and not schedules[active]["paused"]
    assert schedules[paused]["sources"] == [two] and schedules[paused]["paused"]
    at()
    model = manager.web.models.allowed["luna"]
    model.replies = [answer()]
    _tick(manager)
    assert len(model.inputs) == 1 and len(_sent(model)["documents"]) == 1
    assert "1월 13일 점검" in _sent(model)["documents"]["D1"]["6"]
    assert len(options(manager, active)["plans"]) == 1 and not options(manager, paused)["plans"]


def test_discovery_tracks_families_and_never_revives_an_older_allowed_edition(manager, at):
    folder = space(manager)
    chosen = hwpx(manager, folder, "운영회의.hwpx", "1월 13일 기존 점검")
    excluded = hwpx(manager, folder, "참고.hwpx", "1월 13일 선택 해제")
    _post(manager, _discover(manager, folder, chosen))
    edit(manager, dict(workspace=folder, source=excluded), "1월 13일 선택 해제 후 변경")
    current, _ = edit(manager, dict(workspace=folder, source=chosen), "1월 13일 현장 점검")
    hwpx(manager, folder, "추가.hwpx", "1월 13일 추가 점검 초안")
    new = hwpx(manager, folder, "추가.hwpx", "1월 13일 추가 점검 확정")
    hwpx(manager, folder, "별도.hwpx", "1월 13일 예전 판본")
    blocked = hwpx(manager, folder, "별도.hwpx", "1월 13일 사용 중단")
    _deny(manager, blocked)
    hwpx(manager, folder, "과거 주간업무계획.hwpx", "1월 13일 과거 주간계획")
    model = manager.web.models.allowed["luna"]
    reply = json.loads(answer(refs=["D1:6", "D2:6"]))
    reply["tasks"][0]["kind"] = "ongoing"
    reply["questions"] = [dict(text="점검 구역 확인", refs=["D1:6"])]
    model.replies = [json.dumps(reply)]
    at()
    _tick(manager)
    plan, = options(manager, folder)["plans"]
    assert {q["source"] for q in plan["tasks"][0]["evidence"]} == {new, current["source"]}
    docs = _sent(model)["documents"]
    assert len(docs) == 2
    assert {d["6"].split("] ")[-1] for d in docs.values()} == {"1월 13일 현장 점검", "1월 13일 추가 점검 확정"}
    scan = plan["scan"]
    assert scan["files"] == 2 and scan["excluded"] > 0
    assert (scan["newTasks"], scan["ongoing"], scan["check"]) == (0, 1, 1)


def test_revoking_an_explicit_source_stops_the_whole_run(manager, at):
    folder = space(manager)
    chosen = hwpx(manager, folder, "운영회의.hwpx")
    _post(manager, _discover(manager, folder, chosen))
    newer, _ = edit(manager, dict(workspace=folder, source=chosen), "1월 14일 점검")
    _deny(manager, newer["source"])
    hwpx(manager, folder, "추가.hwpx")
    at()
    _tick(manager)
    assert not manager.web.models.allowed["luna"].inputs
    assert _tasks(manager)["schedules"][0]["state"] == "failed"


@pytest.mark.parametrize("roll", [False, True])
def test_late_poll_uses_old_material_with_future_dates_and_at_most_one_previous_plan(manager, at, roll):
    folder = space(manager)
    memo = hwpx(manager, folder, "연간계획.hwpx", "1월 13일 점검, 1월 20일 점검, 1월 27일 점검")
    _post(manager, dict(_discover(manager, folder, memo), usePrevious=roll))
    model = manager.web.models.allowed["luna"]
    model.replies = [answer(f"1월 {d}일 점검", ["D2:6" if roll and d > 13 else "D1:6"]) for d in (13, 20, 27)]
    for i, due in enumerate((7, 14, 21)):
        at(due, 11)
        _tick(manager)
        _tick(manager)
        assert len(model.inputs) == i + 1
        data = _sent(model, i)
        previous = bool(roll and i)
        assert data["previous"] == ("D1" if previous else "")
        assert len(data["documents"]) == 1 + previous
        assert "1월 27일 점검" in data["documents"]["D2" if previous else "D1"]["6"]
        assert len(options(manager, folder)["plans"]) == i + 1


def test_switch_to_fixed_selection_cancels_claim_even_after_its_materials_were_loaded(manager, at):
    folder = space(manager)
    note = hwpx(manager, folder, "계획.hwpx")
    saved = _post(manager, _discover(manager, folder, note))
    hwpx(manager, folder, "신규.hwpx", "1월 14일 설명회")
    at()
    store = manager.web.work.state.store
    key, = weekly_auto._pending(store)
    run = weekly_auto._claim(store, key)
    draft = run.draft(store)
    assert len(draft.sources) == 2
    _post(manager, dict(_request(manager, folder, note, expected=saved["version"]), time="08:00"))
    with pytest.raises(weekly_plan.HTTPException) as stale:
        asyncio.run(weekly_plan.generate(store, None, run.user, draft, None, scheduled=run))
    assert stale.value.status_code == 409
    model = manager.web.models.allowed["luna"]
    assert not model.inputs
    model.replies = [answer()]
    at(hour=8)
    _tick(manager)
    document, = _sent(model)["documents"].values()
    assert "1월 13일 점검" in document["6"]


@pytest.fixture
def authored(manager, at, bridge, monkeypatch):
    # The clock fixture normally substitutes a one-cell document. Restore the
    # native writer to exercise actual paragraph alignment and reviewed edits.
    monkeypatch.setattr(writer, "render", _RENDER)
    monkeypatch.setattr(manager.web.work.state, "onedit", bridge, raising=False)
    folder = space(manager)
    text = "1월 13일 주민 40명 대상 시설 점검"
    note = hwpx(manager, folder, "시설 운영회의.hwpx", text)
    _post(manager, _discover(manager, folder, note))
    model = manager.web.models.allowed["luna"]
    model.replies = [answer(text)]
    at()
    _tick(manager)
    plan, = options(manager, folder)["plans"]
    assert plan["scan"]["files"] == 1
    return folder, plan, model


def _correction():
    return json.dumps(dict(changes=[dict(line="P2", before="1월 13일", after="1월 14일", refs=["D1:6"])],
                           notices=[], additions=[]))


def _apply(folder, plan):
    return dict(workspace=folder, base=plan["source"], key=plan["update"]["key"],
                accept=[c["id"] for c in plan["update"]["changes"]], keep=[])


def test_new_notice_updates_only_one_date_without_disclosing_or_overwriting_local_edits(manager, authored, bridge, at):
    folder, first, model = authored
    original = manager.get(download(first["source"])).content
    mine = review(manager, first, bridge, "40명(별도 차량 준비)")
    at(hour=10)
    _tick(manager)
    assert len(model.inputs) == 1
    model.replies = [_correction()]
    hwpx(manager, folder, "변경 공문.hwpx", "시설 점검일 1월 14일로 변경")
    _tick(manager, workers=2)
    _tick(manager)
    assert len(model.inputs) == 2
    payload = _sent(model, 1)
    assert "별도 차량" not in json.dumps(payload, ensure_ascii=False)
    assert payload["plan"]["P2"] == first["tasks"][0]["details"][0]
    assert "1월 14일" in payload["documents"]["D1"]["6"]
    status, = _tasks(manager)["schedules"]
    assert status["update"]["state"] == "ready"
    saved, = options(manager, folder)["plans"]
    update, = saved["update"]["changes"]
    assert not update["conflict"] and update["before"].replace("1월 13일", "1월 14일") == update["after"]
    assert "별도 차량 준비" in update["after"]
    body = _apply(folder, saved)
    assert not manager.post(UPDATE, json=dict(body, accept=[])).is_success
    result = manager.post(UPDATE, json=body)
    assert result.is_success, result.text
    current = result.json()
    assert current["source"] not in (saved["source"], first["source"])
    changed = manager.get(download(current["source"])).content
    assert writer.paragraphs(changed) == [s.replace("1월 13일", "1월 14일") for s in writer.paragraphs(mine)]
    assert manager.get(download(first["source"])).content == original
    assert manager.get(download(saved["source"])).content == mine
    _tick(manager)
    assert len(model.inputs) == 2
    assert len(options(manager, folder)["plans"]) == 2


@pytest.mark.parametrize("event", ["permission", "pause", "newer"])
def test_pending_update_not_applicable_after_scope_or_evidence_change(manager, authored, browsers, event):
    folder, first, model = authored
    second = browsers()
    register(second, SECOND)
    original = manager.get(download(first["source"])).content
    model.replies = [_correction()]
    notice = hwpx(manager, folder, "변경 공문.hwpx", "점검일 1월 14일로 변경")
    _tick(manager)
    saved, = options(manager, folder)["plans"]
    body = _apply(folder, saved)
    assert not second.post(UPDATE, json=body).is_success
    if event == "permission":
        _deny(manager, notice)
    elif event == "pause":
        _action(manager, folder, "pause")
    else:
        hwpx(manager, folder, "변경 공문.hwpx", "점검일 1월 15일로 변경")
    assert not manager.post(UPDATE, json=body).is_success
    assert len(options(manager, folder)["plans"]) == 1
    assert manager.get(download(first["source"])).content == original
    assert len(model.inputs) == 2


def test_no_effect_acknowledgement_survives_repeated_checks_without_duplicate_files(manager, authored):
    folder, first, model = authored
    model.replies = [json.dumps(dict(changes=[], notices=[], additions=[]))]
    hwpx(manager, folder, "회의 결과.hwpx", "1월 5일 공사 완료")
    _tick(manager)
    saved, = options(manager, folder)["plans"]
    assert saved["update"]["changes"] == []
    result = manager.post(UPDATE, json=_apply(folder, saved))
    assert result.is_success, result.text
    assert result.json()["source"] == first["source"]
    _tick(manager)
    _tick(manager)
    current, = options(manager, folder)["plans"]
    assert not current.get("update")
    assert len(model.inputs) == 2


def test_unsupported_number_rejected_until_retry_and_same_field_edit_requires_choice(manager, authored, bridge):
    folder, first, model = authored
    mine = review(manager, first, bridge, "43명")
    hwpx(manager, folder, "정정.hwpx", "점검 대상 주민을 55명으로 변경")

    def correction(value, original="40명"):
        op = dict(line="P2", before=original, after=value, refs=["D1:6"])
        return json.dumps(dict(changes=[op], notices=[], additions=[]))

    model.replies = [correction("99명"), correction("55명")]
    _tick(manager)
    _tick(manager)
    assert len(model.inputs) == 2
    assert _tasks(manager)["schedules"][0]["update"]["state"] == "failed"
    _action(manager, folder, "retryUpdate")
    _tick(manager)
    assert len(model.inputs) == 3
    for n in (1, 2):
        assert "43명" not in json.dumps(_sent(model, n), ensure_ascii=False)
    plan, = options(manager, folder)["plans"]
    change, = plan["update"]["changes"]
    assert change["conflict"] and "43명" in change["before"] and "55명" in change["after"]
    body = _apply(folder, plan)
    assert not manager.post(UPDATE, json=dict(body, accept=[])).is_success
    keep = dict(body, accept=[], keep=[change["id"]])
    result = manager.post(UPDATE, json=keep)
    assert result.is_success, result.text
    assert manager.get(download(result.json()["source"])).content == mine
    _tick(manager)
    assert len(model.inputs) == 3
    # Keeping the author's edit must not lose the original paragraph anchor.
    hwpx(manager, folder, "최종 확정.hwpx", "점검 대상 주민을 62명으로 최종 변경")
    model.replies = [correction("62명", "55명")]
    _tick(manager)
    again, = options(manager, folder)["plans"]
    latest, = again["update"]["changes"]
    assert latest["conflict"] and "43명" in latest["before"] and "62명" in latest["after"]


def test_merging_a_selected_history_with_an_excluded_file_freezes_dispatch(manager, at):
    from tests.galpi import test_editions as versions

    folder = space(manager)
    chosen = hwpx(manager, folder, "점검.hwpx")
    excluded = hwpx(manager, folder, "별첨.hwpx", "1월 13일 다른 점검")
    _post(manager, _discover(manager, folder, chosen))
    items = versions.files(manager)
    assert versions.edit(manager, items[chosen], "merge", items[excluded]).is_success
    at()
    _tick(manager)
    assert not manager.web.models.allowed["luna"].inputs
    assert _tasks(manager)["schedules"][0]["state"] == "failed"


def test_after_draft_new_work_keeps_reviewed_doc_and_can_be_updated_later(manager, authored, bridge):
    folder, first, model = authored
    mine = review(manager, first, bridge, "40명(담당자 메모)")
    hwpx(manager, folder, "저수지.hwpx", "1월 15일 저수지 현장 확인")
    added = dict(title="저수지 안전", details=["1월 15일 저수지 현장 확인"], refs=["D1:6"], kind="new")
    model.replies = [json.dumps(dict(changes=[], notices=[], additions=[added]))]
    _tick(manager, workers=2)
    assert len(model.inputs) == 2
    current, = options(manager, folder)["plans"]
    body = _apply(folder, current)
    assert not manager.post(UPDATE, json=dict(body, key="")).is_success
    result = manager.post(UPDATE, json=body)
    assert result.is_success, result.text
    revised = result.json()
    assert revised["scan"]["files"] == 2
    existing = writer.paragraphs(mine)
    new = writer.paragraphs(manager.get(download(revised["source"])).content)
    assert existing == new[:-2] and "저수지" in new[-2] and "1월 15일" in new[-1]
    hwpx(manager, folder, "저수지 변경.hwpx", "1월 16일 저수지 현장 확인")
    model.replies = [json.dumps(dict(changes=[
        dict(line="P4", before="1월 15일", after="1월 16일", refs=["D1:6"])
    ], notices=[], additions=[]))]
    _tick(manager)
    again = options(manager, folder)["plans"][0]
    assert "담당자 메모" not in json.dumps(_sent(model, 2), ensure_ascii=False)
    result = manager.post(UPDATE, json=_apply(folder, again))
    assert result.is_success, result.text
    latest = writer.paragraphs(manager.get(download(result.json()["source"])).content)
    assert latest[:-1] == new[:-1] and latest[-1] == new[-1].replace("15일", "16일")
