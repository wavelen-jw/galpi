from io import BytesIO
from zipfile import ZipFile

import lxml.etree as et
import pytest
from fastapi import HTTPException

from galpi.onedit import reading, template_fill

TABLE = "|금액|내용|\n|---:|---|\n|200|새 항목|"


def parts(raw):
    with ZipFile(BytesIO(raw)) as z:
        return tuple(et.fromstring(z.read(f"Contents/{name}.xml")) for name in ("header", "section0"))


def fill(text, rule):
    template = reading.render("고정 문단\n서식 내용")
    return template_fill.render(
        template, "## 안내\n" + text, slots={"P0_1": "본문"}, properties={"P0_1": rule}
    )[0]


def test_outline_uses_the_font_size_and_reuses_styles():
    header, section = parts(
        fill(
            "1. 항목\n  가. 설명\n   나. 설명\n    (1) 단위\n2027. 3. 4.\n  일반 문장", {"indent": "outline"}
        )
    )
    original, first, a, b, nested, date, normal = section.findall("{*}p")
    assert date.get("paraPrIDRef") == normal.get("paraPrIDRef")
    assert a.get("paraPrIDRef") == b.get("paraPrIDRef")
    assert "".join(a.itertext()) == "가. 설명" and "".join(normal.itertext()) == "  일반 문장"
    size = int(header.find(f".//{{*}}charPr[@id='{a.find('{*}run').get('charPrIDRef')}']").get("height"))
    for p, level in [(first, 0), (a, 1), (nested, 2)]:
        style = header.find(f".//{{*}}paraPr[@id='{p.get('paraPrIDRef')}']")
        assert int(style.find(".//{*}margin/{*}left").get("value")) == level * size
        assert int(style.find(".//{*}margin/{*}intent").get("value")) < 0
    assert "고정 문단" in "".join(original.itertext())


def test_default_indents_are_untouched_and_fixed_regions_keep_text():
    _, section = parts(fill("1. 항목\n  가. 설명", {}))
    assert section[-2].get("paraPrIDRef") == section[-1].get("paraPrIDRef")
    assert "".join(section[-1].itertext()) == "  가. 설명"
    _, fixed = parts(fill("1. 항목\n" + TABLE, {"size": "fixed", "indent": "outline"}))
    assert not fixed.findall(".//{*}tbl") and "|200|새 항목|" in "".join(fixed.itertext())


def test_adjacent_list_and_table_preserve_order_and_literal_pipes():
    _, section = parts(fill("1. 수치\n" + TABLE + "\n  가. 단위\n일반 | 내용", {"indent": "outline"}))
    assert len(section.findall(".//{*}tc")) == 4
    assert "".join(section.itertext()).endswith("1. 수치금액내용200새 항목가. 단위일반 | 내용")


@pytest.mark.parametrize("mapped", [True, False])
def test_tables_cannot_bypass_existing_paragraph_budget(mapped):
    template = reading.render("고정 문단\n{{본문}}")
    with pytest.raises(HTTPException):
        template_fill.render(
            template, "## 안내\n" + TABLE + "\n|1|설명|" * 498, slots={"P0_1": "본문"} if mapped else None
        )


def test_reference_form_preserves_issuer_and_keeps_routing_outside_the_grid():
    from pathlib import Path
    from runpy import run_path
    from galpi.onedit.layout_map import targets

    spec = run_path(str(Path(__file__).parents[2] / "examples/official-letter/build_template.py"))
    raw = spec["build"]("시험 기관", "시험 기관장")
    mapping = spec["mapping"](raw)
    _, template = parts(raw)
    assert mapping["slots"].keys() <= {info["id"] for _, info in targets(template, 0)}
    for recipient in ["", "가 기관, 나 기관"]:
        text = "수신: 수신자 참조\n수신자: " + recipient if recipient else "수신: 가 기관"
        answer = text + "\n## 활동 안내\n1. 금액\n" + TABLE + "\n2. 안내 끝."
        result, _ = template_fill.render(
            raw, answer, slots=mapping["slots"], properties=mapping["properties"]
        )
        header, section = parts(result)
        grid, closing = section.findall(".//{*}tbl")
        assert len(grid.findall(".//{*}tc")) == 4
        assert closing.find("{*}pos").get("vertAlign") == "BOTTOM"
        signature = closing.find(".//{*}p")
        assert "".join(signature.itertext()) == "시험 기관장"
        style = header.find(f".//{{*}}paraPr[@id='{signature.get('paraPrIDRef')}']")
        assert style.find("{*}align").get("horizontal") == "CENTER"
        assert "".join(closing.findall("{*}tr")[1].itertext()) == (
            "수신자  " + recipient if recipient else ""
        )
        title = header.find(f".//{{*}}paraPr[@id='{section[3].get('paraPrIDRef')}']")
        edge = title.find("{*}border").get("borderFillIDRef")
        assert header.find(f".//{{*}}borderFill[@id='{edge}']/{{*}}bottomBorder").get("type") == "SOLID"
        assert "".join(section[2].itertext()) == "(경유)"


def test_mapped_table_cell_never_acquires_a_nested_table():
    _, section = parts(fill(TABLE, {}))
    from galpi.onedit.layout_map import targets

    position = next(info["id"] for _, info in targets(section, 0) if info["sample"] == "새 항목")
    result, _ = template_fill.render(fill(TABLE, {}), "## 항목\n" + TABLE, slots={position: "본문"})
    _, section = parts(result)
    assert len(section.findall(".//{*}tbl")) == 1
    assert "|200|새 항목|" in "".join(section.itertext())


def test_header_list_is_opt_in_and_does_not_read_body_labels():
    raw = reading.render("기관\n참여자 명단\n확인")
    slots = {"P0_1": "참여자", "P0_2": "본문"}
    text = "참여자: 운영팀\n참여자： 기획팀\n참여자: 운영팀\n## 안내\n참여자: 다음 회의에서 확정"
    for enabled in (False, True):
        properties = {"P0_1": {"repeated": "join"}} if enabled else {}
        result, summary = template_fill.render(raw, text, slots=slots, properties=properties)
        _, section = parts(result)
        assert "".join(section[1].itertext()) == ("운영팀, 기획팀" if enabled else "")
        assert "".join(section[2].itertext()) == "참여자: 다음 회의에서 확정"
        assert ("참여자" in summary["pending"]) != enabled


def test_align_existing_ending_and_numbered_list_only():
    rule = dict(indent="outline", listLabel="참고", endMark="완료.")
    _, section = parts(fill("본문\n참고 1. 공고 1부.\n참고 2. 서식 1부.\n\n완료.", rule))
    assert "".join(section[-2].itertext()) == "참고  1. 공고 1부."
    assert "".join(section[-1].itertext()) == "2. 서식 1부.  완료."
    assert section[-2].get("paraPrIDRef") != section[-1].get("paraPrIDRef")
    for keep in (
        "참고 1. 공고\n참고 3. 확인",
        "참고 1. 공고\n별도 설명\n2. 확인",
        "문서 완료.\n추가 설명",
        "표제와 내용",
    ):
        _, section = parts(fill(keep, rule))
        assert "".join(section.itertext()).endswith(keep.replace("\n", ""))
    _, section = parts(fill(TABLE + "\n완료.", rule))
    assert section[-2].find(".//{*}tbl") is not None
    assert "".join(section[-1].itertext()) == "  완료."
    _, section = parts(fill("문장. 완료.", rule))
    assert "".join(section[-1].itertext()) == "문장.  완료."
    _, section = parts(fill("문장. 완료.", dict(rule, size="fixed")))
    assert "".join(section[-1].itertext()) == "문장. 완료."


def test_repeated_header_and_explicit_affixes_in_example():
    from pathlib import Path
    from runpy import run_path

    spec = run_path(str(Path(__file__).parents[2] / "examples/official-letter/build_template.py"))
    raw = spec["build"]("예시 기관", "예시 기관장")
    layout = spec["mapping"](raw)
    text = "수신: 가 기관\n수신: 나 기관\n경유: 시청\n## 행사\n안내합니다.  끝."
    result, _ = template_fill.render(raw, text, slots=layout["slots"], properties=layout["properties"])
    _, section = parts(result)
    assert "".join(section[1].itertext()) == "수신  가 기관, 나 기관"
    assert "".join(section[2].itertext()) == "(경유)  시청"
    footer = section.find(".//{*}tbl")
    cell = footer.findall("{*}tr")[1].find("{*}tc")
    assert cell.get("hasMargin") == "1" and int(cell.find("{*}cellMargin").get("bottom")) > 0


def test_header_list_preserves_a_single_value_and_its_punctuation():
    raw = reading.render("기관\n참여자 명단\n확인")
    slots = {"P0_1": "참여자", "P0_2": "본문"}
    props = {"P0_1": {"repeated": "join"}}
    text = "참여자: 운영팀(09：30)\n## 안내\n참여자: 다음 회의에서 확정"
    result, summary = template_fill.render(raw, text, slots=slots, properties=props)
    _, section = parts(result)
    assert "".join(section[1].itertext()) == "운영팀(09：30)"
    assert "".join(section[2].itertext()) == "참여자: 다음 회의에서 확정"
    assert "참여자" not in summary["pending"]


@pytest.mark.parametrize("body", ["수신자: 본문 예시", "|수신자|담당자|\n|--|--|\n|가|나|"])
def test_header_only_field_never_borrows_from_body_or_table(body):
    template = reading.render("기관\n수신자 명단\n본문 위치")
    slots = {"P0_1": "수신자", "P0_2": "본문"}
    result, summary = template_fill.render(
        template, "## 안내\n내용\n" + body, slots=slots, properties={"P0_1": {"repeated": "join"}}
    )
    _, section = parts(result)
    assert "수신자" in summary["pending"]
    assert "".join(section[1].itertext()) == ""
    assert "".join(section[-1].itertext()) == ("수신자담당자가나" if "|" in body else body)


def test_header_only_field_does_not_remove_an_identical_line_from_the_body():
    template = reading.render("기관\n참여자\n본문 위치")
    slots = {"P0_1": "참여자", "P0_2": "본문"}
    result, _ = template_fill.render(
        template, "참여자: 가팀\n## 회의\n안내\n참여자: 가팀", slots=slots,
        properties={"P0_1": {"repeated": "join"}},
    )
    _, section = parts(result)
    assert ["".join(p.itertext()) for p in section] == ["기관", "가팀", "안내", "참여자: 가팀"]


def test_header_only_field_requires_a_title_boundary():
    template = reading.render("기관\n참여자\n원문 위치")
    result, summary = template_fill.render(
        template, "회의 안내\n참여자: 가팀", slots={"P0_1": "참여자", "P0_2": "전체"},
        properties={"P0_1": {"repeated": "join"}},
    )
    _, section = parts(result)
    assert summary["pending"] == ["참여자"]
    assert ["".join(p.itertext()) for p in section] == ["기관", "", "회의 안내", "참여자: 가팀"]


@pytest.mark.parametrize("subtitle", [True, False])
def test_leading_list_is_body_unless_a_subtitle_is_mapped(subtitle):
    template = reading.render("기관\n제목\n- 부제\n본문 위치")
    slots = {"P0_1": "제목", "P0_2": "부제" if subtitle else "비우기", "P0_3": "본문"}
    result, _ = template_fill.render(
        template, "## 안내\n- 첫째\n- 둘째\n\n세부 내용", slots=slots,
        properties={"P0_2": {"prefix": "- "}} if subtitle else {},
    )
    _, section = parts(result)
    paragraphs = ["".join(p.itertext()) for p in section]
    assert paragraphs == ["기관", "안내"] + ([] if subtitle else [""]) + ["- 첫째", "- 둘째", "세부 내용"]
