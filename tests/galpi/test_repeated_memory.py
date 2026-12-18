"""Real account/turn transactions, deterministic providers, no production data."""
import pytest

from galpi import recurrence
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, login, register
from tests.galpi.test_application import result
from tests.galpi.test_personal import change
from tests.galpi.test_website import LUNA, SOLAR, _thread, site


def saved(c):
    response = c.get(LUNA+"/memories")
    assert response.is_success
    return response.json()


STYLE = "문장 끝은 명사형으로 써 줘."


def test_literal_receipt_without_call_reuses_both_devices_but_not_other_accounts(browsers,site):
    a,b,other = browsers(),browsers(),browsers()
    login(b,register(a))
    register(other,SECOND)
    luna,solar = site.models
    tid = say(a,_thread(a,SOLAR),"solar","사과는 여덟 상자야. "+STYLE)
    assert not saved(a)
    say(other,_thread(other,LUNA),"luna",STYLE)
    assert not saved(other)
    path = _thread(b,LUNA)
    last = say(b,path,"luna","채용 공고를 손봐 줘. 문장 끝은 명사형으로 작성해 주세요.")
    m, = saved(a)
    assert m["body"] == "문장 끝은 명사형으로 작성해 주세요."
    assert m["scope"] == "global" and m["kind"] == "preference"
    assert m["source"] == last and m["basis"] == [tid] and saved(b) == [m]
    assert len(solar.inputs)==1 and len(luna.inputs)==2
    receipt = b.get(path).json()["turns"][-1]["receipts"][-1]
    assert receipt["memoryActions"] == ["save"]
    for turn in [tid,last]:
        assert a.get(SOLAR+"/turns/"+turn+"/origin").is_success
        assert other.get(LUNA+"/turns/"+turn+"/origin").status_code == 404
    say(a,_thread(a,SOLAR),"solar","강좌를 짧게 소개해 줘")
    assert m["body"] in str(solar.inputs[-1]) and "여덟 상자" not in str(solar.inputs[-1])
    say(a,_thread(a,SOLAR),"solar","이번 한 번만 평서문으로 써 줘.")
    assert saved(a)==[m]
    assert a.delete(SOLAR+"/memories/"+m["id"]).is_success
    say(b,_thread(b,LUNA),"luna",STYLE)
    assert saved(b)==[] and m["body"] not in str(luna.inputs[-1])


def test_cross_thread_edits_only_store_convention_and_no_duplicate(browsers,site):
    c=browsers()
    register(c)
    owners=[]
    for i,edit in enumerate(("길이 표기는 cm 단위로 고쳐 줘.", "길이는 cm 단위로 통일해 줘.", "길이는 cm 단위로 맞춰 줘.")):
        path=_thread(c,LUNA)
        say(c,path,"luna",f"자재 {i+20}의 너비는 {i+3}m야. 한 줄로 적어 줘.")
        owners.append(say(c,path,"luna",edit))
        if not i:
            assert saved(c)==[]
    m,=saved(c)
    assert m["body"]=="길이는 cm 단위로 통일해 줘." and m["source"]==owners[1] and owners[0] in m["basis"]
    assert c.delete(SOLAR+"/memories/"+m["id"]).is_success
    say(c,_thread(c,LUNA),"luna","길이는 cm 단위로 적어 줘.")
    assert not saved(c)


def test_repeated_style_in_current_thread_or_sibling_is_not_a_global_default(browsers,site):
    c=browsers()
    register(c)
    path=_thread(c,SOLAR)
    say(c,path,"solar","회의 기록을 정리해 줘")
    edit=say(c,path,"solar",STYLE)
    fork=c.post(path+"/branch",json={"before":edit,"explicit":True}).json()["id"]
    say(c,SOLAR+"/chats/"+fork,"solar",STYLE)
    assert saved(c)==[]
    say(c,path,"solar",STYLE)
    assert all(m["scope"]=="" for m in saved(c))
    say(c,_thread(c,LUNA),"luna","반가운 손님에게 줄 카드를 써 줘")
    assert not any(m['id'] in str(site.models[0].inputs[-1]) for m in saved(c))


def test_workspace_is_preserved(browsers,site):
    c=browsers()
    register(c)
    for area in ["운영","홍보"]:
        say(c,_thread(c,SOLAR),"solar",STYLE,workspace=area)
    assert not saved(c)
    say(c,_thread(c,SOLAR),"solar",STYLE,workspace="운영")
    m,=saved(c)
    assert (m["scope"],m["kind"])==("운영","method")
    say(c,_thread(c,LUNA),"luna","메뉴를 소개해 줘",workspace="홍보")
    assert m["body"] not in str(site.models[0].inputs[-1])


@pytest.mark.parametrize("switch",["/account/auto-memory","/personalize"])
def test_no_retroactive_learning_from_opted_out_turns(browsers,site,switch):
    c=browsers()
    register(c)
    assert c.put(SOLAR+switch,json={"enabled":False}).is_success
    say(c,_thread(c,LUNA),"luna",STYLE)
    say(c,_thread(c,LUNA),"luna",STYLE)
    assert saved(c)==[]
    assert c.put(SOLAR+switch,json={"enabled":True}).is_success
    say(c,_thread(c,SOLAR),"solar",STYLE)
    assert saved(c)==[]
    say(c,_thread(c,LUNA),"luna",STYLE)
    assert len(saved(c))==1


def test_cannot_reanimate_deactivated_or_unavailable_basis(browsers,site):
    c=browsers()
    register(c)
    for _ in range(2):
        say(c,_thread(c,SOLAR),"solar",STYLE)
    m,=saved(c)
    assert c.put(LUNA+"/memories/"+m["id"],json={
        "body":m["body"],"kind":m["kind"],"scope":m["scope"],"active":False,"confirmed":True}).is_success
    for _ in range(2):
        say(c,_thread(c,SOLAR),"solar",STYLE)
    assert len(saved(c))==1 and not saved(c)[0]["active"]


def test_deleting_first_chat_removes_the_unsubstantiated_default(browsers,site):
    c=browsers()
    register(c)
    first=_thread(c,LUNA)
    say(c,first,"luna",STYLE)
    say(c,_thread(c,LUNA),"luna",STYLE)
    assert len(saved(c))==1
    assert c.delete(first).is_success
    assert not saved(c)


def test_failed_or_one_off_requests_and_assistant_drafts_are_not_evidence(browsers,site):
    c=browsers()
    register(c)
    luna,solar=site.models
    solar.replies=[STYLE]
    say(c,_thread(c,SOLAR),"solar","아래처럼 작성할까?")
    for x in ["오늘만 ", "이 문서에서만 ", "저장하지 마. ", "이번 보고서에 한해 "]:
        say(c,_thread(c,LUNA),"luna",x+STYLE)
    assert saved(c)==[]
    say(c,_thread(c,LUNA),"luna",STYLE)
    assert saved(c)==[]
    luna.replies=[change(STYLE,"save",kind="preference_all_work"),"끝"]
    say(c,_thread(c,LUNA),"luna","이번 작업에만 "+STYLE)
    assert result(luna,"m")["error"]=="temporary_instruction" and saved(c)==[]


@pytest.mark.parametrize("s",[
    "합계를 알려 줘.", "초등학생 대상 공고문을 다시 써 줘.", "이번 한 번만 첫 줄에 ‘비공개’라고 적어 줘.",
    "여기서만 개조식으로 써 줘.", "이것만 문장 끝을 명사형으로 써 줘.", "이거에만 말투를 존댓말로 고쳐 줘.",
    "가격과 단위를 알려 줘.", "제목을 추천해 줘.", "답변 예시: 문장은 명사형으로 써 줘.",
    "글자 크기가 몇 포인트야?", "> 줄간격은 150%로 통일해 줘.", "이 보고서의 날짜 형식은 연월일 순으로 바꿔 줘.",
    "지금만 개조식으로 써 줘.", "이번 메일에만 명사형으로 써 줘.", "기간은 한 달 단위로 조회해 줘.",
    "기억하지 말아 줘. 문장을 명사형으로 써 줘.", "오늘은 표 제목을 작성해 줘.",
])
def test_never_turn_repeated_tasks_or_examples_into_defaults(s):
    assert not list(recurrence.instructions(s))


def test_once_does_not_overwrite_recurrence_even_if_a_model_requests_an_update(browsers,site):
    c=browsers()
    register(c)
    luna,solar=site.models
    for model,prefix in [("solar",SOLAR),("luna",LUNA)]:
        say(c,_thread(c,prefix),model,STYLE)
    m,=saved(c)
    other="문장 끝은 존댓말로 써 줘."
    for prefix in ("여기서만 ", "이것만 "):
        luna.replies=[change(other,"update",m["id"],"preference_all_work"),"예외 적용"]
        say(c,_thread(c,LUNA),"luna",prefix+other)
        assert result(luna,"m")["error"]=="temporary_instruction" and saved(c)==[m]
    say(c,_thread(c,SOLAR),"solar","다음 행사 안내를 작성해 줘.")
    assert STYLE in str(solar.inputs[-1]) and other not in str(solar.inputs[-1])


def test_today_is_not_an_always_qualifier():
    assert not recurrence.stated("오늘 회의 결과는 개조식으로 정리해 줘.")
    assert recurrence.stated("회의 결과는 늘 개조식으로 정리해 줘.")


@pytest.mark.parametrize("reverse", [False, True])
def test_one_request_can_supply_an_omitted_style_label(browsers,site,reverse):
    c=browsers()
    register(c)
    pair=["통화 표기는 원화로 고쳐 줘.", "통화는 원화로 통일해 줘."]
    if reverse:
        pair.reverse()
    source=say(c,_thread(c,LUNA),"luna",pair[0])
    say(c,_thread(c,SOLAR),"solar","통화는 달러로 통일해 줘.")
    assert not saved(c)
    say(c,_thread(c,SOLAR),"solar",pair[1])
    m,=saved(c)
    assert m["body"] == pair[1] and m["basis"] == [source]


def test_matching_task_without_a_format_requirement_does_not_count(browsers,site):
    c=browsers()
    register(c)
    for model,base in [("luna",LUNA),("solar",SOLAR)]:
        say(c,_thread(c,base),model,"축하 편지로 써 줘.")
    assert not saved(c)


@pytest.mark.parametrize("a,b",[
    ("제목은 ‘취소’로 시작해 줘.", "제목은 ‘확정’으로 시작해 줘."),
    ("기한은 주 단위로 써 줘.", "시간은 초 단위로 써 줘."),
    ("목록은 개조식으로 써 줘.", "목록은 개조식으로 쓰지 마."),
    ("단위는 mg으로 통일해 줘.", "단위는 Mg으로 통일해 줘."),
    ("글자 크기를 15pt로 고쳐 줘.", "글자 크기를 16pt로 고쳐 줘."),
    ("제목은 [ ]로 시작해 줘.", "제목은 ( )로 시작해 줘.")
])
def test_comparison_preserves_symbols_values_and_polarity(a,b):
    assert recurrence.key(a)!=recurrence.key(b)


def test_no_unilateral_first_save_and_no_misleading_proof(browsers,site):
    c=browsers()
    register(c)
    one,two=site.models
    one.replies=[change(STYLE,kind="preference_all_work"),"답변"]
    say(c,_thread(c,LUNA),"luna",STYLE)
    assert result(one,"m")["error"]=="earlier_user_statement_required" and not saved(c)
    other="문장 끝은 존댓말로 써 줘."
    two.replies=[change(other,"repeat","S1","preference_all_work"),"답변"]
    say(c,_thread(c,SOLAR),"solar",other)
    assert result(two,"m")["error"]=="earlier_user_statement_required" and not saved(c)


def test_stated_convention_does_not_require_second_declaration(browsers,site):
    c=browsers()
    register(c)
    s="저는 회의록에서 숫자를 소수점 둘째 자리까지 적는 방식을 선호합니다."
    say(c,_thread(c,LUNA),"luna",s+" 안건은 원가 산정이야.")
    m,=saved(c)
    assert m["body"]==s and not m["basis"]


def test_withdraw_partial_format_echo_without_losing_same_chat_work(browsers,site):
    c=browsers()
    register(c)
    user="메일 제목은 [공유용]으로 시작해 줘."
    for f in ["정원","공원"]:
        say(c,_thread(c,LUNA),"luna",f+" 행사 자료를 보낼 거야. "+user)
    m,=saved(c)
    luna,solar=site.models
    path=_thread(c,SOLAR)
    solar.replies=["제목은 [공유용] 팀 모임\n산책은 4월 9일입니다."]
    tid=say(c,path,"solar","팀 모임 산책을 소개해 줘")
    assert m["body"] in str(solar.inputs[-1])
    assert c.delete(LUNA+"/memories/"+m["id"]).is_success
    say(c,path,"luna","시간을 오전 10시로 해 줘")
    payload=str(luna.inputs[-1])
    assert "4월 9일" in payload and "팀 모임" in payload and "[공유용]" not in payload
    say(c,_thread(c,SOLAR),"solar","다른 팀과 모임을 논의할 메일을 써 줘")
    assert "[공유용]" not in str(solar.inputs[-1]) and not saved(c)
    assert "[공유용]" in c.get(SOLAR+"/turns/"+tid).json()["answer"]


def test_bare_format_needs_independent_evidence_even_with_named_work(browsers,site):
    c=browsers()
    register(c)
    thread=_thread(c,LUNA)
    say(c,thread,"luna",STYLE,workspace="설계")
    say(c,thread,"luna",STYLE,workspace="설계")
    assert not saved(c)


def test_cancel_before_commit_and_switch_during_generation(browsers,site,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import asyncio
    started,resume=Event(),Event()
    c,other=browsers(),browsers()
    login(other,register(c))
    say(c,_thread(c,LUNA),"luna",STYLE)
    model=site.models[1]
    saved_stream=model.stream

    async def paused(*args):
        started.set()
        while not resume.is_set():
            await asyncio.sleep(.01)
        async for event in saved_stream(*args):
            yield event
    monkeypatch.setattr(model,"stream",paused)
    path=_thread(c,SOLAR)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(c.post,path+"/send",json=dict(text=STYLE,model="solar",approve=True,auto_tools=True,use_attached=True))
        try:
            assert started.wait(8)
            assert other.put(LUNA+"/account/auto-memory",json={"enabled":False}).is_success
        finally:
            resume.set()
        assert "cancelled" in future.result(timeout=8).text
    assert saved(c)==[]


def test_one_off_directive_not_replayed_as_new_example_but_still_readable(browsers,site):
    c=browsers()
    register(c)
    luna,solar=site.models
    p=_thread(c,LUNA)
    luna.replies=["[특별] 폭우에 따른 강당 휴관"]
    t=say(c,p,"luna","강당 이용자에게 보낼 휴관 공지를 써 줘. 이번 공지에만 [특별]을 붙여 줘.")
    say(c,_thread(c,SOLAR),"solar","강당 이용자에게 보낼 정기 청소 공지를 써 줘.")
    assert "[특별]" not in str(solar.inputs[-1]) and not saved(c)
    say(c,p,"luna","위 안내문을 세 줄로 다듬어 줘.")
    assert "[특별]" in str(luna.inputs[-1])
    say(c,_thread(c,SOLAR),"solar","지난번 강당 휴관 공지의 실제 표현을 알려 줘.")
    assert "[특별]" in str(solar.inputs[-1]) and "original_request_only" in str(solar.inputs[-1])
    assert c.get(SOLAR+"/turns/"+t+"/origin").is_success


def test_temporary_pair_is_not_pulled_in_by_real_later_work(browsers,site):
    c=browsers()
    register(c)
    path=_thread(c,LUNA)
    luna,solar=site.models
    luna.replies=["안내장 [별도발송]","여름 잔디 정비는 8월 10일"]
    # The exception is outside the short search preview.
    say(c,path,"luna","공원계획 자료 정리. "+("확인된 자료. "*48)+"이번만 [별도발송] 표기를 넣어 줘.")
    say(c,path,"luna","공원계획에 여름 잔디 정비는 8월 10일로 반영해 줘.")
    say(c,_thread(c,SOLAR),"solar","공원계획 여름 잔디 정비 일정을 정리해 줘.")
    assert "8월 10일" in str(solar.inputs[-1]) and "[별도발송]" not in str(solar.inputs[-1])
