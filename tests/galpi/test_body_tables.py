"""Native variable-body tables are independent of any skill or document type."""

from copy import deepcopy
from zipfile import ZipFile

from fastapi import HTTPException
import lxml.etree as et
import pytest

from galpi.onedit.body_tables import BodyTables, parse_tables
from galpi.onedit.reading import BLANK


def test_parse_mixed_tables():
    lines = [
        "앞",
        "항목 | 산식 | 건수",
        ":--|:-:|--:",
        r"금년 | 가\|나 | 75",
        "전년 | | 0",
        "뒤",
        "|날짜|",
        "|---|",
        "|5월|",
        "참고",
    ]
    assert parse_tables(lines) == {
        1: (
            5,
            [["항목", "산식", "건수"], ["금년", "가|나", "75"], ["전년", "", "0"]],
            ["LEFT", "CENTER", "RIGHT"],
        ),
        6: (9, [["날짜"], ["5월"]], ["LEFT"]),
    }


@pytest.mark.parametrize(
    "text",
    [
        "일반 문장 | 구분\n다음 | 문장",
        "~~~gfm\n|A|B|\n|-|-|\n|C|D|\n~~~",
        "```\nA|B\n--|--\nC|D\n```",
        "|A|B|\n|--|--|\n|1|2|3|",
        "|A|B|\n|--|--|\n|1|",
        "|A|B|\n|--|--|--|",
        "a|b\n-|-foo-\nc|d",
        "a|b\n-|-\nc|d|extra",
    ],
)
def test_no_lossy_conversion(text):
    assert parse_tables(text.splitlines()) == {}


def _source():
    with ZipFile(BLANK) as z:
        h = et.fromstring(z.read("Contents/header.xml"))
        s = et.fromstring(z.read("Contents/section0.xml"))
    paragraph = deepcopy(s.find("{*}p"))
    paragraph.set("id", "42")
    paragraph[:] = [paragraph.findall("{*}run")[-1]]
    paragraph[0][:] = []
    s.append(paragraph)
    return h, s, paragraph


def test_styles_cells_and_unique_ids():
    h, s, p = _source()
    before = {
        el: et.tostring(el) for group in ["borderFill", "paraPr", "charPr"] for el in h.iter("{*}" + group)
    }
    prior = deepcopy(p)
    prior.set("id", "1")
    s.append(prior)
    page = s.find(".//{*}pagePr")
    page.set("width", "60500")
    page.find("{*}margin").attrib.update({"left": "3000", "right": "6000", "gutter": "500"})
    writer = BodyTables(h, s)
    assert writer.supported
    rows = [["항목", "제출 서류", "금액"], ["가", "증빙<br/>동의서", "50"], ["나", "", "<미정> & 확인"]]
    for slot in [p, prior]:
        writer.insert(slot, rows, ["LEFT", "CENTER", "RIGHT"])
    assert all(et.tostring(el) == content for el, content in before.items())
    ids = [item.get("id") for key in ["p", "tbl"] for item in s.iter("{*}" + key)]
    assert len(ids) == len(set(ids))
    fills = {b.get("id") for b in h.iter("{*}borderFill")}
    assert len(fills) == int(h.find(".//{*}borderFills").get("itemCnt"))
    paragraphs = {el.get("id"): el for el in h.iter("{*}paraPr")}
    chars = {el.get("id"): el for el in h.iter("{*}charPr")}
    for table in s.iter("{*}tbl"):
        assert table.get("pageBreak") == "CELL" and table.get("repeatHeader") == "1"
        pos = table.find("{*}pos")
        assert pos.get("treatAsChar") == "0" and pos.get("flowWithText") == "1"
        assert table.get("rowCnt") == "3" and table.get("colCnt") == "3"
        assert table.find("{*}sz").get("width") == "51000"
        assert len(table.findall(".//{*}tc")) == 9
        for y, tr in enumerate(table.findall("{*}tr")):
            assert sum(int(c.find("{*}cellSz").get("width")) for c in tr) == 51000
            for x, cell in enumerate(tr):
                assert cell.get("borderFillIDRef") in fills
                assert cell.get("header") == ("1" if y == 0 else "0")
                assert "<br/>".join(t.text or "" for t in cell.iter("{*}t")) == rows[y][x]
                run = cell.find(".//{*}run")
                bold = chars[run.get("charPrIDRef")].find("{*}bold")
                assert (bold is not None) == (y == 0)
                prop = paragraphs[cell.find(".//{*}p").get("paraPrIDRef")]
                assert prop.find("{*}align").get("horizontal") == (
                    "CENTER" if not y else ["LEFT", "CENTER", "RIGHT"][x]
                )


def test_do_not_replace_section_controls_or_existing_table():
    h, s, p = _source()
    writer = BodyTables(h, s)
    rows = [["항목"], ["값"]]
    with pytest.raises(HTTPException):
        writer.insert(s.find("{*}p"), rows, ["LEFT"])
    writer.insert(p, rows, ["LEFT"])
    with pytest.raises(HTTPException):
        writer.insert(p, rows, ["LEFT"])
    with pytest.raises(HTTPException):
        writer.insert(p.find(".//{*}tc/{*}subList/{*}p"), rows, ["LEFT"])
    assert not BodyTables(None, s).supported


@pytest.mark.parametrize("mapped", [True, False])
def test_independent_table_runs_inside_template_body(mapped):
    from io import BytesIO
    from galpi.onedit.template_fill import render

    header, section, p = _source()
    run = p.find("{*}run")
    et.SubElement(run, run.tag[:-3] + "t").text = "기존 내용" if mapped else "{{본문}}"
    original = BytesIO()
    with ZipFile(original, "w") as z:
        z.writestr("Contents/header.xml", et.tostring(header))
        z.writestr("Contents/section0.xml", et.tostring(section))
    prose = (
        "## 도서관 이용\n\n안내문\n도서관 | 좌석 수\n:---|---:\n본관 | 27\n\n"
        "|요일|시간|\n|---|:---:|\n|수|10:00~14:00|\n예약은 별도 접수"
    )
    raw, info = render(original.getvalue(), prose, slots={"P0_1": "본문"} if mapped else None)
    assert "본문" in info["filled"]
    with ZipFile(BytesIO(raw)) as z:
        output = et.fromstring(z.read("Contents/section0.xml"))
        styles = et.fromstring(z.read("Contents/header.xml"))
    assert len(output.findall(".//{*}tbl")) == 2
    assert "".join(output.itertext()) == "안내문도서관좌석 수본관27요일시간수10:00~14:00예약은 별도 접수"
    for node in output.iter("{*}tc"):
        assert styles.find(f".//{{*}}borderFill[@id='{node.get('borderFillIDRef')}']") is not None


def test_object_cell_requires_placement_handler():
    header, section, paragraph = _source()
    writer = BodyTables(header, section)
    with pytest.raises(HTTPException) as error:
        writer.insert(paragraph, [["개체"]], ["LEFT"], cells={(0, 0): (1, 1, [object()])})
    assert error.value.status_code == 422 and error.value.detail == "editor_template"
