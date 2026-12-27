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
    assert "미반영 6곳(미제출 3곳, 작성 중 2곳, 보완 필요 1곳)" in tracked[-1]["auto"]
    assert "2곳은 이전본 반영 중" in tracked[-1]["auto"]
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
