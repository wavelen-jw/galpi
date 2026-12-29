"""Turn preparation boundaries without a network or a provider."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from galpi import search_web
from galpi.backend.request_models import DirectSend, InputLimit
from galpi.backend.turn_admission import check_request
from galpi.turn_tools import UNREAD, assemble_menu, prepare_tools
from tests.core.test_context import store


def test_working_copy_and_attachment_descriptions_do_not_leak_between_turns():
    args = dict(web=False, personal=False, collections={"documents": "자료"}, account_memory=False,
                choices=None, writing={"name": "writing_method"}, gateway=True, native_web=False)
    first = assemble_menu(**args, working=True, attachment="가상 지침")
    assert [t["name"] for t in first] == ["search", "search_in", "read", "related", "writing_method", "search_web"]
    assert "working copy" in first[2]["description"]
    assert first[2]["description"].endswith(UNREAD + " 가상 지침")
    second = assemble_menu(**args, working=False, attachment=None)
    assert first[2] is not second[2]
    assert "working copy" not in second[2]["description"]
    assert UNREAD not in second[2]["description"]


@pytest.mark.parametrize("mode,readable,unread", [
    ("current", ("D2",), True),
    ("conversation", ("D1", "D2"), False),
    ("files", ("D2",), True),
])
def test_restricted_menu_does_not_discover_other_sources(monkeypatch, mode, readable, unread):
    def unexpected():
        pytest.fail("a restricted request cannot probe the web gateway")
    monkeypatch.setattr(search_web, "configured", unexpected)
    evidence = SimpleNamespace(personal=True, history=True)
    store = SimpleNamespace(auto_tools=True, common=True, collection_enabled=True, files={"D1", "D2"},
                            branch_files=("D2",))
    attached = '["D2"]' if mode == "current" else "[]"
    result = prepare_tools(store=store, owner="member", row={"attachments": attached}, evidence=evidence,
                           params=DirectSend(text="교육 자료"), model=None, config={}, limit=InputLimit(mode),
                           web=False, personal=True, collections=None)
    assert evidence.readable_files == readable
    assert not evidence.personal and not evidence.history
    assert [t["name"] for t in result.tools] == ["read"]
    assert (UNREAD in result.tools[0]["description"]) == unread
    assert result.writing is result.choices is None


@pytest.mark.parametrize("approved,code", [(False, "external_transfer_not_approved"),
                                          (True, "incompatible_writing_options")])
def test_studio_instruction_requires_its_own_endpoint(approved, code):
    state = SimpleNamespace(onedit=object(), provider_for_owner=lambda owner: SimpleNamespace(key="mock"))
    request = DirectSend(text="메시지", approve=approved, onedit={"mode": "compose", "writing": {"studio": "test"}})
    with pytest.raises(HTTPException) as exc:
        check_request(state, "member", request, preview=False)
    assert exc.value.detail == code


def test_first_compact_menu_without_attachment_deferral(store):
    """An ordinary turn can need its tool menu before any deferred file is found."""
    from galpi.models import LUNA
    from galpi.runtime import Run
    from tests.core.test_context import prior
    from tests.core.test_execution import Wire

    turn = prior(store, "Tcompact", status="running", answer="")
    store.auto_tools = True
    provider = Wire([])
    provider.key = LUNA.destination
    params = DirectSend(text="일정 확인", model="luna", auto_tools=True, writing_mode="off")
    run = Run(store, "self", turn, params, provider, None)
    assert run.access.tool_menu is not None
    assert "request_tools" in [tool.get("name") for tool in run.request_tools([])]
