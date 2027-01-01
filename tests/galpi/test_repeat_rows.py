"""Repeat a table selected in the skill editor, regardless of its subject or column order."""
import lxml.etree as et
import pytest
from fastapi import HTTPException

from galpi.onedit import layout_map, template_fill
from tests.galpi.test_variable_body import fill, parts

BASE = "|지 역|기간|행사|\n|---|---|---|\n|기존A|이전|내용|\n|기존B|이전|내용|"
HEAD = "|행사|지역|기간|\n|---|---|---|"
DATA = r"|공연\|전시<br>체험 [S4]|산동|**이틀**|"


def example():
    raw = fill(BASE, {})
    root = parts(raw)[1]
    item, = [item for _, item in layout_map.targets(root, 0) if "repeatTable" in item]
    assert item["repeatTable"]["headers"] == ["지 역", "기간", "행사"]
    assert item["repeatTable"]["rows"] == 2
    return raw, item["id"]


@pytest.mark.parametrize("n", [1, 2, 7, 40])
def test_resize_reordered_headers_and_rich_cells(n):
    raw, pid = example()
    slots = {pid: "전체"}
    output, receipt = template_fill.render(raw, HEAD + ("\n"+DATA)*n, slots=slots,
                                           properties={pid: {"tableRows": "repeat"}})
    assert not receipt["pending"]
    root = parts(output)[1]
    table, = root.iter("{*}tbl")
    assert table.get("rowCnt") == str(n+1)
    rows = table.findall("{*}tr")
    assert len(rows) == n+1 and table.get("repeatHeader") == "1"
    assert "".join(rows[0].itertext()) == "지 역기간행사"
    assert all(c.get("header") == "1" for c in rows[0])
    assert "기존A" in "".join(parts(raw)[1].itertext())
    assert "기존" not in "".join(root.itertext())
    cells = parts(raw)[1].findall(".//{*}tbl/{*}tr")[1]
    for i, row in enumerate(rows[1:], 1):
        assert ["".join(c.itertext()) for c in row] == ["산동", "이틀", "공연|전시체험"]
        assert len(row[2].findall("{*}subList/{*}p")) == 2
        for x, cell in enumerate(row):
            assert cell.find("{*}cellAddr").get("rowAddr") == str(i)
            assert cell.find("{*}cellAddr").get("colAddr") == str(x)
            assert cell.find("{*}cellSz").attrib == cells[x].find("{*}cellSz").attrib
            assert cell.get("borderFillIDRef") == cells[x].get("borderFillIDRef")


@pytest.mark.parametrize("text", [
    HEAD, HEAD+"\n|a|b|", HEAD+"\n|a|b|c|d|", BASE.replace("기간","지역"),
    BASE.replace("행사","행사명"), BASE+"\n\n"+BASE, "```\n"+BASE+"\n```", "예시",
])
def test_invalid_or_ambiguous_input_does_not_leave_stale_or_partial_rows(text):
    raw, pid = example()
    with pytest.raises(HTTPException) as err:
        template_fill.render(raw, text, slots={pid: "전체"}, properties={pid: {"tableRows": "repeat"}})
    assert err.value.detail == "editor_table_headers"


def test_only_explicit_non_overlapping_binding():
    raw, pid = example()
    targets = {''.join(p.itertext()): item["id"] for p, item in layout_map.targets(parts(raw)[1], 0)}
    head = targets["지 역"]
    # The independent paragraph before the table may be bound alongside the repeat.
    template_fill.render(raw, BASE, slots={pid: "전체", targets["고정 문단"]: "제목"},
                         properties={pid: {"tableRows": "repeat"}})
    for key, slots in [(head, {head: "전체"}), (pid, {pid: "전체", head: "제목"}), (pid, {pid: "본문"})]:
        with pytest.raises(HTTPException) as err:
            template_fill.render(raw, BASE, slots=slots, properties={key: {"tableRows": "repeat"}})
        assert err.value.detail == "editor_table_rows"
    result = template_fill.render(raw, "## 변경", slots={pid: "제목"})[0]
    assert "기존B" in "".join(parts(result)[1].itertext())


@pytest.mark.parametrize("kind", ["merged", "protected", "control", "named", "locked", "duplicate"])
def test_no_repeat_offer_on_complex_or_protected_table(kind):
    root = parts(example()[0])[1]
    table = root.find(".//{*}tbl")
    cell = table.findall("{*}tr")[-1][-1]
    if kind == "merged":
        cell.find("{*}cellSpan").set("rowSpan", "2")
    elif kind == "protected":
        cell.set("protect", "1")
    elif kind == "control":
        et.SubElement(cell.find(".//{*}run"), "ctrl")
    elif kind == "named":
        cell.set("name", "sum")
    elif kind == "locked":
        table.set("lock", "1")
    elif kind == "duplicate":
        table.find("{*}tr")[1].find(".//{*}t").text = "지역"
    assert not any("repeatTable" in item for _, item in layout_map.targets(root, 0))


def test_native_space_header_and_other_body_table_survive():
    raw = fill("옛본문\n"+BASE, {})
    root = parts(raw)[1]
    t = root.find(".//{*}tc//{*}t")
    t.text = "지"
    et.SubElement(t, t.tag[:-1] + "fwSpace").tail = "역"
    meta, = [i["repeatTable"] for _, i in layout_map.targets(root, 0) if "repeatTable" in i]
    assert meta["headers"][0] == "지 역"
    pid, = [i["id"] for _, i in layout_map.targets(root, 0) if "repeatTable" in i]
    body, = [i["id"] for _, i in layout_map.targets(root, 0) if i["sample"] == "옛본문"]
    answer = "## 행사\n새본문\n" + HEAD + "\n"+DATA+"\n\n|물품|금액|\n|---|---|\n|깃발|200|"
    out = template_fill.render(raw, answer, slots={pid: "전체", body: "본문"},
                               properties={pid: {"tableRows": "repeat"}})[0]
    section = parts(out)[1]
    assert len(list(section.iter("{*}tbl"))) == 2
    text = "".join(section.itertext())
    assert text.count("산동") == 1 and "새본문" in text and "깃발" in text


def repeated_rows(body, **extra):
    raw, pid = example()
    out, _ = template_fill.render(raw, HEAD + "\n" + body, slots={pid: "전체"},
                                  properties={pid: {"tableRows": "repeat", **extra}})
    table, = parts(out)[1].iter("{*}tbl")
    rows = table.findall("{*}tr")
    assert table.get("rowCnt") == str(len(rows))
    assert int(table.find("{*}sz").get("height")) == sum(
        max(int(c.find("{*}cellSz").get("height")) for c in row) for row in rows
    )
    return [["".join(c.itertext()) for c in row] for row in rows[1:]]


def test_number_only_first_template_column_and_skip_only_leading_header_copies():
    header = "|행사|지 역|기간|\n"
    item = "|① 공연|㉑산동 ①<br>※ ② 노선|2026년|\n"
    body = header * 2 + item * 2 + "|행사|2026. 9. 1.|기간|\n" + header
    assert repeated_rows(body, rowNumber="circled") == [
        ["① 산동 ①※ ② 노선", "2026년", "① 공연"],
        ["② 산동 ①※ ② 노선", "2026년", "① 공연"],
        ["③ 2026. 9. 1.", "기간", "행사"],
        ["④ 지 역", "기간", "행사"],
    ]
    plain = repeated_rows(body)
    assert len(plain) == 6 and plain[0] == plain[1] == ["지 역", "기간", "행사"]
    assert plain[2] == plain[3] == ["㉑산동 ①※ ② 노선", "2026년", "① 공연"]


def test_numbering_ranges_and_no_empty_table_after_header_copies():
    rows = repeated_rows("|a|지역|기간|\n" * 51, rowNumber="circled")
    for i, mark in [(1, "①"), (20, "⑳"), (21, "㉑"), (35, "㉟"), (36, "㊱"), (50, "㊿"), (51, "(51)")]:
        assert rows[i-1][0] == mark + " 지역"
    with pytest.raises(HTTPException) as err:
        repeated_rows("|행사|지역|기간|", rowNumber="circled")
    assert err.value.detail == "editor_table_headers"


@pytest.mark.parametrize("rule", [
    {"rowNumber": "circled"}, {"tableRows": "repeat", "rowNumber": "other"},
    {"tableRows": "repeat", "rowNumber": "circled", "prefix": "다른 값"},
])
def test_numbering_requires_explicit_repeat_rule(rule):
    raw, pid = example()
    with pytest.raises(HTTPException) as err:
        template_fill.render(raw, BASE, slots={pid: "전체"}, properties={pid: rule})
    assert err.value.detail == "editor_table_rows"
