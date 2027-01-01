"""Run the tool-free editing pass for a completed draft within its turn's budget."""

import asyncio
from copy import copy
import time
from typing import TYPE_CHECKING, cast

from galpi.backend.compaction import policy
from galpi.backend.runtime import limits
from galpi.backend.store import digest
from galpi.core import engine
from galpi.core.solar import ProviderProblem
from . import stages

if TYPE_CHECKING:
    from galpi.runtime import Run


async def edit_draft(run: "Run"):
    run.drafting = False
    draft = run.answer
    run.answer = ""
    run.status, run.error = "incomplete", "policy_format_unavailable"
    info: dict = dict(operation="policy_format", draftSha256=digest(draft.encode()),
                      draftChars=len(draft), result="not_started")
    run.receipts.append(info)
    await run.save("initial_draft", [dict(text=draft)])
    editor = getattr(run.store, "document_editor", None)
    if editor is None:  # Single-provider applications with no separate editor binding.
        return await _edit_document(run, draft, info)
    from galpi.core.gemma import GemmaEditor
    info.update(editor=GemmaEditor.profile.model, route=GemmaEditor.profile.route)
    if not editor:
        run.error = "document_editor_unavailable"
        info["result"] = "unavailable"
        return
    author, overhead = run.provider, run.overhead
    run.provider = copy(editor)
    run.provider.instructions = run.common_guide
    run.overhead = 2048 + limits(run.common_guide)
    try:
        health = getattr(run.store, "model_health", None)
        if health and (reason := health.pause_reason(editor.key)):
            run.error = reason
            info["result"] = "paused"
            return
        await _edit_document(run, draft, info, isolated=True)
    except ProviderProblem:
        run.failed_provider_key = editor.key
        raise
    finally:
        run.provider, run.overhead = author, overhead


async def _edit_document(run: "Run", draft, info, *, isolated=False):
    # Run.execute admits only completed drafts with an active plan.
    plan = cast(stages.Plan, run.active_plan)
    items = plan.compose(run.author_input, run.row["question"], draft, info, isolated=isolated)
    caps, _, _ = policy(run.provider)
    cap = caps.output
    available = min(run.remaining, caps.window) - cap
    now = time.monotonic()
    if available <= 0 or now >= run.deadline:
        run.error = "token_budget" if available <= 0 else "time_budget"
        info["result"] = "budget"
        return
    format_started = None
    try:
        size = await run.measure(items, caps, available, formatting=True)
        if size > available:
            run.error = "token_budget"
            info["result"] = "budget"
            return
        # A long first pass can consume nearly the full turn. Reserve at
        # most one normal window for the already selected, tool-free pass.
        # The same time/token budget also bounds any technical recovery.
        now = time.monotonic()
        if now >= run.deadline or (run.timer and run.timer.expired()):
            run.error = "time_budget"
            info["result"] = "budget"
            return
        extra = min(now + engine.TURN_SECONDS, run.started + 2 * engine.TURN_SECONDS) - run.deadline
        if extra > 0 and run.timer and (scheduled := run.timer.when()) is not None:
            run.timer.reschedule(scheduled + extra)
            run.deadline += extra
            info["format_extension_ms"] = round(extra * 1000)
        await run.emit("phase", "policy_format")
        run.answer = ""
        format_started = time.monotonic()
        result = await _format_with_recovery(run, items, cap, size, caps.window, info)
        # At most one recovery in this stage, including a measured length exit.
        retry = None if "retryError" in info else run.length_retry(result, cap, items, False, caps.window)
        if retry:
            await run.save("incomplete_output", result["output"])
            larger, size = retry
            run.receipts.append(dict(operation="output_recovery", previous_cap=cap,
                                      next_cap=larger, finish_only=True, partial_chars=len(run.answer)))
            run.answer = ""
            result = await run._attempt(items, True, larger, size, omit_tools=True, buffer=True, formatting=True)
        output = result["output"]
        if (result.get("status") != "completed" or not run.answer.strip()
                or not any(x["type"] == "message" for x in output)
                or any(x["type"] not in {"message", "reasoning", "lab_reasoning"} for x in output)):
            await run.save("incomplete_output", output)
            info["result"] = "incomplete"
            if result.get("status") != "completed":
                reason = (result.get("incomplete_details") or {}).get("reason")
                run.error = (reason if isinstance(reason, str) and reason.isidentifier()
                              and len(reason) < 64 else "provider_incomplete")
            elif any(x["type"] == "function_call" for x in output):
                run.error = "unexpected_tool_call"
            else:
                run.error = "empty_body"
            return
        if not stages.delivered_document(run.answer):
            info["result"] = "no_document"
            run.error = "empty_body"
            return
        await run.save("output", output)
        info.update(result="completed", finalChars=len(run.answer), finalSha256=digest(run.answer.encode()))
        run.status, run.error = "completed", None
        await run.emit("delta", run.answer)
    except ProviderProblem as exc:
        if exc.http_status is not None:
            info["httpStatus"] = exc.http_status
        raise
    finally:
        if format_started is not None:
            info["seconds"] = round(time.monotonic() - format_started, 3)
        if run.status != "completed":
            run.answer = ""
            if info["result"] == "not_started":
                info["result"] = "interrupted"


async def _format_with_recovery(run: "Run", items, cap, size, window, info):
    try:
        result = await run._attempt(items, True, cap, size, omit_tools=True, buffer=True, formatting=True)
        # A terminal SSE event can carry no output at all. Retry only that
        # empty, tool-free response. Usage was already charged by attempt().
        reason = (result.get("incomplete_details") or {}).get("reason")
        if (result.get("status") != "incomplete" or reason not in (None, "provider_incomplete", "error")
                or result.get("output") or run.answer or result.get("recovery_exhausted")
                or size + cap > min(run.remaining, window) or time.monotonic() + 8 >= run.deadline
                or (run.timer and run.timer.expired())):
            return result
        await run.save("incomplete_output", [])
        info.update(retryError="provider_stream_error" if reason == "error" else "provider_incomplete", retryDelaySeconds=3)
    except ProviderProblem as exc:
        # Only transport/service failures qualify. No new search, draft,
        # provider or quality review. An interrupted response may be billed.
        transient = (exc.code in {"provider_rate_limit", "provider_stream_error", "incomplete_provider_stream"}
                     or (exc.code == "provider_network_or_status" and
                         (exc.http_status is None or exc.http_status == 408 or exc.http_status >= 500)))
        if not transient:
            raise
        if exc.code != "provider_rate_limit":
            run.remaining -= size + cap
        delay = exc.retry_after if exc.retry_after is not None else (10 if exc.code == "provider_rate_limit" else 3)
        if (size + cap > min(run.remaining, window) or
                time.monotonic() + delay + 5 >= run.deadline or
                (run.timer and run.timer.expired())):
            raise
        info["retryError"] = exc.code
        if exc.http_status is not None:
            info["retryHttpStatus"] = exc.http_status
        info["retryDelaySeconds"] = round(delay, 3)
    run.answer = ""
    await run.emit("phase", "policy_format_retry")
    await asyncio.sleep(info["retryDelaySeconds"])
    return await run._attempt(items, True, cap, size, omit_tools=True, buffer=True, formatting=True)
