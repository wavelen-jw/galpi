"""Synthetic history only. Check the serialized view and its original read addresses."""

import pytest

from galpi.backend.history import extract_range
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.continuity import _digest, fit
from galpi.core.context import Exchange, flatten


def history(turns):
    questions = [
        "개선 과제를 작성해 줘.",
        "심의회는 빼 줘. 참여자가 시험 순서를 정하고 운영자와 함께 효과를 확인해 줘.",
        "앞의 기준으로 나머지도 다듬어 줘.",
        "항목을 한 줄씩 줄여 줘.",
    ]
    result = []
    for n in range(1, turns):
        source = f"T{n:032d}"
        question = questions[n - 1] if n <= len(questions) else f"표현을 간결하게 바꿔 줘 {n}"
        answer = ("일정과 적용 범위는 향후 논의를 통해 결정한다. " * 40)[:1000]
        result.append(Exchange(source, question, answer, records=[{"turn": source}]))
    return [*result, Exchange("Tnow", "개선 과제를 문서로 정리해 줘.", None)]


def check_quotes(summary, sources):
    for item in summary:
        for key, field in (("user", "question"), ("assistant_draft", "answer")):
            if key in item:
                source, address = item[key]["read"].split("@")
                read = extract_range(sources[source], address)
                assert source == item["turn"] and read["role"] == field
                assert read["body"] == item[key]["quote"]


@pytest.mark.parametrize("turns,budget", [(5, 3000), (15, 8000), (30, 16000)])
def test_unmarked_request_survives_eviction_without_becoming_a_decision(turns, budget):
    frames = history(turns)
    originals = {f.source: dict(question=f.question, answer=f.answer) for f in frames}
    second = frames[1].source
    kept, audit = fit(frames, budget, None, as_frames=True)
    assert second not in {f.source for f in kept}
    assert audit["omitted_turns"] and limits(flatten(kept)) <= budget
    assert kept[-1].question == originals["Tnow"]["question"]
    record, = (r for r in kept[-1].records if "earlier_turn_summary" in r)
    summary = record["earlier_turn_summary"]
    assert record["excerpts_only"]
    check_quotes(summary, originals)
    item, = (r for r in summary if r["turn"] == second)
    assert set(item) == {"turn", "user"}
    assert item["user"]["quote"] == originals[second]["question"]


def test_no_summary_for_intact_or_unaddressable_user_text():
    frames = history(5)
    original = flatten(frames)
    items, audit = fit(frames, limits(original), None)
    assert items == original and "summary" not in audit

    frames = history(15)
    private = frames[1]
    private.addressable = False
    private.records.clear()
    items, audit = fit(frames, 8000, None)
    assert audit["omitted_turns"] and "summary" in audit
    assert private.source not in dump(items) and private.question not in dump(items)


def digest(originals, room, target=None):
    kept = [Exchange("Tnow", "문안을 좁혀 줘.", None)]
    before = limits(flatten(kept))
    count = _digest(kept, originals, room, target)
    assert limits(flatten(kept)) - before <= room
    summary = kept[0].records[0]["earlier_turn_summary"] if count else []
    assert len(summary) == count
    check_quotes(summary, {t: dict(question=q, answer=a) for t, q, a, *_ in originals})
    return summary


@pytest.mark.parametrize("room,expected", [(400, []), (1024, ["Tb"]), (1800, ["Ta", "Tb"])])
def test_restore_drafts_in_rank_order_after_questions(room, expected):
    originals = [("Ta", "두 부서가 함께 점검해 줘.", "가" * 300, False, []),
                 ("Tb", "참여자는 순서를 정해 줘.", "나" * 300, False, [])]
    summary = digest(originals, room)
    assert [r["turn"] for r in summary if "user" in r] == ["Ta", "Tb"]
    assert [r["turn"] for r in summary if "assistant_draft" in r] == expected


def test_recent_draft_match_beats_older_match_and_later_unrelated_request():
    originals = [("Told", "일부만 바꿔 줘.", "문안을 제시", False, []),
                 ("Trecent", "같이 바꿔 줘.", "문안을 보완", False, []),
                 ("Tnext", "다시 써 줘.", "별도 작업", False, [])]
    item, = digest(originals, 400)
    assert item["turn"] == "Trecent"
    assert item["assistant_draft"]["quote"] == "문안을 보완"


def test_oversized_draft_does_not_hide_explicit_user_correction():
    originals = [("Tedit", "운영자가 함께 판단해 줘.", "가" * 500, True, []),
                 ("Tnext", "다시 써 줘.", "문안을 수정", False, [])]
    item, = digest(originals, 330)
    assert item["user_marked_correction"] and "assistant_draft" not in item
    assert item["user"]["quote"] == originals[0][1]


@pytest.mark.parametrize("start,room", [(0, 400), (1, 350), (2, 400), (3, 400), (4, 400)])
def test_higher_priority_source_precedes_a_later_ordinary_request(start, room):
    choice = {"user_choice": "adopt", "side": "answer", "span": [0, 2]}
    originals = [
        ("Ttarget", "문장을 보완해 줘.", "짧은 초안", False, []),
        ("Tchoice", "문장을 보완해 줘.", "짧은 초안", False, [choice]),
        ("Twork", "문장을 보완해 줘.", "짧은 초안", False, [{"current_work_record": "m1"}]),
        ("Tmark", "문장을 보완해 줘.", "짧은 초안", True, []),
        ("Thit", "대상을 정리해 줘.", "문안을 수정", False, []),
        ("Tlast", "다시 써 줘.", "예시", False, []),
    ]
    item, = digest(originals[start:], room, target="Ttarget")
    assert item["turn"] == originals[start][0]
    if start == 1:
        selected, = item["user_choices"]
        assert selected["quote"] == "짧은" and selected["read"] == "Tchoice@answer:0-2"
    if start == 3:
        assert item["user_marked_correction"]
    if start == 4:
        assert item["assistant_draft"]["quote"] == "문안을 수정"


def test_escaped_multibyte_quotes_stay_inside_wire_budget():
    originals = [("T1", '한글"\\\n' * 50, '🙂"\\\n' * 80, False, [])]
    assert not digest(originals, 199)
    for room in range(200, 3000, 31):
        digest(originals, room)
    item, = digest(originals, 3000)
    assert "user" in item and "assistant_draft" in item
