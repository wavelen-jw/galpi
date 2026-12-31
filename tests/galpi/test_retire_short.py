"""A retired value must not reappear in an unrelated follow-up via answer replay."""
import json

import pytest

from galpi.personal import _standalone_memory_value
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_website import site, _thread, LUNA


def test_independent_or_incidental_overlap():
    quote = "보고서 제목은 햇살마을로 해 주세요."
    assert _standalone_memory_value(quote, "저장한 제목은?", "**햇살마을**")
    assert not _standalone_memory_value(quote, "햇살마을의 이름은?", "햇살마을")
    assert not _standalone_memory_value(quote, "어디?", "마을")
    assert not _standalone_memory_value(quote, "답은?", "햇살")
    assert not _standalone_memory_value(quote, "문서 종류?", "이 문서는 보고서입니다.")


@pytest.mark.parametrize("replace", [False, True])
def test_retired_standalone_answer_excluded_from_context(browsers, site, replace):
    c = browsers()
    register(c)
    path = _thread(c, LUNA)
    p = site.models[0]
    mid = c.put(LUNA + "/memories/new", json=dict(
        body="내 호칭은 들꽃님으로 해 주세요.", scope="global", confirmed=True)).json()["id"]
    p.replies = ["연두색", "들꽃님", "완료"]
    say(c, path, "luna", "추천할 색상은?")
    say(c, path, "luna", "호칭만 알려줘")
    url = LUNA + "/memories/" + mid
    if replace:
        c.put(url, json=dict(body="저를 나비님이라고 불러 주세요.", scope="global", confirmed=True)).raise_for_status()
    else:
        c.delete(url).raise_for_status()
    say(c, path, "luna", "계속")
    forwarded = json.dumps(p.inputs[-1], ensure_ascii=False)
    assert "들꽃님" not in forwarded
    assert "연두색" in forwarded
    assert ("나비님" in forwarded) == replace
    assert c.get(path).json()["turns"][1]["answer"] == "들꽃님"
