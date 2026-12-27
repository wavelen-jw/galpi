"""Window-boundary tests use only a recording model and a temporary library."""

import pytest

from galpi.backend.compaction import Capabilities
from galpi.backend.runtime import GUIDE, limits
from galpi.backend.store import dump
from tests.core.test_app import send
from tests.galpi.test_application import action, result
from tests.galpi.test_onedit import api, isolated, post


def size(items, tools):
    return limits(items) + limits(tools) + limits(GUIDE) + 2048


def trace(model):
    calls = []
    stream = model.stream

    async def record(items, tools, final, cap):
        calls.append((size(items, tools), cap, tools))
        async for event in stream(items, tools, final, cap):
            yield event

    async def count(items, tools):
        return size(items, tools)

    model.stream = record
    model.count_input = count
    return calls


def create(api):
    saved = post(api, "personal-save", title="주말 행사계획", description="주말 행사계획 작성",
                 prompt="초안에 참가 인원을 기재합니다. " * 60,
                 attachments=[], audience="private", emails=[], team="")
    saved.raise_for_status()
    return saved.json()["key"]


@pytest.mark.parametrize("exact,cap", [(False, 4096), (True, 8192), (False, 16384)])
def test_auto_personal_selection_preserves_full_answer_cap(api, exact, cap):
    key = create(api)
    calls = trace(api.model)
    api.model.capabilities = Capabilities(32768, cap, exact_count=exact)
    api.model.replies = [action("writing_method", "pick", method=key), "최종 답변"]
    send(api, api.chat, "주말 행사계획 작성", writing_mode="auto")
    assert len(calls) == 2 and all(n == cap and used + n <= 32768 for used, n, _ in calls)
    assert "참가 인원" not in dump(api.model.inputs[0])
    assert "참가 인원" in result(api.model, "pick")["guidance"]
    assert api.get(api.chat).json()["turns"][-1]["receipts"][-1]["writingSkill"]["key"] == key


@pytest.mark.parametrize("exact", [False, True])
def test_auto_menu_yields_to_a_request_that_fits_with_skills_off(api, exact):
    key = create(api)
    calls = trace(api.model)
    question = "주말 행사계획 작성 " + "x" * 8000
    send(api, api.chat, question, writing_mode="off", onedit={"mode": "compose"})
    plain, _, menu = calls[0]
    chat = "/api/chats/" + api.post("/api/chats").json()["id"]
    api.model.capabilities = Capabilities(plain + 8192 + 32, 8192, exact_count=exact)
    send(api, chat, question, writing_mode="auto", onedit={"mode": "compose"})
    assert len(calls) == 2 and calls[-1] == (plain, 8192, menu)
    assert api.model.inputs[-1] == api.model.inputs[0] and key not in dump(menu)
    receipts = api.get(chat).json()["turns"][-1]["receipts"]
    assert receipts[-1]["writingUnavailable"] and "writingSkill" not in receipts[-1]


@pytest.mark.parametrize("exact", [False, True])
def test_oversize_tool_output_yields_whole_without_claiming_delivery(api, exact):
    key = create(api)
    calls = trace(api.model)
    question = "주말 행사계획 작성 " + "x" * 8000
    send(api, api.chat, question, writing_mode="auto")
    # Enough room for the request, call and a size error. A full method
    # would instead consume the space reserved for this model's answer.
    chat = "/api/chats/" + api.post("/api/chats").json()["id"]
    window = calls[0][0] + 8192 + 1024
    api.model.capabilities = Capabilities(window, 8192, exact_count=exact)
    api.model.replies = [action("writing_method", "pick", method=key), "최종 답변"]
    send(api, chat, question, writing_mode="auto")
    assert len(calls) == 3 and all(n == 8192 and used + n <= window for used, n, _ in calls[1:])
    assert result(api.model, "pick")["error"] == "range_too_large"
    assert "참가 인원" not in dump(api.model.inputs[-1])
    receipt = api.get(chat).json()["turns"][-1]["receipts"][-1]
    assert receipt["writingUnavailable"] and "writingSkill" not in receipt
