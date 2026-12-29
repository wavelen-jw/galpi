"""Public lookup arguments. All checks run before the transport is constructed."""
import pytest

from galpi import connector_auto_inputs as inputs, connector_kosis, connector_operations, connector_openlaw


def test_offers_strict_tools_only_for_available_operations():
    assert not inputs.offer({"withdrawn"})
    tables, = inputs.offer({"kosis-search"})
    assert tables["name"] == "search_public"
    assert tables["parameters"]["properties"]["source"]["enum"] == ["kosis-search"]
    lookup, detail, values, analyse, law, compare = inputs.offer({"law", "public-data", "kosis-data", "retired"})
    assert [tool["name"] for tool in (lookup, detail, values)] == ["search_public", "read_public", "kosis_values"]
    assert lookup["parameters"]["properties"]["source"]["enum"] == ["law", "public-data"]
    assert "통계표" not in detail["description"]
    assert inputs.offer({"kosis-data"}) == [values]
    assert analyse["name"] == "analyze_public_file"
    assert all(t["name"] != analyse["name"] for t in inputs.offer({"law", "kosis-search"}))
    assert law["name"] == "consult_law"
    assert law["parameters"]["properties"]["operation"]["enum"] == ["articles", "compare"]
    assert compare["name"] == "compare_public"
    for tool in lookup, detail, values, analyse, law, compare:
        params = tool["parameters"]
        assert tool["strict"] and not params["additionalProperties"]
        assert params["required"] == list(params["properties"])


@pytest.mark.parametrize("args", [
    {"url":"https://example.org"}, {"result":"../../secret"}, {"result":"S0"},
    {"filter_column":"지역"}, {"filter_value":"가람"}, {"group_by":["지역"]},
    {"numeric_column":""}, {"numeric_column":"열" * 81}, {"filter_column":"지역","filter_value":"010-1234-5678"},
])
def test_file_arguments_are_checked_before_download(args):
    with pytest.raises(ValueError):
        inputs.file_options({"result":"S1", **args})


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
    assert inputs.search(dict(source="public-data", query="전국 보건소 표준데이터"), "전국 보건소 표준데이터 목록") == (
        "public-data", dict(query="보건소", limit=20))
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


def test_long_codes_only_from_the_verified_classification():
    args = dict(_ARGS, objL1="6100100100+6200100100")
    areas = {"6100100100": "샘물동", "6200100100": "바다동"}
    verified = {"itmId":{"T20":"건수"}, "objL1":areas}
    assert inputs.statistics(args, private_context="샘물동과 바다동", verified=verified) == args
    for invalid in (None, {"objL2":areas}, {"objL1":{"6100100100":"샘물동"}}):
        with pytest.raises(ValueError):
            inputs.statistics(args, private_context="T20 6100100100+6200100100", verified=invalid)
    for key, code in (("objL1", "0101234567"), ("itmId", "6100100100")):
        with pytest.raises(ValueError):
            inputs.statistics(dict(_ARGS, **{key:code}), verified={key:{code:"입력"}})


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


def test_many_codes_are_limited_to_this_verified_dimension_and_table():
    areas = {str(1010000000+i): f"가상지역{i}" for i in range(21)}
    verified = {"itmId":{"T20":"건수"}, "objL1":areas}
    params = dict(_ARGS, objL1="+".join(list(areas)[:17]))
    assert inputs.statistics(params, private_context="시도별 현황", verified=verified) == params
    with pytest.raises(ValueError):
        inputs.statistics(dict(params, objL1="+".join(areas)), private_context="시도별 현황", verified=verified)
    with pytest.raises(ValueError):
        inputs.statistics(dict(params, objL1=params["objL1"]+"+27"), private_context="27", verified=verified)
    with pytest.raises(ValueError):
        inputs.statistics(dict(params, objL2=params["objL1"]), private_context="시도별 현황", verified=verified)


def test_legal_links_use_only_allowed_operations_and_a_current_law():
    from galpi.connector_auto import PublicLookup
    source = dict(law={}, **{"law-cases":{}})
    lookup = PublicLookup(None, (), source)
    assert [t["name"] for t in lookup.menu(lookup.tools, "가상법")] == ["search_public"]
    lookup.hits["S1"] = "law", dict(locator="234:20250101:가상법")
    lookup.menu(lookup.tools, "가상법")
    assert "consult_law" in lookup.offered
    args = dict(operation="cases", result="S1", article="제3조")
    key, action, req, _ = lookup._plan("consult_law", args, "가상법 제3조 관련 판례")
    assert key == "law-cases" and action == "consult_law" and req["args"]["ref_law"] == "가상법 제3조"
    _, _, direct, _ = lookup._plan("search_public", dict(source=key, query="가상법 제3조"), "가상법 제3조 판례")
    assert direct["args"] == req["args"]
    with pytest.raises(ValueError):
        lookup._plan("consult_law", dict(args, operation="interpretations"), "가상법")
    with pytest.raises(ValueError):
        lookup._plan("consult_law", dict(result="S1", operation="articles", query="질문밖"), "가상법")
    with pytest.raises(ValueError):
        lookup._plan("consult_law", dict(args, url="https://example.org"), "가상법")
    lookup.hits["S1"] = "law-cases", dict(locator="234:20250101:가상법")
    with pytest.raises(ValueError):
        lookup._plan("consult_law", args, "가상법")


def test_exhausted_menu_returns_control_to_model_without_reusing_tools():
    from galpi.connector_auto import PublicLookup
    lookup = PublicLookup(None, (), {"public-data":{},"law":{}})
    lookup.menu(lookup.tools, "가상법")
    lookup.calls = 8
    assert lookup.offered and lookup.menu(lookup.tools, "가상법") == [] and not lookup.offered
    lookup.hits.update(S1=("law",{}), S2=("public-data", {}))
    assert lookup.combined and lookup.menu(lookup.tools, "가상법")
    lookup.calls = 12
    assert not lookup.menu(lookup.tools, "가상법") and not lookup.offered
