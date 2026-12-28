"""Transport tests. Evaluate the actual interpretation separately with blinded model trials."""
import json

import pytest

from galpi.writing.profiles import REPORT_SHAPE
from tests.core.test_app import send
from tests.galpi.test_application import action
from tests.galpi.test_onedit import api, isolated
from tests.galpi.test_writing import doc
from tests.galpi.test_writing_scope import luna


@pytest.mark.parametrize("lookup", [False, True], ids=["plain", "report"])
@pytest.mark.parametrize("variants", [
    ("시범 도입 여부는 미정이다.", "시범 도입은 확정했고 시작일은 미정이다."),
    ("추가 배치는 어렵다.", "추가 배치는 불가능하다."),
    ("원인으로 추정한다.", "원인으로 확인됐다."),
])
def test_source_contrasts_reach_first_author_unchanged(luna, lookup, variants):
    question = "붙임으로 다음 회의 자료를 작성해 줘."
    for current, other in (variants, variants[::-1]):
        # Two chats in one account. Never import the other attachment's premise.
        chat = "/api/chats/" + luna.post("/api/chats").json()["id"]
        source = doc(luna, "brief.txt", "운영팀 회신\n" + current)
        luna.model.replies = ["자료 초안", "회의 자료"] if lookup else ["회의 자료"]
        if lookup:
            luna.model.replies.insert(0, action("writing_method", "guide", method="policy-report"))
        start = len(luna.model.inputs)
        send(luna, chat, question, files=[source], use_attached=True, current_only=True, writing_mode="auto")
        calls = luna.model.inputs[start:]
        assert len(calls) == 1 + 2 * lookup
        for items in calls[:-1] if lookup else calls:
            payload = json.dumps(items, ensure_ascii=False)
            assert question in payload and current in payload and other not in payload
        assert ("상위 목적과 독자가 판단할 쟁점" in str(calls)) == lookup
        assert (REPORT_SHAPE in calls[-1][-1]["content"]) == lookup
        if lookup:
            assert REPORT_SHAPE not in str(calls[-2])
            assert calls[-1][0]["content"] == [dict(type="input_text", text=question)]
            assert current not in str(calls[-1]) and other not in str(calls[-1])
            assert calls[-1][1] == dict(role="assistant", content="자료 초안")
        assert luna.get(chat).json()["turns"][-1]["answer"] == "회의 자료"
