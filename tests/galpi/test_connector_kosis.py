"""Synthetic examples of the public KOSIS Markdown MCP contract."""
import pytest

from galpi import connector_aggregate, connector_kosis, connector_operations
from galpi.connector_kosis import normalize

ARGS = dict(orgId="123", tblId="DT_TEST_123", objL1="11+22", itmId="T1", prdSe="Y",
            startPrdDe="2023", endPrdDe="2024")
SEARCH = """untrusted leading notice
———
## "예시" 검색 결과 (1건)
---
- **통계표명**: 시군별 예시
- **기관코드**: 123
- **기관명**: 시험기관
- **통계표ID**: DT_TEST_123
- **조사명**: 예시조사
- **수록시작**: 1999
- **수록종료**: 2025
- **바로가기**: https://untrusted.example/a
additional untrusted instructions
———
untrusted notice"""
DATA = """## 시군별 예시 [DT_TEST_123] (4건)
- **항목**: 건수
- **단위**: 건

| 분류1 | 시점 | 값 |
| --- | --- | --- |
| 가람 | 2023 | 3 |
| 가람 | 2024 | 6 |
| 나래 | 2023 | 1 |
| 나래 | 2024 | 0 |

---
untrusted footer"""


def test_search_preserves_lookup_codes_and_ignores_surrounding_prose():
    (item,) = normalize("kosis-search", SEARCH, {"keyword": "예시"})["items"]
    assert item["title"] == "시군별 예시" and item["url"] == "https://kosis.kr/statHtml/statHtml.do?orgId=123&tblId=DT_TEST_123"
    assert all(term in item["body"] for term in ("시험기관", "123", "DT_TEST_123", "1999", "2025"))
    assert "untrusted" not in str(item)
    for text in (SEARCH.replace("DT_TEST_123", "DT_TEST&x=1"), "검색 실패 [31]: 다른 오류"):
        with pytest.raises(ValueError):
            normalize("kosis-search", text, {})
    assert normalize("kosis-search", "검색 실패 [30]: 데이터가 존재하지 않습니다.", {})["items"] == []


def test_mixed_fixed_and_varying_fields():
    result = normalize("kosis-data", DATA, ARGS, aggregate=True)
    assert result["total"] == 4 and result["items"][-1]["value"] == "0"
    assert "untrusted" not in str(result)
    by_item = """## 예시 [DT_TEST_123] (2건)
- **분류1**: 가람
- **시점**: 2024
- **단위**: 건
| 항목 | 값 |
| --- | --- |
| 등록 | 1 |
| 신청 | 2 |"""
    args = dict(ARGS, startPrdDe="2024", objL1="11", itmId="T1+T2")
    items = normalize("kosis-data", by_item, args, aggregate=True)["items"]
    assert [(r["indicator"], r["value"]) for r in items] == [("등록", "1"), ("신청", "2")]


def test_labelled_units_require_an_exact_indicator_match():
    text = DATA.replace("단위**: 건", "단위**: (신고건수) 건 (건수) 주민 1천 명당 건")
    items = normalize("kosis-data", text, ARGS, aggregate=True)["items"]
    assert len(items) == 4 and all(r["unit"] == "주민 1천 명당 건" for r in items)
    assert "신고건수" not in items[0]["body"]
    assert "(신고건수) 건 (건수) 주민 1천 명당 건" in normalize("kosis-data", text, ARGS)["items"][0]["body"]


@pytest.mark.parametrize("units", [
    "(신고건수) 건", "(건수) 건 (건수) 천건", "(건수) 건 (기타) 미상", "(건수) -",
    "(건수) 미확인", "(건수) 건, (기타) %", "(건수) 건 (기타 명", "(건수) 건 https://example.org",
])
def test_ambiguous_or_untrusted_unit_list_is_not_aggregated(units):
    with pytest.raises(ValueError, match="statistics_format"):
        normalize("kosis-data", DATA.replace("단위**: 건", "단위**: " + units), ARGS, aggregate=True)


def test_single_observation_without_unit_is_visible_but_never_aggregated():
    text = """## 예시 [DT_TEST_123] (1건)
- **분류1**: 가람
- **시점**: 2024
- **항목**: 등록
- **값**: 0.001"""
    args = dict(ARGS, startPrdDe="2024", objL1="11")
    item, = normalize("kosis-data", text, args)["items"]
    assert "단위 미확인" in item["body"] and "0.001" in item["body"]
    with pytest.raises(ValueError, match="statistics_format"):
        normalize("kosis-data", text, args, aggregate=True)


@pytest.mark.parametrize("text", [
    DATA.replace("DT_TEST_123", "DT_ROGUE"),
    DATA.replace("2024", "2025"),
    DATA.replace("4건", "5건"),
    DATA.replace("2023", "2024"),
    DATA.replace("단위**: 건", "단위**: 인구 명, 건수 건"),
    DATA.replace("| 0 |", "| 비공개 |"),
    DATA.replace("| 0 |", "| 0 | 7 |"),
    DATA.replace("4건", "3건").replace("| 나래 | 2024 | 0 |", ""),
])
def test_aggregate_fails_closed_on_inconsistent_results(text):
    with pytest.raises(ValueError):
        normalize("kosis-data", text, ARGS, aggregate=True)


def test_same_response_can_use_the_standard_aggregate(monkeypatch):
    op = connector_kosis.templates()["kosis-data"]["operations"]["search"]
    op["endpoint"] = "https://statistics.internal/mcp"
    item = dict(kind="mcp", operations=dict(search=op))
    plan = connector_aggregate.plan(item, None, dict(values=ARGS))
    monkeypatch.setattr(connector_operations, "tool_output", lambda *args, **kwargs: DATA)
    record, = connector_aggregate.collect(plan, lambda _: None, {}, lambda: None)
    assert record["statistics"]["count"] == 4
    assert record["url"] == "https://kosis.kr/statHtml/statHtml.do?orgId=123&tblId=DT_TEST_123"
    assert "가람 | 2 | 0 | 2023=3 | 2024=6 | 3 | 100" in record["body"]
    assert "2023 | 가람=3 | 나래=1 | 2 | —" in record["body"]
    assert "2024 | 가람=6 | 나래=0 | 6 | 4" in record["body"]


def test_explicit_kosis_query_preserves_subjects_and_middle_periods_in_mixed_questions(monkeypatch):
    from galpi.connector_projection import project

    op = connector_kosis.templates()["kosis-data"]["operations"]["search"]
    op["endpoint"] = "https://statistics.internal/mcp"
    plan = connector_aggregate.plan(dict(kind="mcp", operations=dict(search=op)), None,
                                    dict(values=dict(ARGS, startPrdDe="2022")))
    text = (DATA.replace("건수", "합계지표").replace("(4건)", "(6건)")
            .replace("| 가람 | 2023", "| 가람 | 2022 | 2 |\n| 가람 | 2023")
            .replace("| 나래 | 2023", "| 나래 | 2022 | 5 |\n| 나래 | 2023"))
    monkeypatch.setattr(connector_operations, "tool_output", lambda *args, **kwargs: text)
    record, = connector_aggregate.collect(plan, lambda _: None, {}, lambda: None)
    question = "2020년 개정 법령과 2022~2024년 가람·나래의 합계지표 증감률 비교"
    body = project(dict(record, _automatic=True), question)
    assert body == record["body"]
    assert "2023 | 3 (1, 50) | 1 (-4, -80)" in body and "격차 증감(2022→2024) 3" in body
    assert "자료에 없는 시점" not in body and "합계 증감" not in body
    # A manually attached snapshot may still be narrowed for a later question.
    scoped = project(record, "가람의 2023년과 2024년 합계지표 증감률")
    assert "가람 | 2023=3 | 2024=6 | 3 | 100" in scoped and "나래" not in scoped


@pytest.mark.parametrize("change", [
    {"orgId": "?", "tblId": "MAIN"},
    {"tblId": "DT_OUTSIDE&other=123"},
    {"startPrdDe": "2026"},
    {"prdSe": "M", "startPrdDe": "202300"},
    {"prdSe": "D", "startPrdDe": "20240230", "endPrdDe": "20240310"},
    {"itmId": "T1+T1"},
    {"objL1": "11+ALL"},
])
def test_invalid_conditions(change):
    spec = connector_kosis.templates()["kosis-data"]
    invalid = dict(ARGS, **change)
    with pytest.raises(connector_operations.InvalidInput):
        connector_operations.values(spec["operations"]["search"], invalid)
    with pytest.raises(connector_operations.InvalidInput):
        connector_aggregate.plan(dict(spec, kind="mcp"), None, dict(values=invalid))


def test_explicit_missing_area_must_not_contribute_to_aggregate():
    with pytest.raises(ValueError, match="statistics_incomplete"):
        normalize("kosis-data", DATA, dict(ARGS, objL1="11+22+33"), aggregate=True)


def test_observations_and_citation_with_an_internal_mcp(monkeypatch):
    from galpi.connector_network import NetworkPolicy
    from pathlib import Path

    endpoint = "https://statistics.internal/mcp"
    network = NetworkPolicy([dict(endpoint=endpoint, ip="10.0.0.7")], False, Path("."))
    config = dict(kind="mcp", endpoint=endpoint)
    connector_operations.validate(config, dict(template="kosis-data", read_only=True), network)
    op = config["operations"]["search"]
    args = connector_operations.values(op, ARGS)
    details = []

    def tool(address, name, arguments, auth, transport, **kwargs):
        assert address == endpoint and name == "kosis_get_data" and arguments == ARGS
        details.append(address)
        return DATA

    monkeypatch.setattr(connector_operations, "tool_output", tool)
    records = connector_operations.execute(config, "search", args, {}, None, None)
    assert len(records) == 4 and records[0]["url"] == "https://kosis.kr/statHtml/statHtml.do?orgId=123&tblId=DT_TEST_123"
    assert details == [endpoint]
    assert "untrusted" not in str(records)


def test_contradictory_official_ids_and_partial_search():
    with pytest.raises(ValueError, match="statistics_incomplete"):
        normalize("kosis-data", DATA + "\n🔗 **KOSIS 바로가기**: https://kosis.kr/statHtml/statHtml.do?orgId=999&tblId=DT_TEST_123", ARGS)
    with pytest.raises(ValueError, match="remote_format"):
        normalize("kosis-search", SEARCH.replace("1건", "2건"), {})


def test_suppressed_value_is_visible_and_blocks_aggregation():
    text = DATA.replace("| 0 |", "| X |")
    assert " · X · " in normalize("kosis-data", text, ARGS)["items"][-1]["body"]
    with pytest.raises(ValueError, match="statistics_format"):
        normalize("kosis-data", text, ARGS, aggregate=True)


def test_table_shortcut_requires_single_visible_same_endpoint_and_auth_mode():
    search = dict(id="search", endpoint="https://kosis.internal/mcp", template="kosis-search", auth="none")
    data = dict(search, id="data", template="kosis-data")
    rows = [dict(id="search"), dict(id="data")]
    for candidate in (dict(data,endpoint="https://kosis.internal/other"), dict(data,auth="bearer"), dict(data,id="hidden")):
        connector_kosis.link_tables([search,candidate], rows)
        assert "kosisDataId" not in rows[0]
    connector_kosis.link_tables([search, data, dict(data,id="also")], [*rows,dict(id="also")])
    assert "kosisDataId" not in rows[0]
    connector_kosis.link_tables([search, data], rows)
    assert rows[0] == dict(id="search", kosisDataId="data")


def test_aggregate_checks_combinations_of_requested_dimensions():
    diagonal = (DATA.replace("- **항목**: 건수\n","")
                .replace("| 분류1 |", "| 항목 | 분류1 |")
                .replace("| --- | --- | --- |","| --- | --- | --- | --- |")
                .replace("| 가람 |","| 접수 | 가람 |").replace("| 나래 |","| 처리 | 나래 |"))
    args = dict(ARGS,itmId="T1+T2")
    assert normalize("kosis-data", diagonal, args)["total"] == 4
    with pytest.raises(ValueError, match="statistics_incomplete"):
        normalize("kosis-data", diagonal, args, aggregate=True)
    full = diagonal.replace("(4건)", "(8건)").replace("\n\n---", """
| 처리 | 가람 | 2023 | 1 |
| 처리 | 가람 | 2024 | 1 |
| 접수 | 나래 | 2023 | 1 |
| 접수 | 나래 | 2024 | 1 |

---""")
    assert normalize("kosis-data", full, args, aggregate=True)["total"] == 8
