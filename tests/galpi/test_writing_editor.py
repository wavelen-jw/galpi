"""Exercise the isolated second pass without an account, database or network."""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest

from galpi.core.solar import ProviderProblem
from galpi.writing.editor import edit_draft
from galpi.writing.stages import Plan


def draft():
    now = time.monotonic()
    return SimpleNamespace(
        answer="초안", status="completed", receipts=[], common_guide="공통", overhead=99,
        provider=SimpleNamespace(key="author"), store=SimpleNamespace(
            document_editor=SimpleNamespace(key="editor", output_cap=256)),
        row={"question": "안내문 작성"}, active_plan=Plan("press-release", "작성", "편집"),
        author_input=[{"role": "user", "content": "이전 업무"}],
        started=now, deadline=now + 60, timer=None, remaining=1000,
        measure=AsyncMock(return_value=100), save=AsyncMock(), emit=AsyncMock(), _attempt=AsyncMock(),
    )


@pytest.mark.parametrize("resource", ["tokens", "time"])
def test_no_edit_after_budget_exhaustion(resource):
    run = draft()
    if resource == "tokens":
        run.remaining = 256
    else:
        run.deadline = run.started
    asyncio.run(edit_draft(run))
    run.save.assert_awaited_once_with("initial_draft", [{"text": "초안"}])
    run._attempt.assert_not_awaited()
    assert (run.status, run.answer, run.receipts[0]["result"]) == ("incomplete", "", "budget")
    assert run.error == ("token_budget" if resource == "tokens" else "time_budget")
    assert (run.provider.key, run.overhead) == ("author", 99)


@pytest.mark.parametrize("status, attempts", [(400, 1), (503, 2)])
def test_editor_failure_restores_author_and_keeps_partial_text_private(status, attempts):
    run = draft()

    async def fail(items, final, cap, size, **flags):
        assert run.provider.key == "editor" and run.provider.instructions == "공통"
        assert "이전 업무" not in str(items) and items[1]["content"] == "초안"
        assert final and flags == dict(omit_tools=True, buffer=True, formatting=True)
        assert run.answer == ""
        run.answer = "미완성"
        raise ProviderProblem("provider_network_or_status", http_status=status, retry_after=0)

    run._attempt.side_effect = fail
    with pytest.raises(ProviderProblem):
        asyncio.run(edit_draft(run))
    assert run._attempt.await_count == attempts
    assert run.emit.await_args_list == [call("phase", "policy_format")] + (
        [call("phase", "policy_format_retry")] if attempts == 2 else [])
    run.save.assert_awaited_once_with("initial_draft", [{"text": "초안"}])
    assert (run.status, run.answer, run.receipts[0]["result"]) == ("incomplete", "", "interrupted")
    assert run.receipts[0]["httpStatus"] == status
    assert (run.failed_provider_key, run.provider.key, run.overhead) == ("editor", "author", 99)


@pytest.mark.parametrize("reason,output,attempts", [
    ("error", [], 2), ("error", [{"type":"message"}], 1),
    (None, [], 2), ("provider_incomplete", [], 2), ("content_filter", [], 1),
    ("max_output_tokens", [], 1), (None, [{"type":"message"}], 1),
])
def test_empty_format_transport_recovery(monkeypatch,reason,output,attempts):
    from galpi.writing.editor import _format_with_recovery
    run=draft()
    run.answer=""
    run._attempt.return_value=dict(status="incomplete",output=output,incomplete_details=dict(reason=reason))
    sleep=AsyncMock()
    monkeypatch.setattr(asyncio,"sleep",sleep)
    info={}
    asyncio.run(_format_with_recovery(run, [], 256, 100, 2048, info))
    assert run._attempt.await_count==attempts
    assert sleep.await_count==attempts-1
    assert all(c.kwargs["omit_tools"] and c.kwargs["buffer"] for c in run._attempt.await_args_list)
