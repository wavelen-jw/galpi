"""Single statements and recurring habits have different evidence requirements."""
import json

import pytest

from galpi.backend.store import dump
from galpi import daily_review as review
from tests.galpi.test_account_continuity import references, say
from tests.galpi.test_accounts import browsers, login, register
from tests.galpi.test_daily import enable, last, run, saved
from tests.galpi.test_personal import change
from tests.galpi.test_website import LUNA, SOLAR, _thread, site


def proposal(kind, text, source="U1", merge=None):
    return dict(kind=kind, body=text, evidence=[dict(id=source, quote=text)], merge=merge or [])


def test_own_role_background_and_status_from_user_only(browsers, site):
    c, phone = browsers(), browsers()
    login(phone, register(c))
    enable(c)
    luna, solar = site.models
    role = "나는 별길센터의 이동지원 사업을 담당하고 있어."
    background = "별길센터의 사업 목적은 외곽 거주자의 이동권 보장이야."
    status = "별길센터 이동지원은 지금 내부 실증 단계야."
    luna.replies = ["모델이 추정한 사용자 직무는 교육담당자"]
    origin = say(c, _thread(c), "luna", " ".join([role, background, status]))
    solar.replies = [dump(dict(items=[proposal("role", role), proposal("background", background),
                                       proposal("progress", status)]))]
    assert run(c) == 1 and last(c)["added"] == 3
    assert "교육담당자" not in str(solar.inputs[-1])
    items = saved(phone)
    assert {m["kind"] for m in items} == {"role", "background", "progress"}
    assert all(m["source"] == origin and m["matchingWork"] for m in items)
    say(phone, _thread(phone, SOLAR), "solar", "별길센터 후속 업무를 도와줘")
    assert all(x in str(references(solar)) for x in (role, background, status))
    say(phone, _thread(phone, SOLAR), "solar", "일식은 어떤 원리로 일어날까?")
    assert not any(x in str(references(solar)) for x in (role, background, status))
    key = next(m["id"] for m in items if m["kind"] == "progress")
    assert phone.delete(SOLAR+"/memories/"+key).is_success
    assert {m["body"] for m in saved(c)} == {role, background}
    say(phone, _thread(phone, SOLAR), "solar", "별길센터 후속 업무를 도와줘")
    assert status not in str(references(solar)) and role in str(references(solar))


def test_progress_update_preserves_bases_and_user_edit_wins(browsers, site):
    c = browsers()
    register(c)
    enable(c)
    luna, solar = site.models
    phase = "청옥길 산책로는 토지 협의를 진행 중이야."
    change_to = "청옥길 산책로는 토지 협의를 완료했고 지금은 설계 단계야."
    first = say(c, _thread(c), "luna", phase)
    solar.replies = [dump(dict(items=[proposal("progress", phase)]))]
    assert run(c) == 1 and last(c)["added"] == 1
    second = say(c, _thread(c), "luna", change_to)
    solar.replies = [dump(dict(items=[proposal("progress", change_to, merge=["M1"])]))]
    assert run(c, 2) == 1 and last(c)["merged"] == 1
    assert json.loads(solar.inputs[-1][0]["content"].splitlines()[-1])["memories"][0]["body"] == phase
    item, = saved(c)
    assert item["body"] == change_to and item["source"] == second and item["basis"] == [first]
    say(c, _thread(c), "luna", "청옥길 산책로의 진행 상황이 어때?")
    assert change_to in str(references(luna))
    updated = "청옥길 산책로는 착공 단계"
    result = c.put(SOLAR + "/memories/" + item["id"], json=dict(
        body=updated, scope="global", kind="progress", confirmed=True))
    assert result.is_success
    m, = saved(c)
    assert m["body"] == updated and not m["basis"] and m["matchingWork"] and not m.get("dailyModel")
    say(c, _thread(c), "luna", "청옥길 산책로의 현재 진행 상황을 알려줘")
    assert updated in str(references(luna)) and change_to not in str(references(luna))
    assert c.delete(SOLAR + "/memories/" + m["id"]).is_success
    say(c, _thread(c), "luna", "청옥길 산책로의 현재 진행 상황을 알려줘")
    assert updated not in str(references(luna))


def test_update_without_subject_uses_precise_earlier_origin(browsers, site):
    from tests.galpi.test_linked_work import work
    c = browsers()
    register(c)
    enable(c)
    luna, solar = site.models
    phase = "해오름 순환차량 실증은 현재 장비 설치 단계야."
    old = say(c, _thread(c), "luna", phase)
    solar.replies = [dump(dict(items=[proposal("progress", phase)]))]
    assert run(c) == 1 and last(c)["added"] == 1
    status = "장비 설치는 완료했고 현재는 운행 시험 중이야."
    say(c, _thread(c), "luna", status)
    solar.replies = [dump(dict(items=[proposal("progress", status, merge=["M1"])]))]
    assert run(c, 2) == 1 and last(c)["merged"] == 1
    m, = saved(c)
    say(c, _thread(c), "luna", "해오름 순환차량 실증의 다음 일정을 정리해 줘")
    entries = work(luna)
    assert any(r.get("text")==status and r.get("record")==m["id"] for r in entries)
    assert any(r.get("turn")==old and r.get("superseded_record_by")==m["id"] for r in entries)


def test_decision_has_an_origin_and_chain_not_an_assistant_approval(browsers, site):
    c = browsers()
    register(c)
    enable(c)
    luna, solar = site.models
    old = "노을길은 소음 문제 때문에 야간 운영을 제외하기로 결정했어."
    new = "노을길은 방음벽 설치가 끝나서 야간 운영을 다시 채택했어."
    say(c, _thread(c), "luna", old)
    solar.replies = [dump(dict(items=[proposal("exclude", old)]))]
    assert run(c) == 1 and last(c)["added"] == 1
    original, = saved(c)
    assert original["quote"] == old and original["action"] == "exclude"
    say(c, _thread(c), "luna", new)
    solar.replies = [dump(dict(items=[proposal("adopt", new, source="U2", merge=["M1"])]))]
    assert run(c, 2) == 1 and last(c)["merged"] == 1
    active, prior = saved(c)
    assert not prior["active"] and active["previous"] == prior["id"]
    assert active["action"] == "restore" and active["side"] == "question" and active["quote"] == new
    say(c, _thread(c), "luna", "지난번 노을길 운영 방안을 알려줘")
    assert new in str(references(luna))
    assert c.post(SOLAR+"/decisions/"+active["id"]+"/withdraw").is_success
    say(c, _thread(c), "luna", "지난번 노을길 운영 방안을 알려줘")
    assert all(quote not in str(references(luna)) for quote in (old, new))


@pytest.mark.parametrize("kind,body", [
    ("role", "나는 운영 부서 담당자야?"), ("adopt", "야간 운영 채택 여부는 검토 중이야."),
    ("progress", "한 번만 이 일정으로 계획을 작성해 줘."), ("exclude", "대안은 채택했어."),
    ("adopt", "이번에만 운영 지침을 채택했어."), ("role", "메일에 별도 문구를 적어줘."),
    ("progress", "이번 한 번만 이전에 완료한 내용을 써줘."),
])
def test_no_single_claim_without_actual_statement(kind, body):
    packet = review.Packet({"U1": review.Statement("T1", "a", body, True, "today")}, {})
    assert not review.validated(packet, review.Proposal(**proposal(kind, body)))


def test_memory_tool_cannot_turn_a_question_or_example_into_a_decision(browsers, site):
    from tests.galpi.test_application import result
    c = browsers()
    register(c)
    luna, _ = site.models
    for text, quote, kind in [
        ("회의 일정을 금요일로 확정할까?", "회의 일정을 금요일로 확정", "adopt"),
        ("예시: 나는 운영팀을 담당하고 있어.", "나는 운영팀을 담당하고 있어.", "role"),
        ("주말 운영을 제외할지는 검토 중이야.", "주말 운영을 제외", "exclude"),
        ("행사 준비가 완료됐다는 가정하에 정리해줘", "행사 준비가 완료", "progress"),
    ]:
        luna.replies = [change(quote,kind=kind), "아직 결정되지 않았어."]
        say(c, _thread(c), "luna", text)
        assert "error" in result(luna, "m") and not saved(c)


def test_repeated_qualified_method_not_sprayed_across_account(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    rule = "장비점검표에서는 날짜 형식을 연월일로 맞춰 줘."
    say(c, _thread(c), "luna", rule)
    assert not saved(c)
    say(c, _thread(c, SOLAR), "solar", rule)
    item, = saved(c)
    assert item["kind"] == "work_method" and item["matchingWork"]
    say(c, _thread(c), "luna", "시집을 추천해줘")
    assert rule not in str(luna.inputs[-1])
    say(c, _thread(c), "luna", "장비점검표 작성 부탁해")
    assert rule in str(luna.inputs[-1]) and "matching_work_only" in str(luna.inputs[-1])
    say(c, _thread(c), "luna", "회의록 날짜 형식을 확인해 줘")
    assert rule not in str(references(luna))


def test_explicit_responsibility_switch_and_turn_off(browsers, site):
    c = browsers()
    register(c)
    luna, solar = site.models
    text = "내가 담당하는 일은 야외도서관 운영이야"
    luna.replies = [change(text, kind="role"), "알겠습니다"]
    say(c, _thread(c), "luna", text)
    m, = saved(c)
    assert m["kind"] == "role" and m["matchingWork"]
    say(c, _thread(c, SOLAR), "solar", "야외도서관 운영 업무를 다시 정리해줘")
    assert text in str(references(solar))
    enable(c, enabled=False)
    assert not run(c)
    assert c.put(LUNA+"/personalize", json=dict(enabled=False)).is_success
    say(c, _thread(c, SOLAR), "solar", "지난번 야외도서관 운영 업무를 다시 정리해줘")
    assert text not in str(solar.inputs[-1])


def test_separate_status_from_one_time_format_but_never_ignore_opt_out(browsers, site):
    c = browsers()
    register(c)
    enable(c)
    luna, solar = site.models
    statement = "이동 책방은 현재 실증을 완료했고 정식 운영 단계야."
    once = "이번에만 답변은 한 줄로 써줘."
    say(c, _thread(c), "luna", statement+" "+once)
    solar.replies = [dump(dict(items=[proposal("progress", statement)]))]
    assert run(c) == 1 and last(c)["added"] == 1
    assert statement in str(solar.inputs[-1]) and once not in str(solar.inputs[-1])
    m, = saved(c)
    assert m["body"] == statement
    say(c, _thread(c), "luna", "이동 책방 후속 계획을 작성해 줘.")
    assert statement in str(references(luna)) and once not in str(references(luna))
    for message in ("야간 운행을 채택했어. 기억하지 마.", "이번에만 이 사업을 담당하고 있어.",
                    "나는 개발 업무를 담당하고 있어. 해당 내용은 이번 대화에서만 참고해.",
                    "시범운영을 확정했어. 이번에만 답변은 한 줄로 써줘. 저장하지 마."):
        assert not review.eligible(message)


def test_owner_correction_is_distinct_from_original_and_checks_version(browsers, site):
    from tests.galpi.test_accounts import SECOND
    from tests.galpi.test_application import action, result
    from tests.galpi.test_linked_work import decide, work

    pc, phone, other = browsers(), browsers(), browsers()
    login(phone, register(pc))
    register(other, SECOND)
    luna, solar = site.models
    quote = "파도마을 강좌는 10월에 개강"
    path = _thread(pc, SOLAR)
    solar.replies = [quote]
    t = say(pc, path, "solar", "파도마을 강좌 운영계획 초안")
    original = decide(pc, SOLAR, path, t, quote)
    amend = dict(action="adopt", quote="파도마을 강좌는 11월로 변경", reason="강사 일정")
    address = LUNA+"/decisions/"+original
    assert other.put(address, json=amend).status_code == 404
    assert phone.put(address, json={**amend,"quote":" "}).status_code == 422
    assert phone.put(address, json={**amend,"source":t}).status_code == 422
    res = phone.put(address, json=amend)
    assert res.is_success
    current = res.json()["id"]
    assert current != original and pc.put(address, json=amend).status_code == 409
    assert pc.get(path).json()["turns"][0]["answer"] == quote
    assert phone.put(address.replace(original,current), json=amend).json()["id"] == current
    amended = pc.put(SOLAR+"/decisions/"+current, json=dict(
        action="exclude", quote="파도마을 강좌는 올해 열지 않음", reason="시설 공사")).json()["id"]
    luna.replies = [action("related","previous",source=amended), "확인"]
    say(pc, _thread(pc), "luna", "지난번 파도마을 강좌 일정 정리해 줘")
    assert "시설 공사" in str(work(luna)) and "manual" in str(work(luna))
    assert "강사 일정" in str(result(luna,"previous"))
    assert phone.delete(LUNA+"/decisions/"+amended).is_success and not saved(pc)
    say(phone, _thread(phone), "luna", "지난번 파도마을 강좌 일정 정리해 줘")
    assert "시설 공사" not in str(luna.inputs[-1]) and quote not in str(luna.inputs[-1])
