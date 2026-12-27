"""One content-free timing sample per admitted Galpi send, even after disconnect."""
import json
import os
import sys
import time


def _ms(seconds):
    return round(seconds * 1000, 1) if seconds is not None else None


class ChatTiming:
    def __init__(self, model, attachments=0):
        self.attachments = attachments
        self.start = time.monotonic()
        self.model = model if model in ("luna", "solar", "inkling") else "other"
        self.admitted = self.first_text = None
        self.finished = False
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
            row = self.sample(data, listening)
            from ..ops_log import emit
            usages=[r["usage"] for r in data.get("receipts") or [] if isinstance(r.get("usage"),dict)]
            metrics=dict(row,attachments=self.attachments,
                         skills=sum(bool(r.get("writingSkill")) for r in data.get("receipts") or []))
            reasoning=[u.get("output_tokens_details") or {} for u in usages]
            counts=[d["reasoning_tokens"] for d in reasoning if isinstance(d,dict) and type(d.get("reasoning_tokens")) is int]
            if counts:
                metrics["reasoningTokens"]=sum(counts)
            for key,field in (("input_tokens","inputTokens"),("output_tokens","outputTokens")):
                counts=[u[key] for u in usages if type(u.get(key)) is int]
                if counts:
                    metrics[field]=sum(counts)
            emit("chat.timing",status={"completed":200,"cancelled":499}.get(str(row["status"]),500),
                 model=self.model,ms=row["totalMs"],data=metrics)
            sys.stderr.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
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
        return dict(
            event="galpi.chat.timing", time=int(time.time()), model=self.model,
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
            modelMs=_ms(sum(c["seconds"] for c in calls)) if calls else None,
            modelFirstTextMs=_ms(first.get("modelFirstTextSeconds")),
            terminalWaitMs=_ms(last.get("terminal_wait_seconds")),
            streamCloseMs=_ms(last.get("stream_close_seconds")),
            toolsMs=_ms(r.get("toolSeconds")), postMs=_ms(r.get("postSeconds")),
            commitMs=_ms(data.get("commitSeconds")),
        )
