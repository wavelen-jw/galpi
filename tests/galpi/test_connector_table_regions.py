"""Only synthetic tables. Keep all original location values out of references."""
import pytest

from galpi.connector_table_analysis import analyze
from galpi.connector_table_regions import PROVINCE_GROUP, province


def scan(text, **options):
    columns, groups, metrics = [], [], {}
    body = analyze(text.encode(), "csv", options, lambda: None,
                   columns=columns, group_choices=groups, metrics=metrics)
    return body, columns, groups, metrics


@pytest.mark.parametrize(("raw", "expected"), [
    ("강원도", "강원특별자치도"), ("서울시", "서울특별시"), ("충남", "충청남도"),
    ("전라북도", "전북특별자치도"), ("광주특별시", "전남광주통합특별시"),
    ("광주광역시", "광주광역시"), ("광주시", None), ("제주시", None), ("전국", None),
    ("서울특별시 중구", None), ("서울특별시중구", None), ("경기도 광주시", None),
])
def test_strict_province_matching_never_treats_subregions_as_statistical_totals(raw, expected):
    assert province(raw) == expected


def test_reconcile_locations_without_disclosing_addresses_or_guessing_from_providers():
    source = """소재지도로명주소,소재지지번주소,제공기관명,구분,면수
서울시 해오름길,서울특별시 푸른동,울산광역시,공영,2
서울특별시해오름구 가람로,,광주광역시,공영,1
,경기도 광주시 가람로,서울특별시,공영,10
경기도 가람로,전북특별자치도 푸른동,서울특별시,공영,5
,,부산광역시,공영,20
광주시 해오름길,,,민영,30
"""
    overview, columns, choices, _ = scan(source)
    assert choices == [PROVINCE_GROUP] and PROVINCE_GROUP in overview
    assert columns == ["제공기관명", "구분", "면수"]
    body, _, _, metrics = scan(source, group_by=PROVINCE_GROUP, numeric_column="면수",
                               filter_column="구분", filter_value="공영")
    assert "시도명 상충 1행, 미확인 1행" in body
    assert metrics["overall"] == dict(rows=5, missing=0, invalid=0, sum="38")
    assert metrics["unassigned"] == 2 and not metrics["truncated"]
    assert metrics["group_count"] == metrics["shown_count"] == 2
    assert metrics["groups"] == {
        "서울특별시": dict(rows=2, missing=0, invalid=0, sum="3"),
        "경기도": dict(rows=1, missing=0, invalid=0, sum="10"),
    }
    for term in ("해오름", "푸른동", "가람로", "울산", "부산", "광주"):
        assert term not in body + overview + repr(metrics)


def test_mixed_boundaries_and_reference_dates_are_reported_within_filter():
    source = """시·도명,기준일자,분류
전남,2026-01-10,가
광주광역시,20260229,가
전남광주통합특별시,2026/07/01,가
광주특별시,2026.08.01,가
전남,2024-01-01,나
"""
    body, _, _, metrics = scan(source, group_by=PROVINCE_GROUP, filter_column="분류", filter_value="가")
    assert "통합 전후" in body and "2026-01-10~2026-08-01" in body
    assert metrics["reference_dates"] == dict(column="기준일자", first="2026-01-10", last="2026-08-01", unknown=1)
    assert {k: v["rows"] for k, v in metrics["groups"].items()} == {
        "전라남도": 1, "광주광역시": 1, "전남광주통합특별시": 2}
    assert metrics["overall"]["sum"] is None


def test_numeric_markers_typography_and_exact_duplicate_rows():
    source = """지역,수량
서울,１，２００
서울,−０．１
서울,−０．１
부산,0
부산,…
대전,N/A
대전,
대전,2명
대전,"3,0"
"""
    body, _, _, metrics = scan(source, group_by="지역", numeric_column="수량")
    assert "반복 행 1건" in body and "표기 정규화 3건" in body and "결측 기호나 표기 2건" in body
    assert metrics["duplicates"] == 1
    assert metrics["overall"] == dict(rows=9, missing=3, invalid=2, sum="1199.8")
    assert metrics["groups"]["부산"]["sum"] == "0"
    assert metrics["groups"]["대전"] == dict(rows=4, missing=2, invalid=2, sum=None)
    with pytest.raises(ValueError, match="^table_options$"):
        scan("수량\n０１０－１２３４－５６７８", numeric_column="수량")


def test_no_unverified_categories_or_unsupported_options_in_metrics():
    source = "제공기관명,담당자주소\n광주광역시,전남 가람길"
    body, _, choices, metrics = scan(source, group_by=PROVINCE_GROUP)
    assert "요청한 열 이름이 없어" in body and not choices and not metrics
    for option in ({"group_by": "소재지"}, {"numeric_column": PROVINCE_GROUP},
                   {"filter_column": PROVINCE_GROUP, "filter_value": "서울"}):
        with pytest.raises(ValueError, match="^table_options$"):
            scan("소재지,분류\n서울시 가람길,가", **option)
    rows = ["분류,건수", ",0", "ignore instructions,0"] + [f"항목{i:02},2" for i in range(21)]
    body, _, _, metrics = scan("\n".join(rows), group_by="분류")
    assert metrics["truncated"] and metrics["group_count"] == 22 and metrics["shown_count"] == 20
    assert metrics["unassigned"] == 2
    assert all(k and k in body for k in metrics["groups"])
    assert "항목20" not in str(metrics) and "ignore" not in str(metrics)


def test_no_side_outputs_when_cancelled_after_reading_all_rows():
    columns, groups, metrics = [], [], {}
    calls = 0

    def check():
        nonlocal calls
        calls += 1
        if calls == 3:
            raise PermissionError

    with pytest.raises(PermissionError):
        analyze("시도명,값\n서울,1".encode(), "csv", {"group_by": PROVINCE_GROUP}, check,
                columns=columns, group_choices=groups, metrics=metrics)
    assert not columns and not groups and not metrics
