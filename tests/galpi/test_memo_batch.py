"""No document bytes, live credentials or vendor requests in this suite."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from starlette.exceptions import HTTPException

from galpi.backend.store import dump
from galpi.onedit import memo_batch as batch
from galpi.team_link import Link


def item(n):
    return dict(section=0, paragraph=n, cell=False, fieldId=n, text=f"의견 {n}", quote=f"기존 {n}")


def ticket():
    data = dict(snapshot={"binding": {"documentInstanceId": "one"}},
                memoBatch=[item(1), item(2)], text="기존 1")
    ctx = batch.attach({"mode": "ask"}, data, "session")
    targets = ctx["_memoProofs"]
    assert "의견" not in dump(targets) and "기존" not in dump(targets)
    assert "fieldId" not in dump(ctx["data"])
    return targets, dump([dict(memoReview=dict(targets=targets, until=batch.ms() + 2000))])


def test_batch_review_bound_to_memo_and_document():
    ((source, proof), (second, other)), receipts = ticket()
    text = "1. 수정 문장\n2. 보류"
    assert batch.proposal(text, receipts, source, proof) == "수정 문장"
    for original, key in [(source, other), (second, other),
                          (source, batch.key("new", {"documentInstanceId": "one"}, item(1))),
                          (source, batch.key("session", {"documentInstanceId": "two"}, item(1))),
                          (source, batch.key("session", {"documentInstanceId": "one"},
                                             dict(item(1), text="바꾼 의견")))]:
        with pytest.raises(HTTPException):
            batch.proposal(text, receipts, original, key)
    assert batch.proposal(text, "[]", source) == text


@pytest.mark.parametrize("answer", ["1. A", "2. A\n1. B", "1. A\n1. B", "1. A\n2. B\n추가 설명",
                                    "1. 기존 1\n2. B", "1. 보류\n2. B"])
def test_ambiguous_answer(answer):
    ((source, proof), _), receipts = ticket()
    with pytest.raises(HTTPException):
        batch.proposal(answer, receipts, source, proof)


def test_expired_ticket_and_duplicate_targets():
    ((source, proof), _), _ = ticket()
    with pytest.raises(HTTPException):
        batch.proposal("1. 적용", dump([dict(memoReview=dict(until=0))]), source, proof)
    for items in ([item(1)], [item(1), item(1)], [item(n) for n in range(17)]):
        with pytest.raises(HTTPException):
            batch.attach({"mode": "ask"}, {"snapshot": {"binding": {}}, "memoBatch": items}, "sid")


@pytest.mark.parametrize("code", ["OPEN_UNSUPPORTED_CONTENT", "OPEN_RESOURCE_LIMIT", "OPEN_INVALID_IMAGE",
                                  "OPEN_CHECK_FAILED", "OPEN_DUPLICATE_ENTRY", "untrusted details"])
def test_link_reports_only_known_refusals(monkeypatch, code):
    async def reject(*args, **kwargs):
        return httpx.Response(422, content=code.encode())
    monkeypatch.setattr(httpx.AsyncClient, "post", reject)
    link = SimpleNamespace(nodes={"test": ("http://localhost", "")}, ssl_context=True)
    with pytest.raises(HTTPException) as err:
        asyncio.run(Link.post(link, "/shared/start", "example", node="test"))
    assert err.value.status_code == 422
    assert err.value.detail == (code if code.startswith("OPEN_") else "link_unavailable")
