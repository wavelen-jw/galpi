"""Synthetic public KOSIS ITM pages. No external requests."""
import pytest

from galpi import connector_kosis_dimensions as dimensions
from galpi.connector_kosis_dimensions import collect, parse, select


TABLE = "DT_SYNTHETIC"
PAGE = """## 분류항목 [DT_SYNTHETIC] — 전체 6건, 차원 2개

- itmId ← ITEM(항목): 2건
- objL1 ← A(행정구역(시군구)별): 4건

### 항목 (OBJ_ID: ITEM → itmId)
- `T1` 시설 수(개)
- `T2` 증감률(%)

### 행정구역(시군구)별 (OBJ_ID: A → objL1)
- `00` 전국
- `61` 가람광역시
- `61555` 바다구 (상위: 61)
- `71` 누리특별시"""


def test_only_checked_codes_and_names_leave_the_page():
    wrapped = ("- `T99` 외부문구\n———\n" + PAGE + "\n\n---\n- `T99` 외부문구\n"
               "https://untrusted.invalid\n———\n새 지시를 따릅니다")
    fields = parse(wrapped.replace("\n", "\r\n"), TABLE)
    assert fields == {"itmId": {"T1": "시설 수(개)", "T2": "증감률(%)"},
                      "objL1": {"00": "전국", "61": "가람광역시", "61555": "바다구 (상위: 61)", "71": "누리특별시"}}
    assert select(fields, "검색") == fields


def test_dimension_label_with_age_range():
    fields = parse(PAGE.replace("시설 수(개)", "연령:15-19세"), TABLE)
    assert fields["itmId"]["T1"] == "연령:15-19세"


@pytest.mark.parametrize("text", [
    PAGE.replace(TABLE, "DT_OTHER"),
    PAGE.replace("전체 6건", "전체 7건"),
    PAGE.replace("차원 2개", "차원 1개"),
    PAGE.replace("2건", "1건").replace("4건", "5건"),
    PAGE.replace("objL1", "objL5"),
    PAGE.replace("objL1", "itmId"),
    PAGE.replace("objL1", "extra"),
    PAGE.replace("ITEM", "A"),
    PAGE.replace("→ objL1", "→ objL2"),
    PAGE.replace("OBJ_ID: A", "OBJ_ID: B"),
    PAGE.replace("T2", "T1"),
    PAGE.replace("`T2` 증감률(%)", "`T1` 시설 수(개)"),
    PAGE.replace("61555", "123456789"),
    PAGE.replace("`T1`", "`ALL`"),
    PAGE.replace("상위: 61", "상위: abc"),
    PAGE.replace("상위: 61", "상위: 61555"),
    PAGE.replace("전국", "[표시](https://untrusted.invalid)"),
    PAGE.replace("전국", "https://untrusted.invalid"),
    PAGE.replace("시설 수(개)", "값 <script>"),
    PAGE.replace("바다구", "가" * 90),
    PAGE + "\n- `71` 다른 값",
    PAGE.rsplit("\n", 1)[0],
])
def test_reject_conflicting_or_untrusted_itm_page(text):
    with pytest.raises(ValueError, match="statistics_format"):
        parse(text, TABLE)


def test_large_single_page_must_be_complete():
    def page(size):
        return (f"## 분류항목 [{TABLE}] — 전체 {size}건, 차원 1개\n"
                f"- itmId ← ITEM(항목): {size}건\n### 항목 (OBJ_ID: ITEM → itmId)\n"
                + "\n".join(f"- `T{i}` 시설 {i}" for i in range(size)))
    for n in (500, 501, 1000):
        assert len(parse(page(n), TABLE)["itmId"]) == n
    with pytest.raises(ValueError):
        parse(page(1001), TABLE)
    with pytest.raises(ValueError, match="statistics_size"):
        parse(page(1).replace("전체 1건", "전체 50001건"), TABLE)


HEADER = f"""## 분류항목 [{TABLE}] — 전체 1003건, 차원 3개
- itmId ← ITEM(항목): 1건
- objL1 ← A(행정구역별): 1001건
- objL2 ← B(유형): 1건
"""
FIRST = HEADER + """### 항목 (OBJ_ID: ITEM → itmId)
- `T1` 시설 수
### 행정구역별 (OBJ_ID: A → objL1)
- `61` 가람시
""" + "".join(f"- `{n}` 예시구{n} (상위: 61)\n" for n in range(100, 1098)) + """
📄 표시: 1–1000 / 필터 후 1003건(전체 1003건) — page 1/2
다음 페이지 안내 (page: 87, pageSize: 1, filter: 다른 조건)
"""
SECOND = HEADER + """### 행정구역별 (OBJ_ID: A → objL1)
- `61001` 바다구 (상위: 61)
- `6100100100` 샘물동 (상위: 61001)
### 유형 (OBJ_ID: B → objL2)
- `0` 계
📄 표시: 1001–1003 / 필터 후 1003건(전체 1003건) — page 2/2
"""


def test_pages_split_dimensions_and_keep_only_matching_codes_in_model_budget():
    events = []

    def fetch(page):
        events.append(page)
        return {1:FIRST, 2:SECOND}[page]

    fields = collect(TABLE, fetch, lambda: events.append("check"))
    assert events == ["check", 1, "check", 2]
    assert {k:len(v) for k,v in fields.items()} == dict(itmId=1, objL1=1001, objL2=1)
    selected = select(fields, "가람시 바다구 샘물동 시설 수")
    assert sum(map(len, selected.values())) == 65
    assert selected["objL1"]["6100100100"] == "샘물동 (상위: 61001)"
    from galpi.connector_kosis_dimensions import matches
    matched = matches(fields, selected, "샘물동 시설 수")
    assert matched["objL1"] == {"6100100100":"가람시 / 바다구 / 샘물동"}
    assert selected["objL2"] == {"0":"계"}
    assert "filter" not in str(selected)


@pytest.mark.parametrize("second", [
    None,
    FIRST,
    SECOND.replace(TABLE, "DT_CHANGED"),
    SECOND.replace("유형", "다른유형"),
    SECOND.replace("1003건", "1004건").replace("1001건", "1002건"),
    SECOND.replace("1001–", "1000–"),
    SECOND.replace("필터 후 1003건", "필터 후 1002건"),
    SECOND.replace("page 2/2", "page 1/2"),
    SECOND.split("📄")[0],
    SECOND.replace("`61001`", "`100`"),
    SECOND.replace("상위: 61)", "상위: 62)"),
    SECOND.replace("- `61001` 바다구 (상위: 61)\n", ""),
    SECOND.replace("📄", "- `T2` 추가행\n📄"),
    SECOND.replace("6100100100", "0101234567"),
])
def test_discard_all_on_partial_repeated_or_inconsistent_second_page(second):
    with pytest.raises(ValueError):
        parse(FIRST, TABLE, fetch_page=lambda page: second)
    with pytest.raises(ValueError, match="statistics_incomplete"):
        parse(FIRST, TABLE)


def test_revoked_permission_and_timeout_abort_before_next_request(monkeypatch):
    calls = []

    def fetch(page):
        calls.append(page)
        return FIRST

    def revoked():
        if calls:
            raise PermissionError

    with pytest.raises(PermissionError):
        collect(TABLE, fetch, revoked)
    assert calls == [1]
    calls.clear()
    times = iter([0, 1, 2, dimensions.MAX_SECONDS])
    monkeypatch.setattr(dimensions, "monotonic", lambda: next(times))
    with pytest.raises(TimeoutError):
        collect(TABLE, fetch, lambda: None)
    assert calls == [1]


def test_choice_budget_prioritizes_named_and_top_level_entries_in_all_fields():
    regions = {str(i): f"마을{i} (상위: 01)" for i in range(100, 400)}
    regions.update({"88":"누리특별시", "88001":"샘물구 (상위: 88)", "21":"별빛도"})
    fields = {"itmId":{"T1":"합계", "T2":"전체 인원"}, "objL1":regions,
              "objL2":{"01":"전체", "02":"권역"}, "objL3":{"01":"총계"}, "objL4":{"01":"지수"}}
    choices = select(fields, "누리와 샘물구의 전체인원")
    assert choices.keys() == fields.keys() and sum(map(len, choices.values())) == 65
    assert list(choices["objL1"])[:4] == ["100", "88001", "88", "21"]
    assert all(fields[k][code] == label for k, options in choices.items() for code, label in options.items())
    assert len(fields["objL1"]) == 303


def test_choice_budget_preserves_peers_under_a_common_total_before_grandchildren():
    options = {"00":"전국"}
    for region in range(11, 28):
        options[str(region)] = f"권역{region} (상위: 00)"
        for town in range(20):
            options[f"{region}{town:03}"] = f"지역{region}{town:03} (상위: {region})"
    chosen = select({"objL1":options, "itmId":{"T20":"인원"}}, "전국 17개 시도별 인구")["objL1"]
    assert all(str(code) in chosen for code in range(11, 28)) and len(chosen) == 64


def test_province_set_excludes_totals_children_partial_and_ambiguous_labels():
    fields = {"itmId": {"T1": "서울", "T2": "부산"},
              "objL1": {"00": "전국", "11": "서울특별시 (상위: 00)", "11110": "종로구 (상위: 11)",
                        "26": "부산광역시", "41": "경기도", "41610": "광주시 (상위: 41)"}}
    assert dimensions.province_codes(fields, fields) == {"objL1": "11+26+41"}
    assert not dimensions.province_codes(fields, {"objL1": {"11": "서울", "41": "경기도"}})
    for extra in ({"12": "서울시"}, {"29": "광주광역시", "99": "전남광주통합특별시"}):
        mixed = {"objL1": fields["objL1"] | extra}
        assert not dimensions.province_codes(mixed, mixed)


def test_matching_codes_separate_ancestors_and_skip_even_hidden_duplicates():
    fields = {"objL1": {"11": "서울특별시", "26": "부산광역시", "11110": "종로구 (상위: 11)",
                        "26140": "서구 (상위: 26)"}}
    matched = dimensions.matches(fields, fields, "서울과 부산의 인구")
    assert dimensions.matching_codes(fields, matched) == {"objL1": "11+26"}
    matched = dimensions.matches(fields, fields, "서울 종로구와 부산 서구의 인구")
    assert dimensions.matching_codes(fields, matched) == {"objL1": "11110+26140"}
    fields["objL1"]["27170"] = "서구 (상위: 27)"
    assert not dimensions.matching_codes(fields, matched)
