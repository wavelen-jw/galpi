"""Public portal direct transport contract. Fixtures are synthetic, with no real HTTP requests."""

import json
from pathlib import Path

import httpx
import pytest

from galpi import connector_datagokr as portal, connector_operations as ops
from galpi.connector_network import NetworkPolicy


BASE = "https://www.data.go.kr"
QUERY = "가상 공영주차장"
FORM = f'<input id="search-form-keyword" name="keyword" value="{QUERY}">'


def item():
    config = dict(kind="openapi", endpoint=portal.ENDPOINT, auth="none")
    ops.validate(config, dict(template="public-data", read_only=True), NetworkPolicy([], True, Path(".")))
    return config


def card(href):
    return f"""<div class="apply-result-item"><div class="in-result-item">
        <div class="apply-result-link"><a href="{href}">가상시_<em>공영주차장</em> 정보</a></div>
        <span class="apply-result-summary">합성 위치 정보<script>unwanted</script></span>
        <ul><li><strong>제공기관</strong>가상시</li>
        <li><strong>수정일</strong> 2025-01-01 </li>
        <li><strong>조회수</strong>unwanted</li></ul></div></div>"""


def test_automatic_hits_cover_all_sections_without_changing_manual_order():
    source = item()
    paths = [f"/data/{number}/{kind}.do" for number, kind in enumerate(
        ["fileData"] * 5 + ["openapi"] * 5 + ["standard"] * 2, 1)]
    html = FORM + "".join(card(path) for path in paths)
    args = ops.values(source["operations"]["search"], {"query": QUERY, "limit": 20})
    hits = ops.execute(source, "search", args, {}, httpx.MockTransport(lambda _: httpx.Response(200, text=html)), None)
    chosen = portal.automatic_hits(hits)
    assert [hit["locator"] for hit in chosen] == ["1:FILE", "6:API", "11:STD"]
    assert [hit["url"] for hit in hits] == [BASE + path for path in paths]
    assert chosen == [hits[0], hits[5], hits[10]]


@pytest.mark.parametrize("limit, numbers", [(1, [1]), (3, [1, 6, 11]), (10, [*range(1, 10), 11])])
def test_limited_catalog_keeps_sections_and_portal_order(limit, numbers):
    source = item()
    paths = [f"/data/{i}/{kind}.do" for i, kind in enumerate(
        ["fileData"] * 5 + ["openapi"] * 5 + ["standard"] * 2, 1)]
    html = FORM + "".join(card(path) for path in paths)
    args = ops.values(source["operations"]["search"], {"query": QUERY, "limit": limit})
    hits = ops.execute(source, "search", args, {}, httpx.MockTransport(lambda _: httpx.Response(200, text=html)), None)
    assert [hit["url"] for hit in hits] == [BASE + paths[number - 1] for number in numbers]


@pytest.mark.parametrize("locators, expected", [
    ([], []),
    (["1:STD"], ["1:STD"]),
    (["1:API", "2:API", "3:API", "4:API"], ["1:API", "2:API", "3:API"]),
    (["1:FILE", "2:FILE", "3:FILE", "4:STD"], ["1:FILE", "4:STD", "2:FILE"]),
    (["1:API", "2:API", "3:FILE", "4:STD"], ["1:API", "3:FILE", "4:STD"]),
    ([None, "1:UNKNOWN", "https://unwanted.invalid/2:API", "4:STD"], ["4:STD"]),
])
def test_automatic_hits_fill_three_slots_from_valid_portal_results(locators, expected):
    hits = [dict(locator=locator) for locator in locators]
    assert [hit["locator"] for hit in portal.automatic_hits(hits)] == expected


@pytest.mark.parametrize("resource,kind", [("fileData","FILE"), ("openapi","API"), ("standard","STD")])
def test_official_catalog_records_have_bound_detail_and_no_download(resource, kind):
    source = item()
    op = source["operations"]
    path = f"/data/12345/{resource}.do"
    locator = "12345:" + kind
    payload = {"@type":"Dataset", "identifier":"12345", "url":BASE+path, "name":"가상시 공영주차장",
               "license":{"name":"공개", "url":"https://unwanted.invalid"},
               "dateModified":"2025-01-01", "creator":{"name":"가상시", "contactPoint":{"telephone":"unwanted"}},
               "encodingFormat":"CSV", "distribution":[{"contentUrl":"https://unwanted.invalid"}],
               "additionalProperty":[{"name":"업데이트 주기", "value":"수시"}]}
    calls = []

    def handle(req):
        calls.append(req.url.path)
        assert req.method == "GET" and req.url.host == "www.data.go.kr" and "authorization" not in req.headers
        if req.url.path == "/tcs/dss/selectDataSetList.do":
            assert dict(req.url.params) == {"keyword":QUERY}
            html = FORM+card("https://unwanted.invalid"+path)+card(path)+card("/data/56789/openapi.do")
            return httpx.Response(200, text=html)
        assert req.url.path == f"/catalog/12345/{resource}.json" and not req.url.query
        # The portal serves JSON-LD with a text/html media type.
        return httpx.Response(200, text=json.dumps(payload), headers={"Content-Type":"text/html; charset=utf-8"})

    search = ops.values(op["search"], {"query":QUERY, "limit":"1"})
    result, = ops.execute(source, "search", search, {}, httpx.MockTransport(handle), None)
    assert result["title"] == "가상시_공영주차장 정보" and result["url"] == BASE+path
    assert result["locator"] == locator and "목록 정보" in result["body"] and "제공기관 가상시" in result["body"]
    assert not ops.public_inputs(op["read"])
    detail = ops.values(op["read"], {}, locator=locator)
    entry, = ops.execute(source, "read", detail, {}, httpx.MockTransport(handle), None, selected=result)
    assert entry["url"] == result["url"] and entry["updated"] == result["updated"] > 0
    assert "원문 미포함" in entry["body"] and "제공 형식 CSV" in entry["body"] and "업데이트 주기 수시" in entry["body"]
    assert "unwanted" not in str([result, entry]) and len(calls) == 2


@pytest.mark.parametrize("locator", ["-2:STD", "1:FILE/../", "123:OTHER", "https://www.data.go.kr/data/1234/fileData.do",
                                     "2:FILE?query=3", "001:API#anchor", "1:FILE\n", [], None])
def test_only_known_dataset_ids_select_an_endpoint(locator):
    op = portal.template()["operations"]["read"]
    with pytest.raises(ValueError, match="invalid_locator"):
        portal.response(op, {"officialId":locator}, {}, httpx.MockTransport(lambda _:pytest.fail("unexpected request")))


def test_public_catalog_does_not_accept_private_endpoint_or_credentials():
    for public, auth in ((False,"none"), (True,"bearer")):
        with pytest.raises(ValueError):
            ops.validate(dict(kind="openapi", endpoint=portal.ENDPOINT, auth=auth),
                         dict(template="public-data", read_only=True), NetworkPolicy([], public, Path(".")))
    search = portal.template()["operations"]["search"]
    for op, headers in ((dict(search, endpoint="https://other.invalid"), {}), (search, {"Authorization":"Bearer test"})):
        with pytest.raises(ValueError, match="invalid_endpoint"):
            portal.response(op, {"query":QUERY}, headers, httpx.MockTransport(lambda _:pytest.fail("unexpected request")))


@pytest.mark.parametrize("change", [{"url":BASE+"/data/456/fileData.do"}, {"url":BASE+"/data/123/openapi.do"},
                                    {"url":"https://other.invalid/data/123/fileData.do"}, {"identifier":"456"},
                                    {"@type":"WebPage"}])
def test_detail_must_match_selected_record(change):
    entry = {"@type":"Dataset", "identifier":"123", "url":BASE+"/data/123/fileData.do", "name":"가상 자료", **change}
    transport = httpx.MockTransport(lambda _:httpx.Response(200,json=entry))
    with pytest.raises(ValueError, match="remote_format"):
        portal.response(portal.template()["operations"]["read"], {"officialId":"123:FILE"}, {}, transport)


def test_explicit_empty_list_differs_from_a_missing_or_mismatched_page():
    query = {"query": QUERY}
    search = portal.template()["operations"]["search"]
    def parse(html):
        return portal.response(search, query, {}, httpx.MockTransport(lambda _:httpx.Response(200, text=html)))[0]

    assert not parse(FORM+'<div class="in-result-item">검색 결과가 없습니다.</div>')["items"]
    for html in ("<h1>로그인</h1>", FORM, FORM.replace(QUERY, "다른 검색어")+card("/data/123/fileData.do"),
                 FORM+card("/data/123/fileData.do?next=abc"), FORM+card("/data/123/other.do")):
        with pytest.raises(ValueError, match="remote_format"):
            parse(html)
