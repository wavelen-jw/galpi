"""Durable, user-visible fragments of member chat answers only."""
from contextlib import aclosing
import json
import time

from fastapi import HTTPException

from .backend.store import dump, now


def stream(run):
    send = run.emit
    saved = pending = ""
    last = None
    marker = {"operation": "partial_answer"}
    if getattr(run.params, "resume_of", None):
        marker["resumeOf"] = run.params.resume_of
    context = run.params.onedit or {}
    writing = context.get("writing") or {}
    # A plain draft can be quoted as visible text, but cannot resume a
    # document operation or replay the skill's instructions on another model.
    draft = (context.get("mode") == "compose" and not writing.get("submissions")
             and (not writing or writing.get("kind") == "builtin"
                  or getattr(run.store, "plain_starter", False)))
    if draft:
        marker["operation"] = "partial_compose"
    eligible = not (run.current_input_only() or (context and not draft) or run.params.web
                    or getattr(run.store, "connector_records", None))

    async def emit(kind, value):
        nonlocal saved, pending, last
        if kind == "done":
            # finish() has already committed the authoritative answer.
            if run.access.changes and value["status"] != "completed":
                return await send(kind, value)
            if pending and value["status"] != "interrupted" and run.answer == saved + pending:
                await send("delta", pending)
            return await send(kind, value)
        if kind == "retry":
            saved = pending = ""
            last = None
        elif kind == "delta":
            pending += value
            # A confirmation must not escape before the DB commit succeeds.
            if run.access.changes:
                return
            if not pending or (last is not None and time.monotonic() - last < .25):
                return
        else:
            return await send(kind, value)

        async with run.answer_db() as db:
            db.execute("begin immediate")
            run.guard(db)
            row = db.execute("""SELECT receipts FROM turns t JOIN run_leases l ON l.turn=t.id
                WHERE t.id=? AND t.owner=? AND t.epoch=? AND t.status='running'
                  AND l.cancelled=0 AND l.expires>?""",
                (run.turn, run.owner, run.row["epoch"], now())).fetchone()
            if not row:
                raise PermissionError("turn_retired")
            receipts = json.loads(row[0])
            if getattr(run.store, "connector_records", None):
                # Public results may have arrived after a preamble. A partial
                # answer cannot be resumed without its committed snapshots.
                receipts = [r for r in receipts if r.get("operation") != marker["operation"]]
            elif eligible and not getattr(run,"active_plan",None) and not any(r.get("operation") == marker["operation"] for r in receipts):
                # A crashed run never reaches commit(). Keep its source grants
                # with the first visible text, including inherited restrictions.
                from .shared import inherit_turn
                inherit_turn(db, run)
                receipts.append(marker)
            db.execute("UPDATE turns SET answer=?,refs=?,receipts=? WHERE id=? AND owner=?",
                       (saved + pending, dump(run.evidence.refs), dump(receipts), run.turn, run.owner))
        last = time.monotonic()
        saved += pending
        if kind == "delta":
            value, pending = pending, ""
        await send(kind, value)

    return emit


def resume(db, owner, parent, request, key, epoch, blocked):
    # Trace only explicit continuation links. An unrelated interrupted parent
    # is not part of this request, even if it has the same provider and title.
    parts = []
    seen = set()
    expected = request.resume_of
    while parent and parent["id"] == expected and expected not in seen:
        marker = next((r for r in json.loads(parent["receipts"])
                       if r.get("operation") == "partial_answer"), None)
        if (not marker or expected in blocked or parent["provider"] != key
                or parent["epoch"] != epoch or parent["status"] != "interrupted"
                or not parent["answer"] or request.files != json.loads(parent["attachments"])
                or db.execute("SELECT 1 FROM withheld WHERE owner=? AND turn=?", (owner, expected)).fetchone()):
            break
        parts.append(parent["answer"])
        seen.add(expected)
        expected = marker.get("resumeOf")
        if not expected:
            return {"original_question": parent["question"],
                    "unfinished_answer": "".join(reversed(parts))}
        if expected != parent["parent"]:
            break
        parent = db.execute("SELECT * FROM turns WHERE owner=? AND id=?", (owner, expected)).fetchone()
    raise HTTPException(409, "resume_unavailable")


def prepare(frame, record):
    # The small repeated tail lets a model handle a cut inside a word, list
    # item or table row. It is removed locally before the first visible chunk.
    previous = record["unfinished_answer"]
    tail = previous[-120:]
    if "\n" in tail and len(tail.rsplit("\n", 1)[1].strip()) >= 16:
        tail = tail.rsplit("\n", 1)[1]
    frame.records.append(dict(record, join_text=tail))
    frame.question += (
        "\n원래 요청(original_question)과 지금까지 작성된 본문(unfinished_answer)을 기준으로 "
        "응답 첫머리에 연결용 끝부분(join_text)을 한 번 그대로 복사하고, 바로 뒤부터 남은 본문을 작성하세요. "
        "단어나 문장, 목록 항목, 표의 행이 끊겼다면 그 부분부터 마치세요. "
        "기존 번호와 형식을 유지하고, 이미 쓴 내용이나 별도 안내는 덧붙이지 마세요."
    )


def novel(previous, text):
    """Remove only an exact suffix/prefix match, never a paraphrase or a number."""
    if text.startswith(previous):
        return text[len(previous):]
    if len(text) < 12:
        return text
    pos = previous.find(text[:12], max(0, len(previous) - len(text)))
    while pos >= 0:
        overlap = previous[pos:]
        if text.startswith(overlap) and len(overlap.strip()) >= 12:
            return text[len(overlap):]
        pos = previous.find(text[:12], pos + 1)
    return text


async def joined(events, previous):
    """Hold the ambiguous start only. Preserve the original provider response."""
    pending = ""
    comparing = True
    async with aclosing(events) as stream:
        async for kind, value in stream:
            if comparing and kind == "delta" and isinstance(value, str):
                pending += value
                if pending in previous:
                    continue
                value = novel(previous, pending)
                comparing = False
                if not value:
                    continue
            elif comparing and kind == "response" and pending:
                rest = novel(previous, pending)
                if rest:
                    yield "delta", rest
            yield kind, value
