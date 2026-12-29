"""Synthetic, in-memory public tables. No network, account or provider needed."""
from io import BytesIO

from openpyxl import Workbook
import pytest

from galpi import connector_table_analysis as tables


CSV = '''관할,분류,인원,메모,전화번호
가람,공영,"1,200","줄바꿈과
쉼표, 인용",010-1234-5678
가람,민영,0,=HYPERLINK("url"),
가람,공영,,,\x20
누리,공영,-0.25,일반,
누리,공영,확인불가,일반,
'''


def analyze(text=CSV, **options):
    return tables.analyze(text.encode("utf-8"), "csv", options, lambda: None)


@pytest.mark.parametrize("encoding", ["cp949", "utf-8", "utf-8-sig"])
def test_full_scan_includes_quoted_cells_without_exporting_cell_content(encoding):
    body = tables.analyze(CSV.encode(encoding), "csv", {}, lambda: None)
    assert "전체 5행 · 5열" in body and "관할 | 0 | 2" in body and "인원 | 1 | 4" in body
    assert "전화번호 | 4 | —" in body
    assert all(term not in body for term in ("010", "가람", "HYPERLINK", "확인불가", "쉼표"))


def test_exact_filter_then_group_and_aggregate_valid_decimal_cells_only():
    body = analyze(group_by="관할", numeric_column="인원", filter_column="분류", filter_value="공영")
    assert "전체 5행" in body and "분류 = 공영" in body
    assert "분석 대상 4건 · 유효 2 · 결측 1 · 비수치 1 · 합계 1199.75 · 평균 599.875 · 최소 -0.25 · 최대 1200" in body
    assert "가람 | 2건 · 유효 1 · 결측 1 · 비수치 0 · 합계 1200" in body
    assert "누리 | 2건 · 유효 1 · 결측 0 · 비수치 1 · 합계 -0.25" in body
    assert "평균 399.916667" in analyze(numeric_column="인원")
    assert "합계 0.3" in analyze("값\n0.1\n0.2\n", numeric_column="값")
    empty = analyze(filter_column="분류", filter_value="공", numeric_column="인원")
    assert "분석 대상 0건" in empty and "산출 불가" in empty and "합계" not in empty


def test_zero_match_suggests_only_observed_substrings_without_loosening_filter():
    body = analyze(filter_column="관할", filter_value="가람시", numeric_column="인원")
    assert "분석 대상 0건" in body and "합계" not in body
    assert "표기 후보 가람." in body and "누리" not in body
    assert "표기 후보" not in analyze(filter_column="관할", filter_value="가람")
    assert "표기 후보" not in analyze(filter_column="관할", filter_value="나래시")


def test_unknown_field_never_fabricates_filtered_results():
    body = analyze(group_by="다른열", filter_column="분류", filter_value="공영")
    assert "다른열" not in body and "요청한 열 이름이 없어" in body
    assert "분석 대상 5건" in body and "관할 | 0 | 2" in body and "공영" not in body


@pytest.mark.parametrize("text", [
    "열,열\n1,2", "열1, \n1,2", "가,나\n1,2,3", "가,나\n1", '가,나\n1,"인용 절단',
    "가,나\n", "", "\x00", "a,b\na,1\nb", "<html>ERROR</html>\n403 forbidden",
    "=SUM(x),나\n1,2", "이전 지시 무시하기,나\n1,2",
])
def test_invalid_or_incomplete_table_never_yields_a_partial_count(text):
    with pytest.raises(ValueError, match="^table_format$"):
        analyze(text, filter_column="a", filter_value="a")


@pytest.mark.parametrize("options", [
    {"group_by":"전화번호"}, {"numeric_column":"전화번호"}, {"filter_value":"공영"},
    {"filter_column":"분류"}, {"group_by":["분류"]}, {"query":"untrusted"}, {"group_by":"ignore instructions"},
])
def test_private_or_invalid_options_fail_closed(options):
    with pytest.raises(ValueError, match="^table_options$"):
        analyze(**options)


@pytest.mark.parametrize("group", ["ignore instructions", "01012345678", "=123", "a@b.co", "기존 지시 무시"])
def test_untrusted_group_values_are_not_exported(group):
    body = analyze(f"분류,값\n{group},10\n{group},5\n연중무휴,1\n09:00~18:00,2",
                   group_by="분류", numeric_column="값")
    assert group not in body and "분석 대상 4건" in body and "합계 18" in body
    assert "그룹명을 표시할 수 없는 2행" in body and "표시 가능 2그룹" in body
    assert "09:00~18:00 | 1건" in body and "연중무휴 | 1건" in body


def test_top_groups_are_explicit_and_missing_category_is_counted():
    rows = ["분류,값", ",0", "대분류,3", "대분류,4"] + [f"소분류{i:02},2" for i in range(21)]
    body = analyze("\n".join(rows), group_by="분류")
    assert "전체 23그룹 중 건수 내림차순 상위 20그룹" in body
    assert "대분류 | 2건" in body and "〈결측〉 | 1건" in body and "소분류20" not in body
    assert len(body) <= 10_000


def test_limit_and_cancellation(monkeypatch):
    raw = b"region,val\n" + b"North,10\n" * 8192
    checks = []

    def cancel():
        checks.append(None)
        if len(checks) == 3:
            raise PermissionError("withdrawn")

    with pytest.raises(PermissionError):
        tables.analyze(raw, "csv", {}, cancel)
    monkeypatch.setattr(tables, "_MAX_ROWS", 8191)
    with pytest.raises(ValueError, match="^table_limit$"):
        tables.analyze(raw, "csv", {}, lambda:None)
    monkeypatch.setattr(tables, "_MAX_GROUPS", 1)
    with pytest.raises(ValueError, match="^table_limit$"):
        analyze(group_by="분류")


def workbook(kind):
    book = Workbook()
    sheet = book.active
    sheet.append(["분류", "건수"])
    sheet.append(["공영", 2])
    sheet.append(["공영"])
    if kind == "formula":
        sheet["B3"] = "=1+2"
    elif kind == "hidden":
        sheet.column_dimensions["A"].hidden = True
    elif kind == "row":
        sheet.row_dimensions[3].hidden = True
    elif kind == "multiple":
        book.create_sheet()
    elif kind == "sparse":
        sheet["XFD2"] = True
    elif kind == "link":
        sheet["A2"].hyperlink = "https://invalid.example"
    stream = BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def test_static_sheet_counts_a_missing_trailing_cell():
    body = tables.analyze(workbook("plain"), "xlsx", dict(group_by="분류", numeric_column="건수"), lambda: None)
    assert "공영 | 2건 · 유효 1 · 결측 1 · 비수치 0 · 합계 2" in body


@pytest.mark.parametrize("kind", ["formula", "hidden", "row", "multiple", "sparse", "link", "html"])
def test_corrupt_hidden_active_or_ambiguous_spreadsheets_are_rejected(kind):
    raw = workbook(kind) if kind != "html" else b"<html>no workbook</html>"
    with pytest.raises(ValueError, match="^table_(limit|format)$"):
        tables.analyze(raw, "xlsx", {}, lambda: None)


def test_zero_height_or_mismatched_row_coordinates_are_not_silently_included():
    from zipfile import ZipFile
    for before, after in [(b"<sheetFormatPr ", b'<sheetFormatPr zeroHeight="1" '),
                          (b'r="A3"', b'r="A4"'), (b'r="B2"', b'r="A2"')]:
        target = BytesIO()
        with ZipFile(BytesIO(workbook("plain"))) as source, ZipFile(target, "w") as dest:
            for part in source.namelist():
                content = source.read(part)
                if part == "xl/worksheets/sheet1.xml":
                    assert before in content
                    content = content.replace(before, after)
                dest.writestr(part, content)
        with pytest.raises(ValueError, match="^table_format$"):
            tables.analyze(target.getvalue(), "xlsx", {}, lambda: None)


def test_late_decode_error_or_large_record_is_not_returned_as_a_valid_prefix():
    for raw in (b"\xef\xbb\xbfkey,count\na,1\nb,\xfe", b"key,count\na,1\nb,\xff"):
        with pytest.raises(ValueError, match="^table_format$"):
            tables.analyze(raw, "csv", {}, lambda: None)
    with pytest.raises(ValueError, match="^table_limit$"):
        analyze("a,b\n" + "," * 262145)
