"""Member path with synthetic provider outputs. No external network."""
import json
import pytest

from tests.core.test_app import send
from tests.galpi.test_application import action, result
from tests.galpi.test_website import site, login, _thread, LUNA
from galpi.tool_menu import ToolMenu

AUTO = dict(model="luna", auto_tools=True, writing_mode="auto")


def setup(site):
    login(site)
    p = site.models[0]
    seen = []
    stream = p.stream

    async def record(items, tools, final, cap):
        seen.append(({t.get("name", t["type"]): t for t in tools}, final))
        async for event in stream(items, tools, final, cap):
            yield event

    p.stream = record
    return p, seen


def test_first_menu_and_new_turn(site):
    p, seen = setup(site)
    p.replies = ["80%", action("request_tools", "open", group="memory"), "대기", "다른 답변"]
    send(site, _thread(site), "20/25는?", **AUTO)
    assert len(seen) == 1
    assert set(seen[0][0]) == {"writing_method", "request_tools"}
    assert set(seen[0][0]["request_tools"]["parameters"]["properties"]["group"]["enum"]) == {"web", "memory"}
    send(site, _thread(site), "내 선호를 기억해", **AUTO)
    assert set(seen[-1][0]) == {"personal_memory", "writing_method", "request_tools"}
    assert result(p, "open") == {"enabled": "memory", "executed": False}
    send(site, _thread(site), "새 질문", **AUTO)
    assert set(seen[-1][0]) == {"writing_method", "request_tools"}


def test_initial_enable_preserves_three_reads_and_last_web_opportunity(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "LOCAL_RECORD")
    original = p.stream
    seen.clear()
    p.replies = [action("request_tools", "enable", group="sources")] + [
        action("read", "r"+str(i), source=old, start=1, count=1) for i in range(3)]
    async def stream(items, tools, final, cap):
        if p.replies:
            async for ev in original(items, tools, final, cap):
                yield ev
            return
        assert not final and {"type": "web_search"} in tools
        assert "request_tools" not in [t.get("name") for t in tools]
        p.inputs.append(json.loads(json.dumps(items)))
        yield "delta", "공식 근거"
        yield "response", dict(status="completed", output=[dict(type="web_search_call"),
            dict(type="message", role="assistant", content=[dict(type="output_text", text="공식 근거",
            annotations=[dict(type="url_citation", url="https://example.org/", title="공식")])])])
    p.stream = stream
    path = _thread(site)
    send(site, path, "과거 답변과 공식 발표 대조", **AUTO)
    assert len(seen) == 4 and all("web_search" not in menu for menu, _ in seen)
    assert "search" not in seen[0][0] and "read" in seen[1][0]
    for i in range(3):
        assert "LOCAL_RECORD" in str(result(p, "r"+str(i)))
    assert site.get(path).json()["turns"][-1]["refs"][-1]["source"] == "https://example.org/"


def test_web_enabled_blocks_private_reads_and_preserves_isolation(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "PRIVATE_RECORD")
    seen.clear()
    original = p.stream
    p.replies = [action("request_tools", "open", group="web"), "공개 답변"]
    async def stream(items, tools, final, cap):
        if {"type": "web_search"} in tools:
            assert not final
            yield "response", dict(status="completed", output=[dict(type="web_search_call"),
                action("read", "forged", source=old, start=1, count=1),
                action("request_tools", "private", group="sources")])
        else:
            async for ev in original(items, tools, final, cap):
                yield ev
    p.stream = stream
    send(site, _thread(site), "공식 자료 확인", **AUTO)
    assert not seen[-1][0]
    assert result(p, "forged")["error"] and result(p, "private")["error"]
    assert "PRIVATE_RECORD" not in str(p.inputs[-1])


@pytest.mark.parametrize("args", [{"group":"sources"}, {"group":"web","url":"test"}, {"group":[]}, {}])
def test_invalid_group_not_enabled(site, args):
    p, seen = setup(site)
    p.replies = [action("request_tools", "denied", **args), "사용 불가"]
    send(site, _thread(site), "계산", **AUTO)
    assert result(p, "denied")["error"]
    assert set(seen[0][0]) == set(seen[1][0]) == {"writing_method", "request_tools"}


def test_restricted_attachments_cannot_expand(site):
    p, seen = setup(site)
    doc = site.post(LUNA+"/files", headers={"x-filename":"memo.txt"}, content=b"TEST").json()["id"]
    p.replies = [action("request_tools", "denied", group="web"), "제한 자료"]
    send(site, _thread(site), "붙임만 사용", files=[doc], use_attached=True, current_only=True, **AUTO)
    assert all(set(menu) == {"read","writing_method"} for menu, _ in seen)
    assert result(p, "denied")["error"]


def test_unread_is_immediate_and_expansion_cannot_restore_filtered_tools():
    menu = ToolMenu()
    read = dict(type="function", name="read")
    web = dict(type="web_search")
    assert read in menu.select([read, web], unread=True, last=False)
    menu.enable({"group":"web"})
    assert web not in menu.select([read], unread=False, last=False)
    assert web not in menu.select([read], unread=False, last=True)


def test_parallel_web_and_writing_requests_share_the_next_call(site):
    p, seen = setup(site)
    base = p.stream
    p.replies = ["보고서 초안", "## 제정 현황\n\n○ 표준 개정"]
    first = True

    async def stream(items, tools, final, cap):
        nonlocal first
        if first:
            first = False
            yield "response", dict(status="completed", output=[
                action("request_tools", "web", group="web"),
                action("writing_method", "report", method="policy-report")])
            return
        async for ev in base(items, tools, final, cap):
            yield ev

    p.stream = stream
    path = _thread(site)
    send(site, path, "공식 발표를 찾아 보고서로 작성해 줘.", **AUTO)
    author, formatter = seen
    assert "web_search" in author[0] and not author[1]
    assert "personal_memory" not in author[0]
    assert not formatter[0] and formatter[1]
    assert site.get(path).json()["turns"][-1]["initialDraft"] == "보고서 초안"


def test_cannot_use_a_hidden_tool_in_the_same_batch(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "PRIVATE_RECORD")
    p.replies = [action("read", "early", source=old, start=1, count=1), "접근 보류"]
    send(site, _thread(site), "다른 대화를 확인해 줘.", **AUTO)
    assert "read" not in seen[-2][0]
    assert result(p, "early")["error"] and "PRIVATE_RECORD" not in str(p.inputs[-1])
