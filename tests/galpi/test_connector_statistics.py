"""Calculation contract independent of connector transport, DB and model."""
from decimal import Decimal, localcontext
from hashlib import sha256
import json

import pytest

from galpi.connector_statistics import summarize


def row(subject, period, value, *, page=1, unit="명", indicator="인구", source="통계국"):
    return dict(subject=subject, period=period, value=value, unit=unit, indicator=indicator, source=source, page=page)


def calculate(rows, group="series"):
    return summarize(rows, group, pages=2, conditions="지역 A, B")


def test_series_uses_first_and_last_valid_period_and_keeps_raw_evidence():
    rows = [row("A", "2024", None), row("A", "2023", "1,000"), row("B", "2021", 0),
            row("A", "2022", 800, page=2), row("B", "2023", 1, page=2), row("A", "2021", 1200, page=2)]
    result = calculate(iter(rows))
    body, stats = result["body"], result["statistics"]
    assert "대상별 추이 · 지역 A, B" in body
    assert "전체 6건 · 2페이지 · 유효 5건 · 결측 1건" in body
    assert "A | 3 | 1 | 2021=1200 | 2023=1000 | -200 | -16.67 | 1000 | 2022=800 | 2021=1200" in body
    assert "B | 2 | 0 | 2021=0 | 2023=1 | 1 | — | 0.5 | 2021=0 | 2023=1" in body
    assert calculate(reversed(rows))["body"] == body
    assert (stats["count"], stats["missing"], stats["pages"]) == (6, 1, 2)
    table, = stats["tables"]
    assert body.startswith(stats["caption"])
    assert table["label"] == "통계국 · 인구 · 단위 명"
    assert " | ".join(table["columns"]) in body
    assert len(table["rows"]) == 2 and all(" | ".join(r) in body for r in table["rows"])
    assert stats["columns"] == ["출처", "지표", "대상", "시점", "값", "단위", "페이지"]
    assert stats["rows"][0] == ["통계국", "인구", "A", "2024", "", "명", "1"]
    assert stats["rows"][1][4] == "1000"
    assert stats["rows"][-1] == ["통계국", "인구", "A", "2021", "1200", "명", "2"]
    data = json.dumps([stats["columns"], stats["rows"]], ensure_ascii=False, separators=(",", ":"))
    assert stats["digest"] == sha256(data.encode()).hexdigest()


def test_period_uses_exact_decimal_sum_unweighted_mean_and_consistent_ties():
    rows = [row("Z", "2020-02", 0.1), row("B", "2020-02", "0.1"),
            row("C", "2020-02", Decimal("2E-1")), row("D", "2020-02", None), row("A", "2020-03", None)]
    assert "2020-02 | 3 | 1 | 0.4 | 0.133333 | B=0.1 | C=0.2" in calculate(rows, "period")["body"]
    assert "2020-03 | 0 | 1 | — | — | — | —" in calculate(rows, "period")["body"]
    assert "A | 0 | 1 | — | — | — | — | — | — | —" in calculate(rows)["body"]
    assert "Z | 1 | 0 | 2020-02=0.1 | 2020-02=0.1 | — | — |" in calculate(rows)["body"]


def test_large_numbers_do_not_lose_small_changes_and_half_up_is_explicit():
    rows = [row("A", "2020", "999999999999999999999999999999.000001"),
            row("A", "2021", "999999999999999999999999999999.000002"),
            row("B", "2020", 800), row("B", "2021", 801)]
    with localcontext() as ctx:
        ctx.prec = 4
        body = calculate(rows)["body"]
    assert " | 0.000001 | 0 | 999999999999999999999999999999.000002 | " in body
    assert " | 1 | 0.13 | 800.5 | " in body


def test_keep_units_indicators_and_sources_separate():
    rows = [row("A", "2022", 5), row("A", "2022", 0.5, unit="천 명"), row("A", "2022", 8, indicator="가구"),
            row("B", "2022", 9, source="시청")]
    body = calculate(rows, "period")["body"]
    assert body.count("2022 | 1 | 0 |") == 4
    for line in ["통계국 · 인구 · 단위 명", "통계국 · 가구 · 단위 명", "통계국 · 인구 · 단위 천 명", "시청 · 인구 · 단위 명"]:
        assert line in body


@pytest.mark.parametrize("value", [True, [], {}, "1,00", "1.0a", "1e999999999999999999", Decimal("0e-99999999"),
                                   "NaN", float("inf"), Decimal("NaN"), "1" * 129, 10**150])
def test_invalid_or_unbounded_value_rejected(value):
    with pytest.raises(ValueError, match="^statistics_format$"):
        calculate([row("A", "2020", value)])


def test_fail_closed_instead_of_silent_omissions():
    with pytest.raises(ValueError, match="^statistics_duplicate$"):
        calculate([row("A", "2020", 1), row("A", "2020", 2, page=2)])
    for rows in [[], [row("A", "2020-01", 1), row("A", "2021", 2)], [row("A", "2020-02-30", 3)],
                 [row("", "2020", 2)], [row("A", "2020", 1, page=3)]]:
        with pytest.raises(ValueError, match="^statistics_format$"):
            calculate(rows)
    with pytest.raises(ValueError, match="^statistics_size$"):
        calculate([row(f"대상 {n}", "2020", n) for n in range(400)])


def test_many_observations_do_not_expand_model_input_per_row():
    rows = [row(str(country), str(year), year * country)
            for country in range(10) for year in range(1000, 2000)]
    result = calculate(rows)
    assert len(result["statistics"]["rows"]) == 10_000
    assert len(result["body"]) < 1_500
    assert "9 | 1000 | 0 | 1000=9000 | 1999=17991 | 8991 | 99.9 | 13495.5" in result["body"]


def test_comparable_totals_and_change_from_peak_are_calculated_server_side():
    rows = [row("A", "2020", 2), row("B", "2020", 1), row("A", "2021", 1), row("B", "2021", 4)]
    assert "합계 증감(2020→2021) 2 · 증감률(%, 소수 2자리 반올림) 66.67" in calculate(rows,"period")["body"]
    assert calculate(rows)["statistics"]["tables"][0]["rows"][0][-1] == "-1"
    assert "합계 증감 미산출" in calculate(rows[:-1], "period")["body"]
    assert "합계 증감 미산출" in calculate(rows[:-1]+[row("B", "2021", None)], "period")["body"]


def comparison(rows):
    return summarize(rows, "series", pages=1, conditions="전체 지역", compare=True)


def test_percentage_point_spreads_and_relative_growth_use_exact_observations():
    rows = [row(name, str(2020+i), n, unit="%", indicator="이용률")
            for name, series in [("가", [0, 8, 10]), ("나", [12, 8, 6])]
            for i, n in enumerate(series)]
    result = comparison(reversed(rows))
    assert result["body"] == comparison(rows)["body"]
    stats = result["statistics"]
    assert stats["digest"] == calculate(reversed(rows))["statistics"]["digest"]
    summary, gaps, changes = stats["tables"]
    assert summary["rows"][0][5:7] == ["10", "—"]
    assert summary["rows"][1][5:7] == ["-6", "-50"]
    assert "격차(최고−최저, %p)" in gaps["label"] and "격차 증감(2020→2022) -8" in gaps["label"]
    assert gaps["rows"] == [
        ["2020", "나=12", "가=0", "12", "—"],
        ["2021", "가=8", "가=8", "0", "-12"],
        ["2022", "가=10", "나=6", "4", "4"]]
    assert "증감 %p, 증감률 %" in changes["label"]
    assert changes["rows"] == [
        ["2020", "0", "12"], ["2021", "8 (8, —)", "8 (-4, -33.33)"], ["2022", "10 (2, 25)", "6 (-2, -25)"]]
    assert all(" | ".join(cells) in result["body"] for t in stats["tables"] for cells in t["rows"])


def test_compare_only_complete_series_for_a_single_measure_source_and_unit():
    base = [row("가", "2021", 30), row("나", "2021", 100)]
    assert "2021 | 나=100 | 가=30 | 70 | —" in comparison(base)["body"]
    for rows in [base + [row("가", "2022", 10)], base + [row("가", "2022", 10), row("나", "2022", None)]]:
        assert "격차" not in comparison(rows)["body"]
    for field in ("indicator", "unit", "source"):
        assert "격차" not in comparison([base[0], dict(base[1], **{field:"다른 값"})])["body"]


def test_seventeen_subjects_with_middle_periods_and_bounded_large_summary():
    rows = [row(f"지역{area:02}", str(2000+i), (area+1)*100+i) for area in range(17) for i in range(3)]
    small = comparison(rows)
    _, spread, changes = small["statistics"]["tables"]
    assert spread["rows"][1] == ["2001", "지역16=1701", "지역00=101", "1600", "0"]
    assert changes["rows"][1][1] == "101 (1, 1)"
    assert len(changes["rows"][1]) == 18 and changes["rows"][1][-1] == "1701 (1, 0.06)"
    assert "2001 | 101 (1, 1)" in small["body"]
    large = comparison([row(f"지역{area:02}", str(2000+i), area*100+i)
                        for area in range(17) for i in range(100)])
    assert len(large["body"]) <= 12_000
    assert "요약만 표시" in large["body"] and "직전 시점 대비" not in large["body"]
    assert large["statistics"]["count"] == 1700 and len(large["statistics"]["tables"]) == 1
