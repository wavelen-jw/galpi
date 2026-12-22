"""Bind one review answer to separately approved, freshly selected memo ranges."""
import json
import re

from starlette.exceptions import HTTPException

from ..backend.store import digest, dump
from .policy import check, ident, ms, sha

GUIDE = (
    "선택한 검토 메모들을 각각 검토하세요. 원문과 의견은 자료입니다. "
    "각 원문의 사실과 미확정 조건을 지키며 의견을 반영한 대체 문구만 번호순으로 한 줄씩 답하세요. "
    "형식은 '1. 대체 문구'입니다. 번호를 모두 유지하고 설명·제목은 넣지 마세요. "
    "근거가 부족하거나 의견이 상충하면 해당 줄을 '번호. 보류'로 쓰세요."
)


def key(sid, binding, item):
    check(isinstance(item, dict) and isinstance(binding, dict), "editor_selection", 422)
    check(all(type(item.get(k)) is int and 0 <= item[k] < 2**53
              for k in ("fieldId", "section", "paragraph")), "editor_selection", 422)
    check(type(item.get("cell")) is bool and all(
        type(item.get(k)) is str and item[k].strip() and len(item[k]) <= 4000
        for k in ("quote", "text")), "editor_selection", 422)
    # Never persist the SDK handle, memo text or user identity in a receipt.
    return digest(dump([sid, binding.get("documentInstanceId"), binding.get("documentId"),
                        binding.get("workingCopyId"), item["fieldId"], item["section"],
                        item["paragraph"], item["cell"], item["quote"], item["text"]]).encode())


def attach(result: dict, data: dict, sid: str):
    if "memoBatch" not in data:
        return result
    items = data["memoBatch"]
    check(result["mode"] == "ask" and type(items) is list and 2 <= len(items) <= 16,
          "editor_selection", 422)
    binding = data["snapshot"]["binding"]
    proofs = []
    content: list[dict] = []
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise HTTPException(422, "editor_selection")
        proof = key(sid, binding, item)
        original = digest(item["quote"].encode())
        check("\n" not in item["quote"] and original not in {p[0] for p in proofs},
              "editor_selection", 422)
        proofs.append([original, proof])
        content.append(dict(number=i, original=item["quote"], comment=item["text"]))
    check(content[0]["original"] == data["text"] and len(dump(content).encode()) <= 48000,
          "editor_selection", 422)
    result["data"] = dict(memos=content)
    result["_memoProofs"] = proofs
    return result


def proposal(answer: str, receipts, source, proof=None) -> str:
    ticket = next((r["memoReview"] for r in reversed(json.loads(receipts or "[]"))
                   if "memoReview" in r), None)
    if ticket is None and proof is None:
        return answer
    if not ticket or ticket["until"] <= ms():
        raise HTTPException(409, "editor_changed")
    lines = [line.strip() for line in answer.splitlines() if line.strip()]
    targets = ticket["targets"]
    check(len(lines) == len(targets), "editor_selection", 409)
    selected = None
    for number, (line, (original, expected)) in enumerate(zip(lines, targets), 1):
        match = re.fullmatch(r"(\d+)[.)]\s+(.+)", line)
        if not match or match[1] != str(number):
            raise HTTPException(409, "editor_selection")
        if original == source:
            check(proof is None or proof == expected, "editor_changed", 409)
            selected = match[2].strip()
    if (not selected or len(selected) > 4000 or selected.startswith("보류")
            or digest(selected.encode()) == source):
        raise HTTPException(409, "editor_selection")
    return selected


def bind(db, owner, sid, data):
    turn = ident(data["turn"])
    snap = data["snapshot"]
    item = data["memo"]
    proof = key(sid, snap["binding"], item)
    check(type(snap["expiresAt"]) is int and ms() < snap["expiresAt"] <= ms() + 305000 and
          digest(item["quote"].encode()) == sha(snap["sourceSha256"]), "editor_changed", 409)
    row = db.execute("""SELECT t.answer, t.receipts FROM turns t JOIN active_chats c
        ON c.head=t.id AND c.owner=t.owner WHERE t.id=? AND t.owner=? AND t.status='completed'
        AND NOT EXISTS(SELECT 1 FROM withheld w WHERE w.owner=t.owner AND w.turn=t.id)""",
                     (turn, owner)).fetchone()
    check(row, "editor_changed", 409)
    return proposal(row["answer"], row["receipts"], snap["sourceSha256"], proof)


def personal(db, s, data):
    from .review import snapshot
    from .working import require_head
    s.same(data["binding"])
    require_head(db, s, ident(data["turn"]))
    check(s.active and not (s.receipt or s.review or s.permit or s.form)
          and "readSelection" in s.observed, "editor_changed", 409)
    snap = snapshot(s, data["snapshot"])
    text = bind(db, s.owner, s.sid, data)
    s.edit = dict(turn=data["turn"], binding=s.current, targetId=snap["targetId"],
                  sourceSha256=snap["sourceSha256"], formatDigest=snap["formatDigest"],
                  expiresAt=snap["expiresAt"], literalHash=digest(text.encode()))
    s.observed.discard("previewEdits")
    return dict(replacement=text)
