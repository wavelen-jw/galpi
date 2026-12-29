"""Public lookup arguments. All checks run before the transport is constructed."""
import pytest

from galpi import connector_auto_inputs as inputs, connector_kosis, connector_operations, connector_openlaw


def test_offers_strict_tools_only_for_available_operations():
    assert not inputs.offer({"withdrawn"})
    tables, = inputs.offer({"kosis-search"})
    assert tables["name"] == "search_public"
    assert tables["parameters"]["properties"]["source"]["enum"] == ["kosis-search"]
    lookup, detail, values = inputs.offer({"law", "public-data", "kosis-data", "retired"})
    assert [tool["name"] for tool in (lookup, detail, values)] == ["search_public", "read_public", "kosis_values"]
    assert lookup["parameters"]["properties"]["source"]["enum"] == ["law", "public-data"]
    assert "통계표" not in detail["description"]
    assert inputs.offer({"kosis-data"}) == [values]
    for tool in lookup, detail, values:
        params = tool["parameters"]
        assert tool["strict"] and not params["additionalProperties"]
        assert params["required"] == list(params["properties"])


def test_kosis_code_lookup_requires_both_enabled_operations():
    sources = {"kosis-search", "kosis-data"}
    search, read, values = inputs.offer(sources)
    assert [t["name"] for t in (search, read, values)] == ["search_public", "read_public", "kosis_values"]
    assert "통계표" in read["description"]
    for key in sources:
        assert "read_public" not in [t["name"] for t in inputs.offer({key})]
    assert inputs.read(dict(result="S1"), "kosis-search", table_codes=True) == {}
    with pytest.raises(ValueError):
        inputs.read(dict(result="S1", article="제1조"), "kosis-search", table_codes=True)


def test_search_conditions_use_the_current_user_keyword_and_server_limits():
    assert inputs.search(dict(source="law", query="민법"), "민법") == ("law", dict(query="민법", display=3))
    for key in ("law", "law-cases", "law-interpretations"):
        _, args = inputs.search(dict(source=key, query="개인정보 보호법"), "개인정보보호법을 찾아줘")
        op = connector_openlaw.templates()[key]["operations"]["search"]
        assert connector_operations.values(op, args)["query"] == "개인정보 보호법"
    assert inputs.search(dict(source="public-data", query="공영주차장"), "공영 주차장 현황을 알려줘") == (
        "public-data", dict(query="공영주차장", limit=20))
    assert inputs.search(dict(source="kosis-search", query="주민등록인구"), "주민등록인구 통계표") == (
        "kosis-search", dict(keyword="주민등록인구", count=3))


@pytest.mark.parametrize("query,question", [
    ("문서제목", "첨부에 있는 내용을 찾아줘"), ("처리절차", "처리\n절차 알아봐줘"),
    ("통계표 찾아줘", "통계표 찾아줘?"), ("질문", "다른 주제"), ("", "공영주차장"),
    ("이메일", "이메일 sample@example.org"), ("도로", "도로 010-1234-1234"),
    ("학교", "학교 901231-1234567"), ("주택", "주택 사용자 API_KEY=value"),
    ("예산", "내부용 예산 자료"), ("이름", "이름 http://example.org"),
    ("가상인", "성명: 가상인"), ("계획", "계획.hwpx"), ("위치\n정보", "위치\n정보"), ("위치", "대외비 위치"),
    ("주민 12345", "주민 12345 검색"), ("ABCDEF123456", "ABCDEF123456 확인"),
    ("가" * 41, "가" * 41 + " 조회"), ([], "누락"),
])
def test_rejects_untrusted_and_private_text(query, question):
    with pytest.raises(ValueError):
        inputs.search(dict(source="public-data", query=query), question)


def test_input_shape_is_checked_even_if_a_provider_ignores_the_schema():
    for source in ("kosis-data", [], "unknown"):
        with pytest.raises(ValueError):
            inputs.search(dict(source=source, query="주차장"), "주차장 자료")
    with pytest.raises(ValueError):
        inputs.search(dict(source="public-data", query="주차장", limit=9), "주차장 자료")
    for args in ({"result": "1"}, {"result": "S0"}, {"result": "S1", "mst": "123"},
                 {"result": "S1", "article": "제1조 http://example.org"}):
        with pytest.raises(ValueError):
            inputs.read(args, "law")
    with pytest.raises(ValueError):
        inputs.read(dict(result="S1", article=None), "kosis-search")
    assert inputs.read(dict(result="S1"), "law") == {"articleNumber": "제1조"}
    assert inputs.read(dict(result="S1", article=None), "law") == {"articleNumber": "제1조"}
    assert inputs.read(dict(result="S1", article="제3조의2"), "law") == {"articleNumber": "제3조의2"}
    for source in ("public-data", "law-cases", "law-interpretations"):
        assert not inputs.read(dict(result="S1", article=None), source)
        with pytest.raises(ValueError):
            inputs.read(dict(result="S1", article="제1조"), source)


_ARGS = dict(orgId="101", tblId="DT_1B040A3", itmId="T20", objL1="11+26", prdSe="Y",
             startPrdDe="2023", endPrdDe="2024")


def test_kosis_preserves_table_and_checks_the_manual_contract():
    op = connector_kosis.templates()["kosis-data"]["operations"]["search"]
    raw = inputs.statistics(dict(_ARGS, objL2=None, objL3=None, objL4=None))
    assert raw == _ARGS == connector_operations.values(op, raw)
    assert inputs.statistics(_ARGS, private_context="서울·부산 11+26 T20") == raw
    with pytest.raises(ValueError):
        inputs.statistics(_ARGS, private_context="서울·부산 자료, 첨부한 문서의 분류 조건 참고")


@pytest.mark.parametrize("change", [
    dict(orgId=None), dict(orgId=101), dict(orgId="01012345678"), dict(tblId="ID?key=1"),
    dict(tblId="DT_" + "1" * 40), dict(prdSe="weekly"), dict(startPrdDe="2025"),
    dict(prdSe="D", startPrdDe="20240230", endPrdDe="20240301"), dict(endPrdDe="2450"),
    dict(objL1="1+2+3+4+5+6+7+8+9"), dict(objL1="11+11"), dict(objL1="ALL"),
    dict(objL1="010+1234+5678"), dict(objL2="PRIVATE"), dict(objL3="AB123456789"), dict(objL4="11&x=1"), dict(secret=None),
])
def test_kosis_blocks_unbounded_or_malformed_arguments(change):
    with pytest.raises(ValueError):
        inputs.statistics(dict(_ARGS, **change))
