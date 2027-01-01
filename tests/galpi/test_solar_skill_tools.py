"""Solar tool menus on a temporary account, with recording providers."""
from types import SimpleNamespace

import pytest

from galpi.backend.compaction import Capabilities
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.reference_scope import References
from galpi.runtime import _complete_dialogue, _solar_skill_tools, menu
from galpi.skills import BUILTINS
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_personal_skills import global_skill_sharing, act, pin, upload
from tests.galpi.test_website import site, _thread
from tests.galpi.test_writing_budget import trace


@pytest.mark.parametrize("lookup", [False, True])
def test_solar_revision_after_model_switch(browsers, site, lookup, global_skill_sharing):
    author, reader = browsers(), browsers()
    register(author)
    register(reader, SECOND)
    source = upload(author, "notice.txt", "산들 분리수거 안내 장소는 정문")
    item = act(author, "save", title="산들 분리수거 안내", prompt="수량을 먼저 표시한다.",
               audience="all", attachments=[dict(source=source, role="knowledge", share=True)]).json()
    act(reader, "add", **pin(item), added=True).raise_for_status()
    path = _thread(reader)
    luna, solar = site.models
    luna.replies = [action("writing_method", "first", method=item["key"]), "수량 4개\n장소 미정"]
    tid = say(reader, path, "luna", "산들 분리수거 안내", writing_mode="auto")
    solar.capabilities = Capabilities(524288, 16384)
    calls = trace(solar)
    if lookup:
        solar.replies = [action("writing_method", "edit", method=item["key"]), "수량 4개\n장소 정문"]
        text = "스킬 지식으로 장소만 채워 줘"
    else:
        solar.replies = ["수량 3개\n장소 미정"]
        text = "4개만 3개로"
    say(reader, path, "solar", text, target=tid, writing_mode="auto")
    first = calls[0][2]
    assert first[0]["name"] == "writing_method"
    assert "바로 앞 assistant" in first[0]["description"]
    assert not {"search", "search_in", "related", "read"} & {t.get("name") for t in first}
    assert "장소 미정" in dump(solar.inputs[0]) and "정문" not in dump([first, solar.inputs[0]])
    assert all(cap == 16384 for _, cap, _ in calls)
    if lookup:
        assert "정문" in result(solar, "edit")["guidance"]
        # The compact menu keeps search available and defers raw reads.
        offered = {t.get("name") for t in calls[1][2]}
        assert {"search", "request_tools"} <= offered
        assert not {"read", "related"} & offered
    else:
        assert len(calls) == 1
        receipt = reader.get(path).json()["turns"][-1]["receipts"][-1]
        assert receipt["writingSource"] == tid and "writingSkill" not in receipt

    # Originals alone do not contain timestamps and other conversation metadata.
    solar.replies = [action("request_tools", "history", group="sources"), "확인"]
    say(reader, path, "solar", "내가 첫 질문을 보낸 시각은?", target=tid, writing_mode="auto")
    assert {"read", "search", "search_in", "related"} <= {t.get("name") for t in calls[-1][2]}

    # The same skill must still allow direct reads when another source is requested.
    doc = upload(reader, "external.txt", "출입구 개방은 오후 세 시")
    solar.replies = [action("search", "lookup", query="external.txt"),
                     action("read", "external", source=doc, start=1, count=1), "오후 세 시"]
    say(reader, path, "solar", "내 파일 external.txt에서 개방 시간을 읽어 줘", target=tid, writing_mode="auto")
    assert {"read", "search", "writing_method"} <= {t.get("name") for t in calls[-2][2]}
    assert "오후 세 시" in dump(result(solar, "external"))


def test_incomplete_dialogue_still_needs_exact_reads():
    row = dict(access="shared", refs="[]", question="기존 질문", answer="기존 답변")
    store = SimpleNamespace(rows=[row], files=set(), references=References(False, False, False))
    items = [dict(role="user", content=[dict(text=row["question"])]),
             dict(role="assistant", content=row["answer"]), dict(role="user", content=[dict(text="고쳐 줘")])]
    assert _complete_dialogue(store, items)
    assert not _complete_dialogue(store, items + [dict(type="function_call_output")])
    lookup = [dict(type="lab_reasoning"), dict(type="message", role="assistant"),
              dict(type="function_call", name="writing_method"), dict(type="function_call_output")]
    assert _complete_dialogue(store, items + lookup, allow_tools=True)
    assert not _complete_dialogue(store, items + lookup + [items[-1]], allow_tools=True)
    assert not _complete_dialogue(store, items + [items[-1]] + lookup, allow_tools=True)
    assert not _complete_dialogue(store, items[1:] + lookup, allow_tools=True)
    assert not _complete_dialogue(store, [items[0], dict(role="assistant", content="기존…"), items[2]])
    for changes in (dict(files={"D1"}), dict(rows=[dict(row, refs='[{"source":"D1"}]')]),
                    dict(rows=[dict(row, access="question")]), dict(references=References(True, False, False)),
                    dict(references=References(False, True, True)),
                    dict(references=References(False, False, False, linked=frozenset({"T2"})))):
        assert not _complete_dialogue(SimpleNamespace(**(vars(store) | changes)), items)


def test_solar_menu_preserves_search_contract_and_budget():
    original = menu(False, True, BUILTINS)
    saved = dump(original)
    for delivered in (False, True):
        adapted = _solar_skill_tools(original, complete=False, delivered=delivered)
        assert limits(adapted) <= limits(original)
        assert [tool["parameters"] for tool in adapted] == [tool["parameters"] for tool in original]
        assert all(kind in adapted[0]["description"] for kind in BUILTINS)
        assert ("writing_method" in adapted[0]["description"]) is not delivered
        assert dump(original) == saved
