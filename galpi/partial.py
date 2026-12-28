"""Durable, user-visible fragments of member chat answers only."""
import json
import time

from fastapi import HTTPException

from .backend.store import dump, now


def stream(run):
    send = run.emit
    saved = pending = ""
    last = None
    eligible = not (run.current_input_only() or run.params.onedit or run.params.web
                    or getattr(run.store, "connector_records", None))

    async def emit(kind, value):
        nonlocal saved, pending, last
        if kind == "done":
            # finish() has already committed the authoritative answer.
            if pending and value["status"] != "interrupted" and run.answer == saved + pending:
                await send("delta", pending)
            return await send(kind, value)
        if kind == "retry":
            saved = pending = ""
            last = None
        elif kind == "delta":
            pending += value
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
            if eligible and not any(r.get("operation") == "partial_answer" for r in receipts):
                receipts.append({"operation": "partial_answer"})
            db.execute("UPDATE turns SET answer=?,refs=?,receipts=? WHERE id=? AND owner=?",
                       (saved + pending, dump(run.evidence.refs), dump(receipts), run.turn, run.owner))
        last = time.monotonic()
        saved += pending
        if kind == "delta":
            value, pending = pending, ""
        await send(kind, value)

    return emit


def resume(db, owner, parent, request, key, epoch):
    # Never reconstruct provider state, tool calls or editor selections from
    # the earlier attempt. Only the current, still-authorized head can be used.
    if (not parent or parent["id"] != request.resume_of or parent["provider"] != key
            or parent["epoch"] != epoch or parent["status"] != "interrupted"
            or not parent["answer"] or request.files != json.loads(parent["attachments"])
            or not any(r.get("operation") == "partial_answer" for r in json.loads(parent["receipts"]))
            or db.execute("SELECT 1 FROM withheld WHERE owner=? AND turn=?", (owner, parent["id"])).fetchone()):
        raise HTTPException(409, "resume_unavailable")
    return {"original_question": parent["question"], "unfinished_answer": parent["answer"]}
