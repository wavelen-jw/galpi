"""Local proposal and selection checks. The user still approves a valid preview separately."""
import pytest

from galpi.backend.store import digest, dump
from galpi.onedit.policy import ms
from galpi.onedit.working import finish
from tests.core.test_app import send
from tests.galpi.test_onedit import api, isolated, create, post


def directory(*lines, more=False, start=1):
    entries = [dict(ref=f"F{n + 1}", kind="body", ordinal=start + n) for n in range(len(lines))]
    originals = {e["ref"]: text for e, text in zip(entries, lines) if text is not None}
    return dict(data=dict(scope={"body": dict(start=start, more=more)}, entries=entries),
                _original=originals, _known=set(originals), _ticket={})


def propose(context, request, ref, text, *, valid):
    answer = finish(context, dump(dict(ref=ref, replacement=text)), request)
    if valid:
        assert answer == text
        assert context["_ticket"]["target"]["ref"] == ref
        assert context["_ticket"]["replacement"] == text
    else:
        assert answer is None
        assert not context["_ticket"]


@pytest.mark.parametrize("ref,replacement,valid", [
    ("F1", "협력기관 18곳", True),
    ("F1", "협력기관 18곳 확정", False),
    ("F1", "협력기관 18명", False),
    ("F1", "협력기관  18곳", False),
    ("F1", "협력기관 19곳", False),
    ("F2", "운영비는 18억원", False),
    ("F2", "운영비는 확정", False),
])
def test_one_numeric_change_cannot_rewrite_status_unit_or_other_paragraph(ref, replacement, valid):
    q = "확인한 기관 수만 반영해. 필요할 때 그 숫자만 고쳐 줘."
    ctx = directory("협력기관 19곳", "운영비는 미정")
    propose(ctx, q, ref, replacement, valid=valid)


@pytest.mark.parametrize("q,ref,replacement,valid", [
    ("숫자만 고쳐 줘.", "F1", "목표 25%", False),
    ("F1의 숫자만 고쳐 줘.", "F1", "목표 25%", True),
    ("F1의 숫자만 고쳐 줘.", "F2", "실적 25%", False),
    ("본문 7번째 문단의 수치만 고쳐 줘.", "F1", "목표 25%", True),
    ("본문 7번째 문단의 수치만 고쳐 줘.", "F2", "실적 25%", False),
    ("본문 7번째 문단의 숫자만 25%로 바꿔.", "F1", "목표 28%", False),
    ("F2만 다시 써 줘.", "F1", "목표 25%", False),
    ("목표와 실적을 보고 문장을 다듬어 줘.", "F2", "실적은 30%로 집계", True),
])
def test_working_refs_are_distinct_from_document_ordinals(q, ref, replacement, valid):
    propose(directory("목표 30%", "실적 30%", start=7), q, ref, replacement, valid=valid)


@pytest.mark.parametrize("row,column,valid", [(2, 3, True), (3, 3, False), (2, 4, False)])
def test_cell_location_is_not_its_directory_index(row, column, valid):
    ctx = directory("운영비 31만원")
    ctx["data"]["scope"]["cell"] = ctx["data"]["scope"].pop("body")
    ctx["data"]["entries"][0].update(kind="cell", cell=dict(row=row, column=column))
    propose(ctx, "표 2행 3열의 금액만 수정해.", "F1", "운영비 33만원", valid=valid)


def test_same_location_in_multiple_tables_requires_explicit_reference():
    ctx = directory("운영비 31만원", "교육비 32만원")
    ctx["data"]["scope"]["cell"] = ctx["data"]["scope"].pop("body")
    for row in ctx["data"]["entries"]:
        row.update(kind="cell", cell=dict(row=2, column=3))
    q = "표 2행 3열의 금액만 수정해."
    propose(ctx, q, "F1", "운영비 33만원", valid=False)
    propose(ctx, "F1의 " + q, "F1", "운영비 33만원", valid=True)


@pytest.mark.parametrize("q,ref,replacement,valid", [
    ("30%만 25%로 변경해 줘.", "F1", "목표 25%, 실적 28%", True),
    ("30%를 25%로만 바꿔 줘.", "F1", "목표 25%, 실적 28%", True),
    ("30%를25%로만 바꿔 줘.", "F1", "목표 25%, 실적 26%", False),
    ("30%를 25%로만 바꿔 줘.", "F2", "문구 확정", False),
    ("30%만 25%로 변경해 줘.", "F1", "목표 25%, 실적 26%", False),
    ("30%만 25%로 변경해 줘.", "F1", "목표 27%, 실적 28%", False),
    ("30%만 25%로 변경해 줘.", "F2", "문구 확정", False),
    ("30%를 25%로 바꿔. 수치만.", "F1", "목표 25%, 실적 28%", True),
    ("‘문구’만 수정해 줘.", "F2", "표현 검토", True),
    ("‘문구’만 수정해 줘.", "F2", "표현 확정", False),
    ("‘문구’만 ‘표현’으로 바꿔 줘.", "F2", "표현 검토", True),
    ("‘문구’만 ‘표현’으로 바꿔 줘.", "F2", "표현 확정", False),
    ("'문구'를 '표현'으로 바꿔. 이 문구만 수정해.", "F2", "문구 확정", False),
    ('"문구"만 "표현"으로 바꿔 줘.', "F1", "목표 25%, 실적 28%", False),
])
def test_literal_whole_paragraph_check(q, ref, replacement, valid):
    propose(directory("목표 30%, 실적 28%", "문구 검토"), q, ref, replacement, valid=valid)


@pytest.mark.parametrize("other", ["배정 9건", None])
def test_incomplete_or_ambiguous_directory_cannot_choose_occurrence(other):
    q = "9건을 7건으로 수정해. 숫자만 바꿔 줘."
    propose(directory("실적 9건", other), q, "F1", "실적 7건", valid=False)
    propose(directory("실적 9건", more=True), q, "F1", "실적 7건", valid=False)


@pytest.mark.parametrize("text,valid", [
    ("수량 1,025개", True),
    ("수량 1,025개 확정", False),
    ("수량 1,025원", False),
])
def test_direct_selection_checks_diff_before_issuing_preview_authority(api, text, valid):
    sid, gate, binding = create(api)
    assert gate("captureSelection", binding=binding) and gate("readSelection", binding=binding)
    original = "수량 1,000개"
    snap = dict(snapshotId="s1", targetId="t1", binding=binding, selectionRevision=2,
                start=0, end=len(original), expiresAt=ms()+60000,
                sourceSha256=digest(original.encode()), formatDigest=digest(b"format"))
    selection = dict(sessionId=sid, binding=binding, mode="edit", snapshot=snap, text=original, transfer=True)
    api.model.replies = [text]
    send(api, api.chat, "선택한 곳의 숫자만 고쳐 줘.", onedit=selection)
    assert gate("previewEdits", binding=binding)
    preview = dict(proposalId="test", previewDigest="b"*64, expiresAt=ms()+50000,
                   before=original, after=text,
                   **{k: snap[k] for k in ("targetId", "sourceSha256", "formatDigest")})
    res = post(api, "review", sessionId=sid, binding=binding, kind="edit", preview=preview)
    assert res.is_success == valid
    if not valid:
        assert res.status_code == 409 and res.json()["detail"] == "editor_selection"
    assert not gate("applyProposal", binding=binding)
