"""Synthetic OnAI Law MCP envelopes and the Galpi selection contract."""

import httpx
import pytest

from galpi import connector_law as law
from galpi import connector_operations as ops


ENDPOINT = httpx.URL("https://records.internal/mcp")
EDITION = dict(sourceType="law", title="가상 행정법", lawId="001001", mst="320011",
               effectiveDate="2023-03-01", sourceUrl="https://www.law.go.kr/법령/가상행정법")


@pytest.mark.parametrize("key,kind,locator,extra", [
    ("law", "law", "mst", dict(lawId="001001", effectiveDate="2023-03-01")),
    ("law-cases", "case", "caseId", dict(caseNumber="2023가1", court="가상법원", decisionDate="2024-11-01")),
    ("law-interpretations", "interpretation", "interpretationId", dict(interpretationNumber="가-01", agency="가상청")),
])
def test_only_selected_official_id_passes_to_detail(key, kind, locator, extra):
    operations = law.templates()[key]["operations"]
    search, read = operations["search"], operations["read"]
    assert read["tool"] == "get_" + kind
    assert search["tool"] == "search_" + ("laws" if kind == "law" else key.split("-")[1])
    args = ops.values(search, {"query": "행정"})
    record = dict(sourceType=kind, title="가상 자료", sourceUrl="https://www.law.go.kr/fixture",
                  **{locator: "002013"}, **extra)
    result = law.normalize(search["profile"], dict(sourceType=kind, status="confirmed", results=[record]), args)
    hit, = ops._map(result, search, ENDPOINT, None, True)
    assert hit["locator"] == "002013" and hit["title"] == "가상 자료" and "검색 목록" in hit["body"]
    assert result["items"][0]["url"] == record["sourceUrl"]
    assert all(i["name"] != locator for i in ops.public_inputs(read))
    with pytest.raises(ops.InvalidInput):
        ops.values(read, {locator: "301"}, locator=hit["locator"])
    read_args = ops.values(read, {}, locator=hit["locator"])
    assert read_args == {locator: "002013"}
    detail = dict(record, status="confirmed", text="가상 조회 본문")
    normalized = law.normalize(read["profile"], detail, read_args)
    entry, = ops._map(normalized, read, ENDPOINT, hit["locator"], False)
    assert "가상 조회 본문" in entry["body"] and "002013" in entry["version"]
    assert "검색 목록" not in entry["body"]
    with pytest.raises(ValueError, match="remote_format"):
        law.normalize(read["profile"], {**detail, locator: "2014"}, read_args)


def test_law_date_selects_edition_then_only_its_requested_article():
    operations = law.templates()["law"]["operations"]
    search = ops.values(operations["search"], dict(query="행정법", referenceDate="2024-01-01"))
    response = dict(sourceType="law", status="confirmed", results=[EDITION])
    row, = law.normalize("law-search", response, search)["items"]
    assert "2024-01-01" in row["body"] and "2023-03-01" in row["body"]
    args = ops.values(operations["read"], {"articleNumber": "3조의 2"}, locator=row["id"])
    assert args == {"mst": "320011", "articleNumber": "3조의 2"}
    detail = dict(EDITION, status="confirmed", articleNumber="제3조의2",
                  articles=[dict(articleNumber="제3조의2", text="해당 조문")], text="다른 조문을 포함하는 전체 본문")
    item = law.normalize("law-read", detail, args)
    assert item["title"] == "가상 행정법 제3조의2" and item["version"] == "MST 320011"
    assert "해당 조문" in item["body"] and "전체 본문" not in item["body"]
    with pytest.raises(ValueError, match="remote_format"):
        law.normalize("law-read", detail, dict(args, articleNumber="제4조"))
    with pytest.raises(ValueError, match="remote_format"):
        law.normalize("law-read", detail, dict(args, articleNumber="제3조의2 제1항"))


@pytest.mark.parametrize("change", [dict(effectiveDate="2026-10-21"), dict(status="시행예정"),
                                    dict(revisionType="폐지"), dict(mst=""), dict(sourceType="case"),
                                    dict(officialId="999"), dict(effectiveDate="잘못된 날짜")])
def test_conflicting_search_metadata_is_rejected(change):
    response = dict(sourceType="law", status="confirmed", results=[dict(EDITION, **change)])
    with pytest.raises(ValueError, match="remote_format"):
        law.normalize("law-search", response, dict(referenceDate="2024-01-01"))


def test_empty_list_partial_or_missing_original_are_distinct():
    empty = dict(sourceType="law", status="not-found", results=[])
    assert law.normalize("law-search", empty, {}) == {"items": []}
    with pytest.raises(ValueError, match="read_unavailable"):
        law.normalize("law-read", empty, dict(mst="320011"))
    with pytest.raises(ValueError, match="remote_format"):
        law.normalize("law-search", dict(empty, status="partial"), {})
    partial = dict(empty, status="partial", results=[EDITION])
    assert "일부" in law.normalize("law-search", partial, {})["items"][0]["body"]
    detail = dict(EDITION, status="partial", text="원문 앞부분", partialReason="normalized-text-limit")
    assert "일부" in law.normalize("law-read", detail, dict(mst="320011"))["body"]
    for change in (dict(text=""), dict(partialReason="official-identity-missing"), dict(status="error")):
        with pytest.raises(ValueError, match="remote_format"):
            law.normalize("law-read", dict(detail, **change), dict(mst="320011"))


def test_reference_date_echo_and_query_must_match_if_present():
    args = dict(query="가상 행정법", referenceDate="2025-01-01")
    data = dict(sourceType="law", status="confirmed", results=[EDITION], **args)
    assert law.normalize("law-search", data, args)["items"][0]["id"] == EDITION["mst"]
    for stale in (dict(query="다른 법령"), dict(referenceDate="2025-02-01")):
        with pytest.raises(ValueError, match="remote_format"):
            law.normalize("law-search", dict(data, **stale), args)
