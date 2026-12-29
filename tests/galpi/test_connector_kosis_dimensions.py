"""A synthetic public KOSIS ITM page. No external requests."""
import pytest

from galpi.connector_kosis_dimensions import parse, select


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


def test_limit_applies_to_entire_page():
    def page(size):
        return (f"## 분류항목 [{TABLE}] — 전체 {size}건, 차원 1개\n"
                f"- itmId ← ITEM(항목): {size}건\n### 항목 (OBJ_ID: ITEM → itmId)\n"
                + "\n".join(f"- `T{i}` 시설 {i}" for i in range(size)))
    assert len(parse(page(500), TABLE)["itmId"]) == 500
    with pytest.raises(ValueError):
        parse(page(501), TABLE)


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
