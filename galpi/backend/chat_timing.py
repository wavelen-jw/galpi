"""One content-free timing sample per admitted Galpi send, even after disconnect."""
from contextvars import ContextVar
import json
import os
import sys
import time


active_timing: ContextVar["ChatTiming | None"] = ContextVar("active_timing", default=None)
REASONS = frozenset("""
completed client_stop task_cancelled permissions_changed editor_changed memory_changed
time_budget token_budget max_output_tokens upstream_timeout upstream_disconnect upstream_failed
upstream_eof upstream_rate_limit upstream_protocol provider_incomplete stream_error
skill_postprocess postprocess storage_unavailable finalization_error turn_inactive
generation_error worker_interrupted empty_body provider_price_limit
editor_pre_dispatch editor_unavailable provider_route provider_stream_error content_filter unexpected_tool_call
""".split())


def outcome_status(row):
    if row["status"] in ("completed", "cancelled"):
        return 200 if row["status"] == "completed" else 499
    return {
        "provider_route": 503, "editor_unavailable": 503, "provider_stream_error": 502,
        "content_filter": 422, "unexpected_tool_call": 502,
        "provider_incomplete": 502, "upstream_failed": 502, "upstream_disconnect": 502,
        "upstream_protocol": 502, "upstream_eof": 502, "upstream_timeout": 504,
        "time_budget": 504, "provider_price_limit": 503, "upstream_rate_limit": 429,
        "permissions_changed": 403, "memory_changed": 409, "editor_changed": 409,
        "max_output_tokens": 422, "token_budget": 422,
    }.get(row["termination"], 500)


def failure_reason(exc):
    import asyncio
    import httpx
    import openai
    from .runtime import ProviderFailure
    if isinstance(exc, asyncio.CancelledError):
        return "task_cancelled"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, openai.APITimeoutError)):
        return "upstream_timeout"
    if isinstance(exc, (httpx.TransportError, ConnectionError, openai.APIConnectionError)):
        return "upstream_disconnect"
    if isinstance(exc, openai.RateLimitError):
        return "upstream_rate_limit"
    from ..core.solar import ProviderProblem
    if isinstance(exc, ProviderProblem):
        return {"provider_rate_limit":"upstream_rate_limit", "incomplete_provider_stream":"upstream_eof",
                "provider_route_mismatch":"provider_route", "provider_returned_different_model":"provider_route",
                "provider_stream_error":"provider_stream_error"}.get(exc.code, "upstream_failed")
    if isinstance(exc, (ProviderFailure, openai.APIStatusError)):
        return "upstream_failed"
    if isinstance(exc, PermissionError):
        return "permissions_changed"
    if isinstance(exc, RuntimeError) and exc.args == ("stream_interrupted",):
        return "upstream_eof"
    if isinstance(exc, RuntimeError) and exc.args in (("events_after_end",), ("invalid_response",), ("invalid_text_delta",)):
        return "upstream_protocol"
    return "stream_error"


def _ms(seconds):
    return round(seconds * 1000, 1) if seconds is not None else None


class ChatTiming:
    def __init__(self, model, attachments=0):
        self.attachments = attachments
        self.start = time.monotonic()
        self.model = model if model in ("luna", "solar", "inkling") else "other"
        self.admitted = self.first_text = None
        self.finished = False
        self.failure: str | None = None
        self.fallback = []
        self.draft_started = self.format_started = None

    def admit(self):
        self.admitted = time.monotonic()

    def event(self, kind, data, listening):
        if self.finished:
            return
        if kind == "phase":
            if data == "policy_content" and self.draft_started is None:
                self.draft_started = time.monotonic()
            if data == "policy_format" and self.format_started is None:
                self.format_started = time.monotonic()
            return
        if kind == "delta" and self.first_text is None and data and data.strip():
            self.first_text = time.monotonic() - self.start
        if kind != "done":
            return
        self.finished = True
        if os.getenv("GALPI_CHAT_TIMING", "1") == "0":
            return
        # Never serialize a request, a provider key, an exception or a receipt.
        # Even provider response ids and content digests are deliberately absent.
        try:
            if not data.get("receipts") and self.fallback:
                data = dict(data, receipts=self.fallback)
            row = self.sample(data, listening)
            from ..ops_log import emit
            usages=[r["usage"] for r in data.get("receipts") or [] if isinstance(r.get("usage"),dict)]
            metrics=dict(row,attachments=self.attachments,
                         skills=sum(bool(r.get("writingSkill")) for r in data.get("receipts") or []))
            reasoning=[u.get("output_tokens_details") or {} for u in usages]
            counts=[d["reasoning_tokens"] for d in reasoning if isinstance(d,dict) and type(d.get("reasoning_tokens")) is int]
            if counts:
                metrics["reasoningTokens"]=sum(counts)
            for key,field in (("input_tokens","inputTokens"),("output_tokens","outputTokens"),("total_tokens","totalTokens")):
                counts=[u[key] for u in usages if type(u.get(key)) is int]
                if counts:
                    metrics[field]=sum(counts)
            emit("chat.timing",status=outcome_status(row),
                 model=self.model,ms=row["totalMs"],data=metrics)
            sys.stderr.write(json.dumps(metrics, separators=(",", ":"), allow_nan=False) + "\n")
        except (OSError, TypeError, ValueError, AttributeError, OverflowError):
            # A closed log sink or a malformed optional metric cannot break SSE.
            pass

    def sample(self, data, listening):
        end = time.monotonic()
        receipts = data.get("receipts") or []
        r = receipts[-1] if receipts else {}
        calls = [c for c in receipts if "modelStartSeconds" in c]
        first = calls[0] if calls else {}
        last = calls[-1] if calls else {}
        status = data.get("status")
        if status not in ("completed", "failed", "cancelled", "incomplete", "interrupted"):
            status = "unknown"
        error = data.get("error")
        reason = self.failure or last.get("failureReason")
        stage = next((i for i,c in enumerate(receipts) if c.get("operation")=="policy_format"), None)
        formatted = [c for c in receipts[stage+1:] if "modelStartSeconds" in c] if stage is not None else []
        if status == "completed":
            reason = "completed"
        elif error == "time_budget":
            # Legacy clients receive the same error for local and network deadlines.
            reason = "upstream_timeout" if reason == "upstream_timeout" else "time_budget"
        elif error in ("provider_price_limit","provider_incomplete","editor_changed","permissions_changed","memory_changed","token_budget","max_output_tokens","empty_body"):
            reason = error
        elif status == "cancelled":
            reason = "client_stop" if error == "stopped" else "task_cancelled"
        elif error in ("provider_route_or_model_unavailable","approved_zdr_route_or_capability_unavailable",
                       "provider_route_mismatch","provider_returned_different_model"):
            reason = "provider_route"
        elif error in ("document_editor_unavailable","policy_format_unavailable"):
            reason = "editor_unavailable"
        elif error in ("content_filter", "unexpected_tool_call"):
            reason = error
        elif error == "error" and last.get("incomplete_reason") == "error":
            reason = "provider_stream_error"
        elif status == "incomplete" and stage is not None and not formatted and not reason:
            reason = "editor_pre_dispatch"
        elif status == "incomplete" and not reason:
            reason = "provider_incomplete"
        elif status == "interrupted" and not reason:
            reason = "worker_interrupted"
        reports = sum(isinstance(c.get("usage"),dict) and all(type(c["usage"].get(k)) is int
                      and c["usage"][k]>=0 for k in ("input_tokens","output_tokens")) for c in calls)
        return dict(
            event="galpi.chat.timing", time=int(time.time()), model=self.model,
            termination=reason if isinstance(reason,str) and reason in REASONS else "generation_error",
            formatCalls=len(formatted), formatHttp=receipts[stage].get("httpStatus") if stage is not None else None,
            usageReports=reports, missingUsage=len(calls)-reports,
            status=status, detached=not listening, totalMs=_ms(end - self.start),
            draftMs=_ms((self.format_started or end) - self.draft_started if self.draft_started is not None else None),
            formatMs=_ms(end - self.format_started if self.format_started is not None else None),
            admissionMs=_ms(self.admitted - self.start if self.admitted is not None else None),
            firstTextMs=_ms(self.first_text),
            setupMs=_ms(r.get("setupSeconds")), contextMs=_ms(r.get("contextSeconds")),
            memoryReadMs=_ms(r.get("memoryReadSeconds")), profileMs=_ms(r.get("profileSeconds")),
            vectorMs=_ms(r.get("queryVectorSeconds")), documentsMs=_ms(r.get("documentSearchSeconds")),
            vectorQueueMs=_ms(r.get("queryQueueSeconds")), vectorEncodeMs=_ms(r.get("queryEncodeSeconds")),
            vectorReused=r.get("queryCacheHit") if type(r.get("queryCacheHit")) is bool else None,
            vectorCold=r.get("queryModelCold") if type(r.get("queryModelCold")) is bool else None,
            vectorMajorFaults=r.get("queryMajorFaults") if type(r.get("queryMajorFaults")) is int else None,
            historyMs=_ms(r.get("historySearchSeconds")), searchMs=_ms(r.get("sourceSearchSeconds")),
            prepMs=_ms(first.get("modelStartSeconds")), calls=len(calls),
            interruptedCalls=sum(c.get("operation") == "stream_interrupted" for c in calls),
            modelMs=_ms(sum(c.get("seconds",0) for c in calls)) if calls else None,
            modelFirstTextMs=_ms(first.get("modelFirstTextSeconds")),
            terminalWaitMs=_ms(last.get("terminal_wait_seconds")),
            streamCloseMs=_ms(last.get("stream_close_seconds")),
            toolsMs=_ms(r.get("toolSeconds")), postMs=_ms(r.get("postSeconds")),
            commitMs=_ms(data.get("commitSeconds")),
        )
