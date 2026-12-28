"""Same-edition and historical comparisons use local evidence, independently of the model."""

import pytest

from galpi import collection_briefing as brief


def item(key, value, rev=1, unit="억원", label="집행액"):
    return dict(
        target=key,
        applied=f"{key}-v{rev}",
        source=f"{key}-s{rev}",
        hash=f"{key}-h{rev}",
        name="같은 이름",
        amounts=[(label, value, unit)],
        cases=0,
    )


def test_decimal_net_reconciles_same_named_agencies_and_exclusions():
    old = [item("u", "25.3"), item("v", "1"), item("w", "12.5")]
    current = [item("u", "25.3"), item("z", "0.1"), item("v", "2.2", rev=2)]
    task = dict(
        baseline=old, instruction="", total=4, requested=100, deadline="2026-01-01"
    )
    delta = brief.movement(task, current)
    assert delta["counts"] == dict(added=1, revised=1, removed=1)
    assert delta["before"] == "38.8억원" and delta["after"] == "27.6억원"
    assert delta["net"] == "11.2억원 감소"
    assert delta["parts"] == dict(
        added="0.1억원 증가", revised="1.2억원 증가", removed="12.5억원 감소"
    )
    assert delta["corrections"] == [("같은 이름", "1억원", "2.2억원")]
    assert delta["grid"] == [
        ["구분", "직전 확정본", "현재", "증감"],
        ["기존 2곳", "26.3억원", "27.5억원", "+1.2억원"],
        ["추가 1곳", "—", "0.1억원", "+0.1억원"],
        ["제외 1곳", "12.5억원", "—", "-12.5억원"],
        ["합계", "38.8억원", "27.6억원", "-11.2억원"],
    ]
    task["movement"] = delta
    permitted = {r["source"] for r in old + current}
    stage = brief.evidence(task, current, permitted)
    assert stage["M1Change"]["parts"] == delta["parts"]
    assert (
        "같은 이름" not in str(stage)
        and not stage["appliedAll"]
        and stage["outstanding"] == 1
    )
    assert "M1Change" not in brief.evidence(
        task, current, permitted - {old[1]["source"]}
    )


def test_current_value_and_delta_are_bound_to_the_correct_agency_and_field():
    old = [item("u", "2"), item("v", "0")]
    current = [dict(item(k, "7", 2), agency=ref) for k, ref in (("u", "A1"), ("v", "A2"))]
    change = brief.movement(dict(baseline=old, instruction=""), current)
    data = dict(
        agencies={"A1": {"values": {"A1_1": "집행액", "A1_2": "잔액"}}, "A2": {"values": {"A2_1": "집행액"}}},
        slots={"A1_1": "7억원", "A1_2": "7억원", "A2_1": "7억원"},
    )
    assert brief.current_refs(change, current, data) == ["M1", "A1_1"]


@pytest.mark.parametrize("cause", ["amounts", "label", "unit", "partial", "missing"])
def test_no_unverified_delta_when_coverage_or_metric_changes(cause):
    before = [item("u", "2"), item("v", "1")]
    current = [item("u", "2"), item("v", "0", rev=2)]
    if cause == "amounts":
        del before[1]["amounts"]
    if cause == "label":
        before[1]["amounts"] = [("배정액", "230", "억원")]
    if cause == "unit":
        before[1]["amounts"] = [("집행액", "200", "원")]
    if cause == "partial":
        current[1]["amounts"] = []
    if cause == "missing":
        before[1]["amounts"] = []
    delta = brief.movement(dict(baseline=before, instruction=""), current)
    assert delta == dict(counts=dict(added=0, revised=1, removed=0))
    assert brief.comparison(delta)[0] == "직전 확정본 대비 정정 1곳"


def test_zero_and_multiple_rows_are_not_missing_and_matching_counts_are_not_identity():
    current = [item("u", "0"), item("v", "1")]
    current[1]["amounts"].append(("집행액", "3", "억원"))
    task = dict(baseline=current, instruction="")
    assert brief.movement(task, list(reversed(current))) is None
    revised = [item("u", "4", 2), item("v", "0", 2)]
    delta = brief.movement(task, revised)
    assert delta["counts"]["revised"] == 2
    assert delta["net"] == "증감 없음"
    assert len(delta["corrections"]) == 2
    assert "grid" not in delta


def test_table_and_compact_rendering_share_evidence_and_omit_empty_actions():
    from galpi.collection_report import manuscripts, overlay

    facts = [item("a", "2", 2), item("b", "3")]
    change = brief.movement(dict(baseline=[item("a", "1")], instruction=""), facts)
    task = dict(workload=dict(missing=0, editing=0, incomplete=0, held=0), movement=change)
    rows = [dict(id="analysis", section="집행 실적", auto="집행액 5억원", short="집행액 5억원")]
    draft = brief.integrate(task, rows)
    assert brief.integrate(task, draft) == draft
    full, compact, *_ = list(manuscripts("공사", overlay(draft, {})))
    assert "| 합계 | 1억원 | 5억원 | +4억원 |" in full[0]
    assert "향후 조치" not in full[0] and "직전 확정본(" not in full[0]
    assert "같은 이름 1억원 → 2억원" in full[0] and "같은 이름 1억원 → 2억원" in compact[0]
    rows[0]["presentation"] = "{변동요약}"
    assert "grid" not in brief.integrate(task, rows)[1]
    edits = {"comparison": dict(text="담당자 검토 문구", base=draft[1]["auto"])}
    changed, _ = next(manuscripts("공사", overlay(draft, edits)))
    assert "담당자 검토 문구" in changed and "| 합계" not in changed


def test_refreshing_local_status_does_not_duplicate_counts_or_pin_an_outdated_warning():
    rows = [
        dict(
            id="overview",
            section="조사 개요",
            auto="목적",
            raw="목적",
            signature="proof",
        )
    ]
    task = dict(workload=dict(missing=3, editing=2, incomplete=1, held=2))
    tracked = brief.integrate(task, rows)
    assert "미반영 6곳(미제출 3곳, 작성 중 2곳, 보완 필요 1곳)" in tracked[1]["auto"]
    assert "2곳은 이전본 반영 중" in tracked[1]["auto"]
    assert tracked[2]["id"] == "followup" and tracked[2]["section"] == "제출 현황"
    assert brief.integrate(task, tracked) == tracked
    task["workload"] = dict(missing=0, editing=0, incomplete=0, held=0)
    updated = brief.integrate(task, tracked)
    assert len(updated) == 1 and updated[0]["signature"] == "proof"
    assert "workload" not in rows[0]


def test_deadline_respects_writing_date_without_replacing_the_original_cutoff():
    facts = [item("u", "100")]
    task = dict(requested=100, total=2, deadline="2026-01-01", writingDay="2026-01-01")
    assert not brief.evidence(task, facts, set())["pastDeadline"]
    assert brief.evidence(dict(task, writingDay="2026-01-02"), facts, set())["pastDeadline"]
    assert task["requested"] == 100
