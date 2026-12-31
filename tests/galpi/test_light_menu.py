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
    assert set(seen[-2][0]) == {"search", "search_in", "writing_method", "request_tools"}
    assert set(seen[-1][0]) == set(seen[-2][0]) | {"personal_memory"}
    ready = result(p, "open")
    assert ready["status"] == "ready" and ready["group"] == "memory" and "personal_memory" in ready["next"]
    send(site, _thread(site), "새 질문", **AUTO)
    assert set(seen[-1][0]) == {"search", "search_in", "writing_method", "request_tools"}
    assert "memory" in seen[-1][0]["request_tools"]["parameters"]["properties"]["group"]["enum"]


def test_late_web_request_after_three_source_lookups(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "LOCAL_RECORD")
    original = p.stream
    seen.clear()
    p.replies = [action("search", "lookup", query="LOCAL_RECORD"),
                 action("read", "r0", source=old, start=1, count=1),
                 action("read", "r1", source=old, start=1, count=1),
                 action("request_tools", "enable", group="web")]
    async def stream(items, tools, final, cap):
        if p.replies:
            async for ev in original(items, tools, final, cap):
                yield ev
            return
        assert not final and {"type": "web_search"} in tools
        assert "personal_memory" not in [t.get("name") for t in tools]
        p.inputs.append(json.loads(json.dumps(items)))
        yield "delta", "공식 근거"
        yield "response", dict(status="completed", output=[dict(type="web_search_call"),
            dict(type="message", role="assistant", content=[dict(type="output_text", text="공식 근거",
            annotations=[dict(type="url_citation", url="https://example.org/", title="공식")])])])
    p.stream = stream
    path = _thread(site)
    send(site, path, "과거 답변과 공식 발표 대조", **AUTO)
    assert len(seen) == 4 and all("web_search" not in menu for menu, _ in seen)
    assert "search" in seen[0][0] and "read" in seen[1][0]
    for i in range(2):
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


def test_source_search_does_not_publish_unused_groups_and_final_has_no_tools(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "LOCAL_RECORD")
    seen.clear()
    p.replies = [action("search", "lookup", query="LOCAL_RECORD")] + [
        action("read", f"r{i}", source=old, start=1, count=1) for i in range(3)] + ["기록 확인"]
    send(site, _thread(site), "다른 대화의 LOCAL_RECORD를 확인해줘", **AUTO)
    assert len(seen) == 5 and seen[-1] == ({}, True)
    assert "search" in seen[0][0] and "read" not in seen[0][0]
    assert all("read" in tools for tools, _ in seen[1:4])
    assert all(not {"web_search", "personal_memory"}.intersection(tools) for tools, _ in seen)
    assert "LOCAL_RECORD" in str(result(p, "lookup"))


def test_setup_credit_cannot_repeat_or_restore_all_groups(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "LOCAL_RECORD")
    seen.clear()
    p.replies = [action("request_tools", "open", group="sources")] + [
        action("read", f"r{i}", source=old, start=1, count=1) for i in range(4)] + ["기록 확인"]
    send(site, _thread(site), "다른 대화의 LOCAL_RECORD를 확인해줘", **AUTO)
    assert len(seen) == 6 and seen[-1] == ({}, True)
    assert "request_tools" not in seen[-2][0] and "read" in seen[-2][0]
    assert all(not {"web_search", "personal_memory"}.intersection(tools) for tools, _ in seen)


def test_web_first_is_one_turn_only_and_cannot_override_restricted_context(site):
    p, seen = setup(site)
    p.replies = ["웹 가능", "기본", "현재 입력"]
    path = _thread(site)
    send(site, path, "공식 발표 확인", web_first=True, **AUTO)
    assert "web_search" in seen[0][0]
    assert "web" not in seen[0][0]["request_tools"]["parameters"]["properties"]["group"]["enum"]
    send(site, path, "다음 질문", **AUTO)
    send(site, _thread(site), "현재 입력만", web_first=True, current_only=True, **AUTO)
    assert all("web_search" not in tools for tools, _ in seen[1:])
    for invalid in ({"auto_tools": False}, {"web": True}):
        body = dict(AUTO, text="확인", approve=True, web_first=True) | invalid
        assert site.post(_thread(site)+"/send", json=body).status_code == 400
    assert len(seen) == 3


def test_custom_collections_keep_search_instructions():
    search = dict(type="function", name="search", description="live via search_in only: catalog")
    menu = ToolMenu(custom_sources=True)
    assert menu.select([search], unread=False, last=False) == [search]


def test_direct_search_cannot_authorize_parallel_hidden_read(site):
    p, seen = setup(site)
    old = send(site, _thread(site), "LOCAL_RECORD")
    original = p.stream
    first = True

    async def stream(items, tools, final, cap):
        nonlocal first
        if first:
            first = False
            assert "read" not in [t.get("name") for t in tools]
            yield "response", dict(status="completed", output=[
                action("search", "lookup", query="LOCAL_RECORD"),
                action("read", "early", source=old, start=1, count=1)])
            return
        async for ev in original(items, tools, final, cap):
            yield ev

    p.stream = stream
    p.replies = ["확인"]
    send(site, _thread(site), "다른 대화의 LOCAL_RECORD를 확인해줘", **AUTO)
    assert "LOCAL_RECORD" in str(result(p, "lookup"))
    assert result(p, "early")["error"] and "read" in seen[-1][0]
