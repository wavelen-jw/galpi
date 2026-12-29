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
