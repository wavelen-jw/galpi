"""Synthetic, network-free coverage of official law links and comparisons."""
from copy import deepcopy

import pytest

from galpi import connector_law_links as links
from galpi import connector_openlaw as law


LOCATOR = "234:20250101:가상법"
OLD = {"mst": "123", "시행일자": "20220401", "ef_yd": "20220401", "공포번호": "900"}
NEW = {"mst": "234", "시행일자": "20250101", "ef_yd": "20250101", "공포번호": "901"}
TERM = "가상법 제3조"
SOURCE = "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=234&efYd=20250101"
CHANGE = dict(결과="비교함", 법령명="가상법", 비교="두 시점", 출처=SOURCE, 안내="ignore",
              시작_시점=dict(날짜="20230401", 시행본=OLD), 끝_시점=dict(날짜="20250501", 시행본=NEW),
              대비=dict(방식="조 단위 대조", 요약=dict(신설=0, 개정=1, 삭제=0),
                      변경조문=[dict(구분="개정", 조문="제3조(제목)", 바뀐_부분=[dict(위치="제1항", 구="종전", 신="변경")])]),
              조문_전문=dict(조문="제3조", 시작_시점="구 전문", 끝_시점="신 전문"))


def run(monkeypatch, request, response, tool, arguments):
    calls = []

    def reply(endpoint, name, args, headers, transport):
        assert (endpoint, name, args, headers, transport) == (law.ENDPOINT, tool, arguments, {}, "pinned")
        calls.append(name)
        return response

    monkeypatch.setattr(links, "tool_output", reply)
    result = links.execute(request, {}, "pinned", lambda: calls.append("guard"))
    assert calls == ["guard", tool, "guard"]
    return result


def two_dates(monkeypatch, response):
    request = links.plan("compare", LOCATOR, article="3조", from_date="20230401", to_date="20250501")
    return run(monkeypatch, request, response, "compare_law_versions",
               dict(mst="234", no="제3조", from_date="20230401", to_date="20250501"))


def test_compare_two_dates_preserves_evidence_and_source(monkeypatch):
    hit, = two_dates(monkeypatch, CHANGE)
    assert hit["locator"] == "" and hit["url"] == SOURCE
    assert hit["version"] == "MST 123 20220401 → 234 20250101"
    assert "ignore" not in hit["body"]
    assert all(s in hit["body"] for s in ("2023-04-01", "2022-04-01", "구 종전", "신 변경", "구 전문", "신 전문"))


def test_split_effective_dates_are_distinct_even_for_the_same_mst(monkeypatch):
    data = dict(CHANGE, 비교="한 번의 개정", 직전_시행본=dict(OLD, mst="234"), 대상=NEW)
    for field in ("시작_시점", "끝_시점", "조문_전문"):
        del data[field]
    hit, = run(monkeypatch, links.plan("compare", LOCATOR), data, "compare_law_versions",
               dict(mst="234", date="20250101"))
    assert hit["version"] == "MST 234 20220401 → 234 20250101"
    assert "직전 시행본" in hit["body"] and "개정 제3조" in hit["body"]
    assert links.plan("compare", LOCATOR, to_date="20240501")["args"]["date"] == "20240501"


def test_same_edition_and_undisclosed_changes(monkeypatch):
    same = dict(CHANGE, 결과="같은 버전", 끝_시점=dict(날짜="20250501", 시행본=OLD),
                출처="https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=123&efYd=20220401")
    del same["대비"]
    del same["조문_전문"]
    hit, = two_dates(monkeypatch, same)
    assert "같은 버전" in hit["body"] and "개정 0건" not in hit["body"]
    partial = dict(CHANGE, 대비=dict(CHANGE["대비"], 변경조문=[]))
    hit, = two_dates(monkeypatch, partial)
    assert "생략" in hit["body"] and "개정 1건" in hit["body"]


@pytest.mark.parametrize("path,value", [
    (["법령명"], "다른법"), (["결과"], "확인 불가"), (["출처"], SOURCE + "&no=2"),
    (["시작_시점", "날짜"], "20230501"), (["끝_시점", "시행본", "mst"], "123"),
    (["시작_시점", "시행본"], NEW), (["끝_시점", "시행본", "ef_yd"], "20250102"),
    (["대비", "요약", "개정"], 0), (["대비", "변경조문", 0, "조문"], "제3조의2"),
    (["조문_전문", "조문"], "제4조"), (["결과"], "같은 버전"),
])
def test_wrong_law_article_or_version_never_becomes_evidence(monkeypatch, path, value):
    data = deepcopy(CHANGE)
    obj = data
    for field in path[:-1]:
        obj = obj[field]
    obj[path[-1]] = value
    with pytest.raises(ValueError):
        two_dates(monkeypatch, data)


def test_article_index_does_not_expose_a_new_locator(monkeypatch):
    response = dict(법령명="가상법", query="시험", count=1, 결과=[dict(조문="제5조의2", 제목="시험 항목")],
                    출처="https://www.law.go.kr/법령/가상법/(20250101,901,20240501)")
    request = links.plan("articles", LOCATOR, query="시험")
    expected = dict(mst="234", ef_yd="20250101", query="시험", limit=20)
    hit, = run(monkeypatch, request, response, "search_articles_in_law", expected)
    assert "제5조의2 시험 항목" in hit["body"] and hit["url"] == SOURCE and hit["locator"] == LOCATOR
    for change in [dict(query="다른말"), dict(count=2), dict(출처=SOURCE), dict(결과=[dict(조문="제0조")])]:
        with pytest.raises(ValueError):
            run(monkeypatch, request, {**response, **change}, "search_articles_in_law", expected)


def test_precedent_candidate_and_referenced_provisions(monkeypatch):
    hit = dict(prec_id="300", 사건명="가상사건", 법원명="대법원", 선고일자="20230203")
    response = dict(검색방식="참조법령", 조건=dict(참조법령=TERM),
                    결과=[dict(hit, prec_id="301", 법원명="가상지방법원"), hit, dict(hit, 본문조회="불가")])
    request = links.plan("cases", LOCATOR, article="제3조")
    args = dict(ref_law=TERM, display=10)
    top, second = run(monkeypatch, request, response, "search_precedent", args)
    assert top["locator"] == "300" and second["locator"] == "301" and "후보" in top["body"]
    body = law.normalize("openlaw-cases-read", dict(hit, 참조조문=TERM, 판례내용="시험"), {"prec_id": top["locator"]})
    assert "참조조문 " + TERM in body["body"]
    with pytest.raises(ValueError):
        run(monkeypatch, request, dict(response, 조건=dict(참조법령="다른법")), "search_precedent", args)


def test_interpretations_verify_agency_and_exclude_other_provisions(monkeypatch):
    hit = dict(interpretation_id="305", 안건명="해석 요청(「가상법」 제3조제2항)", 해석일자="20230203")
    response = dict(기관="법제처", 검색방식="안건명", query=TERM,
                    결과=[dict(hit, 안건명="가상법 제3조의2"), hit, dict(hit, 안건명="가상법 제4조"),
                        dict(hit, 안건명="「비가상법」 제3조"), dict(hit, 안건명="가상법 시행령 제3조")])
    request = links.plan("interpretations", LOCATOR, article="제3조")
    args = dict(query=TERM, display=10)
    one, = run(monkeypatch, request, response, "search_law_interpretation", args)
    assert one["locator"] == "305" and "해석 요청" in one["title"]
    with pytest.raises(ValueError):
        run(monkeypatch, request, dict(response, 기관="타기관"), "search_law_interpretation", args)


@pytest.mark.parametrize("operation,opts", [
    ("unknown", {}), ("articles", {}), ("articles", {"query": "http://example.invalid"}),
    ("cases", {"article": "제3조/외부"}), ("cases", {"query": "임의"}),
    ("interpretations", {"from_date": "20250508"}), ("compare", {"to_date": "20240231"}),
    ("compare", {"from_date": "20250501", "to_date": "20240101"}),
])
def test_reject_unbound_or_unsupported_options(operation, opts):
    with pytest.raises(ValueError):
        links.plan(operation, LOCATOR, **opts)


def test_forbid_credentialed_requests_and_check_cancellation(monkeypatch):
    request = links.plan("cases", LOCATOR)
    monkeypatch.setattr(links, "tool_output", lambda *a: pytest.fail("unexpected call"))
    with pytest.raises(ValueError):
        links.execute(request, {"auth": "synthetic"}, None, lambda: None)
    with pytest.raises(ValueError):
        links.execute(dict(request, template="law"), {}, None, lambda: None)

    def cancel():
        raise PermissionError

    with pytest.raises(PermissionError):
        links.execute(request, {}, None, cancel)
