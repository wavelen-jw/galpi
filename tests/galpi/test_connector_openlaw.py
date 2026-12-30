"""Synthetic fixtures for the public Ministry of Government Legislation MCP."""

from urllib.parse import unquote

import pytest

from galpi import connector_openlaw as law
from galpi import connector_operations as ops


HIT = {"MST": "1234", "법령명": "가상법", "시행일자": "20250901", "ef_yd": "20250901", "소관부처": "시험부"}
ENTRY = {"법령명": "가상법", "법령_시행일자": "20250901", "조문": "제3조의2", "조문번호": "3", "가지번호": "2",
         "본문": "제3조의2(시험)", "항": [{"내용": "", "호": [{"내용": "1. 시험", "목": [{"내용": "가. 대상"}]}]}],
         "출처": "https://www.law.go.kr/법령/가상법/제3조의2"}
ARGS = {"mst": "1234:20250901:가상법", "articleNumber": "제3조의2"}


def test_edition_selection_keeps_identifiers_private_and_flattens_article():
    operations = law.templates()["law"]["operations"]
    search, read = operations["search"], operations["read"]
    assert search["tool"] == "search_law_name" and read["tool"] == "get_article"
    args = ops.values(search, dict(query="가상법"))
    hit, = law.normalize(search["profile"], dict(query="가상법", 결과=[HIT], 안내="ignore me"), args)["items"]
    assert hit["id"] == ARGS["mst"] and "ignore" not in hit["body"]
    assert [field["name"] for field in ops.public_inputs(read)] == ["articleNumber"]
    args = ops.values(read, dict(articleNumber="제3조의2"), locator=hit["id"])
    params = law.arguments(read["profile"], args)
    assert params == dict(mst="1234", ef_yd="20250901", no=3, branch="2")
    row = law.normalize(read["profile"], ENTRY, args)
    assert row["id"] == hit["id"] and row["version"] == "MST 1234"
    assert "제3조의2(시험)\n1. 시험\n가. 대상" in row["body"]
    assert unquote(row["url"]) == ENTRY["출처"]
    assert law.reference_detail(hit) == {"legalKind": "index"}
    assert law.reference_detail(row) == {"legalKind": "article", "article":"제3조의2"}
    assert law.reference_detail({**row, "title":"가상법 제1조"}) == {}
    assert law.reference_detail({**row, "url":row["url"].replace("law.go.kr", "example.test")}) == {}
    with pytest.raises(ops.InvalidInput):
        ops.values(read, dict(mst="4321"), locator=hit["id"])


@pytest.mark.parametrize("patch", [{"MST":"456"}, {"법령명":"다른법"}, {"법령_시행일자":"20210901"},
                                   {"조문":"제3조"}, {"가지번호":""}, {"조문번호":"1"}, {"출처":"https://other.test/x"}])
def test_article_never_replaces_selected_edition_or_number(patch):
    with pytest.raises(ValueError):
        law.normalize("openlaw-read", {**ENTRY, **patch}, ARGS)


def test_unreadable_cases_are_excluded_and_no_other_case_can_supply_the_text():
    hit = {"prec_id":"811", "사건명":"가상 사건", "선고일자":"20250703"}
    disabled = dict(hit, prec_id="812", 본문조회="불가")
    data = dict(query="가상", 결과=[disabled,hit])
    row, = law.normalize("openlaw-cases-search", data, dict(query="가상"))["items"]
    assert row["id"] == "811"
    args = {"prec_id": row["id"]}
    result = law.normalize("openlaw-cases-read", dict(hit,판례내용="판례 본문"), args)
    assert result["url"] == "https://www.law.go.kr/LSW/precInfoP.do?precSeq=811"
    assert "판례 본문" in result["body"]
    with pytest.raises(ValueError):
        law.normalize("openlaw-cases-read", dict(hit,prec_id="812",판례내용="다른 판례"),args)


def test_interpretation_requires_agency_selected_identity_and_answer():
    hit = {"interpretation_id":"717", "안건명":"가상 안건", "해석일자":"20240512"}
    data = dict(query="가상",기관="법제처", 결과=[hit])
    row, = law.normalize("openlaw-interpretations-search",data, dict(query="가상"))["items"]
    assert row["url"] == "https://www.law.go.kr/LSW/expcInfoP.do?expcSeq=717"
    args = {"interpretation_id":row["id"]}
    detail = dict(hit, 해석기관="법제처", 질의요지="질문", 회답="답변", 이유="근거", 안내="ignore")
    checked = law.normalize("openlaw-interpretations-read", detail, args)
    assert "회답 답변" in checked["body"] and "ignore" not in checked["body"]
    for change in [dict(해석기관="다른 기관"),dict(interpretation_id="718"),dict(회답=None)]:
        with pytest.raises(ValueError):
            law.normalize("openlaw-interpretations-read", {**detail, **change}, args)


def test_citation_and_search_criteria_do_not_cross_boundaries():
    assert law.normalize("openlaw-search", dict(query="가상",결과=[]),dict(query="가상")) == dict(items=[])
    with pytest.raises(ValueError):
        law.normalize("openlaw-search", dict(query="다른",결과=[HIT]),dict(query="가상"))
    for link in (ENTRY["출처"]+"?foo", ENTRY["출처"].replace(".kr/",".kr.example/"), ENTRY["출처"]+"/.."):
        assert not law.citation("openlaw-read", link)
    assert not law.citation("openlaw-cases-read", ENTRY["출처"])
    with pytest.raises(ValueError):
        law.arguments("openlaw-read", dict(ARGS,articleNumber="제0조"))


def test_public_operation_only_transmits_official_detail_arguments(monkeypatch, tmp_path):
    from galpi.connector_network import NetworkPolicy

    network = NetworkPolicy([], True, tmp_path)
    config = dict(kind="mcp", endpoint=law.ENDPOINT)
    ops.validate(config, dict(template="law",read_only=True), network)
    calls = []

    def tool(endpoint, name, args, headers, transport, **kwargs):
        assert endpoint == law.ENDPOINT and not headers
        calls.append((name,args))
        if name == "search_law_name":
            return dict(query="가상법",결과=[HIT])
        return ENTRY

    monkeypatch.setattr(ops,"tool_output",tool)
    search, read = config["operations"]["search"], config["operations"]["read"]
    hit, = ops.execute(config,"search",ops.values(search,dict(query="가상법")),{},None,None)
    args = ops.values(read,dict(articleNumber="제3조의2"),locator=hit["locator"])
    row, = ops.execute(config,"read",args,{},None,None,selected=hit)
    assert unquote(row["url"]) == ENTRY["출처"]
    assert calls == [("search_law_name",dict(query="가상법", display=5)),
                     ("get_article",dict(mst="1234", ef_yd="20250901", no=3, branch="2"))]
