"""Private temporary facts and explicit history opt-out on member requests."""
import pytest

from galpi.backend.request_models import DirectSend, input_limit
from galpi.reference_scope import references
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_website import LUNA, _thread, site


@pytest.mark.parametrize("q", [
    "내 장기 기억에 담당 지역이 있어? 이전 대화 검색은 하지 마.",
    "과거 대화는 조회를 하지 말고 저장된 선호만 알려줘.",
    "대화 이력은 검색하지 마. 저장된 내 선호는 뭐야?",
])
def test_no_history_search_keeps_memory_boundary(q):
    request = DirectSend(text=q, auto_tools=True)
    scope = references(request, "", [])
    assert scope.no_past and not scope.history and not scope.linked
    assert input_limit(request) is None
    assert input_limit(request.model_copy(update={"current_only": True})).mode == "current"
    assert input_limit(request.model_copy(update={"conversation_only": True}))


def test_stronger_input_limits_stay_strict():
    request = DirectSend(text="과거 대화는 검색하거나 참고하지 말고 저장된 선호만 알려줘.", auto_tools=True)
    assert input_limit(request).mode == "current"


def test_ordinary_recall_and_explicit_opt_out(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    preference = "긴 문장은 나눠서 작성"
    c.put(LUNA + "/memories/new", json=dict(body=preference, scope="global", confirmed=True)).raise_for_status()
    p.replies = ["확인했습니다."]
    old = say(c, _thread(c), "luna", "모래바람의 담당 지역은 햇무리동입니다.")
    first = len(p.inputs)
    p.replies = [action("search", "s", query="모래바람"),
                 action("read", "r", source=old, start=1, count=1), "확인"]
    say(c, _thread(c), "luna", "모래바람 담당 지역이 장기 기억에 있어? 이전 대화 검색은 하지 마.",
        writing_mode="auto")
    assert preference in str(p.inputs[first:])
    assert "햇무리동" not in str(p.inputs[first:])
    assert result(p, "r")["error"]
    p.replies = [action("search", "again", query="모래바람"), "햇무리동"]
    say(c, _thread(c), "luna", "지난 대화의 모래바람 담당 지역은?")
    assert "햇무리동" in str(result(p, "again"))


def test_temporary_fact_and_followup_are_local(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    path = _thread(c)
    p.replies = ["확인했습니다.", "물결마을 담당자입니다."]
    old = say(c, path, "luna", "백로축제 담당 지역은 물결마을. 이번 대화에서만 참고해.")
    say(c, path, "luna", "담당 지역은 어디야?")
    assert "물결마을" in str(p.inputs[-1])
    first = len(p.inputs)
    p.replies = [action("search", "s", query="백로축제"),
                 action("read", "r", source=old, start=1, count=1), "없습니다."]
    say(c, _thread(c), "luna", "이전 대화에서 백로축제 담당 지역을 확인해.", writing_mode="auto")
    assert "물결마을" not in str(p.inputs[first:])
    assert result(p, "r")["error"]


@pytest.mark.parametrize("text", [
    "이번 대화에서만 써 줘.", "이 대화 안에서만 기억해.", "Use only in this chat.",
])
def test_chat_only_instructions(text):
    from galpi.recall_privacy import chat_local
    assert chat_local(text)
    assert not chat_local("이번 대화에서만 적용하지 말고 앞으로도 적용해.")
