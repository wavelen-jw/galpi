"""Luna's first menu and follow-up access on isolated member accounts."""
import json

import pytest

from galpi.backend.request_models import DirectSend, input_limit
from galpi.writing.stages import local_edit
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_policy_stages import selected
from tests.galpi.test_website import site, LUNA, _thread, _menus


@pytest.mark.parametrize("text", ["붙임만 사용해.", "첨부만 사용해.", "이번 자료만 보고 답해.",
                                  "이 질문만 보고 답해.", "붙임 문서만 검토해 줘."])
def test_restriction_is_on_the_request(text):
    assert input_limit(DirectSend(text=text)).mode == "current"
    assert input_limit(DirectSend(text="요약해 줘.\n## 원문\n" + text)) is None


def test_limits_do_not_consume_negative_or_embedded_instructions():
    for text in ("이번 자료만 보고하지 말고 이전 파일도 봐.", "붙임만이 아니라 원문도 읽어줘."):
        assert input_limit(DirectSend(text=text)) is None
    assert not local_edit("보고서로 재작성해.\n## 참고\n○ 제목만 수정해")
    assert local_edit("제목만 수정해.\n## 원문\n○ 전체를 다시 작성해")


@pytest.fixture
def collection(browsers, site):
    c = browsers()
    register(c)
    model = site.models[0]
    sid = upload(c, LUNA, "재고표\n쿠폰 20개\n원본코드 A23973", "stock.txt")
    path = _thread(c)
    model.replies = ["확인"]
    say(c, path, "luna", "보관용", files=[sid], writing_mode="off")
    return c, model, sid, path, _menus(model)


@pytest.mark.parametrize("mode", ["auto", "off", "direct"])
def test_lookup_with_no_recall_cue(collection, mode):
    c, model, sid, _, menus = collection
    model.replies = [action("search", "s", query="원본코드"),
                     action("read", "r", source=sid, start=1, count=3), "원고"]
    opts = dict(writing_mode=mode)
    if mode == "direct":
        opts = dict(onedit=selected())
        model.replies.append("## 보고서\n\n○ 원본코드 A23973 확인")
    say(c, _thread(c), "luna", "재고표의 쿠폰 코드는?", **opts)
    # The stock lookup has no matching registered writing method.
    assert set(menus[0]) == {"search", "request_tools"}
    assert "A23973" not in str(model.inputs[1]) and "stock.txt" not in str(model.inputs[1])
    # A direct report ends in a tool-free formatting pass. Inspect the last
    # author packet, where operation IDs still accompany the originals.
    outputs = {v["call_id"]: json.loads(v["output"]) for v in model.inputs[3]
               if v.get("type") == "function_call_output"}
    assert all("A23973" in str(outputs[k]) for k in ("s", "r"))
    assert {"read","search_in","related"} <= set(menus[1])
    if mode == "direct":
        assert len(menus) == 4 and not menus[-1]


def test_restrictions_and_retry(collection):
    c, model, sid, path, menus = collection
    doc = upload(c, LUNA, "운항 50회", "new.txt")
    model.replies = [action("search", "s", query="원본코드"), action("read","r",source=sid,start=1,count=2), "50회"]
    say(c, path, "luna", "붙임만 사용해.", writing_mode="auto", files=[doc])
    assert "A23973" not in str(model.inputs[1:]) and "운항 50회" in str(model.inputs[-1])
    assert result(model,"s")["error"] and result(model,"r")["error"]
    assert menus and all(set(m) == {"read"} for m in menus), menus
    path = _thread(c)
    model.replies = ["응답", "재시도"]
    q = "지난 대화에서 재고표를 찾아줘"
    tid = say(c, path, "luna", q, writing_mode="off", conversation_only=True)
    say(c, path, "luna", q, writing_mode="off", retry_of=tid)
    assert menus[-2:] == [[], []]
    for turn in c.get(path).json()["turns"]:
        assert any(r.get("sourceLimit")=="conversation" for r in turn["receipts"])


def test_deferred_branch_file_can_be_reopened(collection):
    c, model, sid, path, menus = collection
    # Small attachments are inline for the first two follow-ups.
    model.replies = ["확인", "확인"]
    for q in ("3+4는?", "4+5는?"):
        say(c, path, "luna", q, writing_mode="off")
        assert "A23973" in str(model.inputs[-1])
    model.replies = [action("read", "open", source=sid, start=1, count=3), "80%"]
    say(c, path, "luna", "20/25는?", writing_mode="off")
    assert "A23973" not in str(model.inputs[-2]) and "stock.txt" in str(model.inputs[-2])
    assert "read" in menus[-2] and "A23973" in str(result(model,"open"))
    model.replies = ["코드 확인"]
    say(c, path, "luna", "그 표의 코드도 알려줘", writing_mode="auto")
    assert "A23973" in str(model.inputs[-1])


def test_fresh_and_revoked_search(collection):
    c, model, sid, _, menus = collection
    model.replies = ["확인", "확인"]
    say(c, _thread(c), "luna", "새로운 맥락으로 작성해", writing_mode="off")
    assert "search" not in menus[0]
    c.put(LUNA+"/files/"+sid+"/permission", json=dict(enabled=False)).raise_for_status()
    model.replies = [action("search", "s", query="원본코드"), "없음"]
    say(c, _thread(c), "luna", "쿠폰 코드는?", writing_mode="auto")
    assert "A23973" not in str(model.inputs[1:])


def test_web_first_when_skills_disabled(collection):
    c, model, _, path, menus = collection
    model.replies = ["응답", "다음"]
    say(c, path, "luna", "공식 출처를 찾아줘", writing_mode="off", web_first=True)
    say(c, path, "luna", "다음", writing_mode="off")
    assert "web_search" in menus[0] and "web_search" not in menus[1]
    assert all("writing_method" not in m for m in menus)


def test_known_hit_and_unknown_id_are_distinct(collection):
    c, model, sid, _, menus = collection
    other = upload(c, LUNA, "다른사업 NEVER_INCLUDED", "different.txt")
    c.put(LUNA+"/files/"+other+"/permission", json=dict(enabled=True)).raise_for_status()
    model.replies = [action("search", "discovery", query="원본코드"),
                     action("search_in", "specific", collection="documents", query="원본코드", source=sid),
                     action("read", "unseen", source=other, start=1, count=1), "확인"]
    say(c, _thread(c), "luna", "쿠폰 코드는?", writing_mode="off")
    assert "search_in" not in menus[0] and "search_in" in menus[1]
    assert "A23973" in str(result(model, "specific"))
    assert result(model, "unseen")["error"] and "NEVER_INCLUDED" not in str(model.inputs)


def test_internal_search_without_preload_respects_history_setting(collection):
    c, model, _, _, menus = collection
    model.replies = ["결정 확인"]
    say(c, _thread(c), "luna", "복지센터 개방은 수요일입니다.", writing_mode="off")
    model.replies = [action("search", "past", query="복지센터"), "수요일"]
    say(c, _thread(c), "luna", "복지센터는 언제 열어?", writing_mode="off")
    assert "수요일" not in str(model.inputs[-2]) and "수요일" in str(result(model, "past"))
    c.put(LUNA + "/personalize", json=dict(enabled=False)).raise_for_status()
    model.replies = [action("search", "disabled", query="복지센터"), "없음"]
    say(c, _thread(c), "luna", "복지센터는 언제 열어?", writing_mode="off")
    assert "수요일" not in str(model.inputs[-2:]) and "search" not in menus[-2]
