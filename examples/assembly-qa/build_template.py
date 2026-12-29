"""Build a two-column question sheet from the bundled blank page and layout measurements."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import lxml.etree as ET

from galpi.onedit.body_tables import BodyTables, _HC, _HH, _HP, _register
from galpi.onedit.reading import BLANK
from galpi.onedit.layout_map import targets


def _layout(header, section):
    chars = header.find(".//{*}charProperties")
    paras = header.find(".//{*}paraProperties")
    borders = header.find(".//{*}borderFills")
    auto_left = header.find(".//{*}tabPr[@autoTabLeft='1']").get("id")

    def char(face, pt, *, bold=False, color="#000000", ratio=100):
        style = deepcopy(chars[0])
        style.attrib.update(dict(height=str(pt * 100), textColor=color))
        for group in header.iter(_HH + "fontface"):
            font = group.find(f"{{*}}font[@face='{face}']")
            if font is None:
                font = ET.SubElement(
                    group, _HH + "font", id=str(len(group)), face=face, type="TTF", isEmbedded="0"
                )
                group.set("fontCnt", str(len(group)))
            lang = group.get("lang").lower()
            style.find("{*}fontRef").set(lang, font.get("id"))
            style.find("{*}ratio").set(lang, str(ratio))
        if bold:
            style.insert(style.index(style.find("{*}offset")) + 1, ET.Element(_HH + "bold"))
        return _register(chars, style)

    def para(align, *, hang=0, left=0, before=0, spacing=160, grid=True, tab="0"):
        style = deepcopy(paras[0])
        style.set("snapToGrid", str(int(grid)))
        style.set("tabPrIDRef", tab)
        style.find("{*}align").set("horizontal", align)
        if align != "JUSTIFY":
            style.find("{*}breakSetting").set("breakNonLatinWord", "BREAK_WORD")
        for line in style.iter("{*}lineSpacing"):
            line.set("value", str(spacing))
        for margin in style.iter("{*}margin"):
            factor = 2 if margin.getparent().tag == _HP + "default" else 1
            for key, value in (("intent", -hang), ("left", left), ("prev", before)):
                margin.find("{*}" + key).set("value", str(value * factor))
        return _register(paras, style)

    def border(fill=None, *, gap=False):
        style = deepcopy(borders[0])
        for edge in ("left", "right", "top", "bottom"):
            kind = "NONE" if gap and edge in ("top", "bottom") else "SOLID"
            style.find("{*}" + edge + "Border").attrib.update(dict(type=kind, width="0.12 mm"))
        if fill:
            brush = ET.SubElement(style, _HC + "fillBrush")
            ET.SubElement(brush, _HC + "winBrush", faceColor=fill, hatchColor="#FF000000", alpha="0")
        return _register(borders, style)

    grid = border()
    center = para("CENTER")
    heading = para("CENTER", spacing=140, grid=False, tab=auto_left)
    emphasis = char("맑은 고딕", 11, bold=True)
    note = char("맑은 고딕", 11, bold=True, color="#1E7452", ratio=95)
    regular = char("맑은 고딕", 11)

    # Keep the section controls in the first paragraph. The two tables are siblings.
    first = section.find(_HP + "p")
    setup = first.find(_HP + "run")
    first.remove(setup)
    second = deepcopy(first)
    second.set("id", "1")
    section.append(second)
    tables = BodyTables(header, section)

    def table(anchor, values, widths, heights, *, inline=False):
        tables.insert(anchor, values, ["LEFT"] * len(widths))
        t = anchor.find(".//{*}tbl")
        t.attrib.update(dict(borderFillIDRef=grid, numberingType="TABLE", zOrder="0" if inline else "1"))
        if not inline:
            # TABLE keeps a question and its answer in the same row fragment.
            # A positive vertical offset disables this rule for paragraph-anchored tables.
            t.set("pageBreak", "TABLE")
        t.find("{*}sz").attrib.update(dict(width=str(sum(widths)), height=str(sum(heights))))
        t.find("{*}pos").attrib.update(
            dict(
                treatAsChar=str(int(inline)),
                horzRelTo="PARA" if inline else "COLUMN",
                vertOffset="0",
            )
        )
        outer = "283" if inline else "141"
        side = "141" if inline else "510"
        t.find("{*}outMargin").attrib.update(dict(left=outer, right=outer, top=outer, bottom=outer))
        inner = dict(left=side, right=side, top="141", bottom="141")
        t.find("{*}inMargin").attrib.update(inner)
        for y, row in enumerate(t.findall("{*}tr")):
            for x, cell in enumerate(row.findall("{*}tc")):
                head = not inline and y == 0
                cell.attrib.update(dict(header=str(int(head)), hasMargin=str(int(head))))
                cell.find("{*}cellSz").attrib.update(dict(width=str(widths[x]), height=str(heights[y])))
                margin = inner if inline or (x and y) else dict.fromkeys(inner, "0")
                cell.find("{*}cellMargin").attrib.update(margin)
        return t.findall("{*}tr/{*}tc")

    def format_cell(cell, line, *styles, vertical="CENTER"):
        cell.set("borderFillIDRef", line)
        body = cell.find("{*}subList")
        body.set("vertAlign", vertical)
        for p, (para_id, char_id) in zip(body.findall("{*}p"), styles, strict=True):
            p.set("paraPrIDRef", para_id)
            p.find("{*}run").set("charPrIDRef", char_id)

    label, gap, title = table(
        first, [["참고1", "", " 예상쟁점 및 답변 방향"]], [3470, 848, 41675], [2414], inline=True
    )
    first.insert(0, setup)
    first.set("paraPrIDRef", para("JUSTIFY", spacing=80))
    format_cell(label, border("#000080"), (center, char("HY헤드라인M", 12, bold=True, color="#FFFFFF")))
    format_cell(gap, border(gap=True), (center, char("HY헤드라인M", 13)))
    format_cell(title, grid, (para("JUSTIFY"), char("HY헤드라인M", 12)))

    # A minimum row height leaves room to grow with the new text. Both cells
    # contain two empty paragraphs so a repeated row can retain each style.
    left, right, question, answer = table(
        second, [["질문요지", "답 변 요 지"], ["<br>", "<br>"]], [15796, 30359], [2248, 2248]
    )
    second.set("paraPrIDRef", para("JUSTIFY", hang=2722, spacing=180, tab=auto_left))
    shade = border("#E3F4E3")
    for cell in (left, right):
        format_cell(cell, shade, (heading, emphasis))
    format_cell(
        question,
        grid,
        (para("LEFT", hang=1372), emphasis),
        (para("LEFT", hang=1468, before=1000), note),
    )
    format_cell(
        answer,
        grid,
        (para("LEFT", hang=1616, left=200, before=500, grid=False, tab=auto_left), regular),
        (para("LEFT", hang=1456, left=200, before=500, grid=False, tab=auto_left), regular),
        vertical="TOP",
    )


def build():
    output = BytesIO()
    with ZipFile(BLANK) as source, ZipFile(output, "w") as target:
        header = ET.fromstring(source.read("Contents/header.xml"))
        section = ET.fromstring(source.read("Contents/section0.xml"))
        _layout(header, section)
        package = ET.fromstring(source.read("Contents/content.hpf"))
        metadata = package.find("{*}metadata")
        for meta in metadata.findall("{*}meta"):
            metadata.remove(meta)
        changed = {
            "Contents/header.xml": header,
            "Contents/section0.xml": section,
            "Contents/content.hpf": package,
        }
        for entry in source.infolist():
            name = entry.filename
            if name in ("META-INF/rhwp-hwp5-origin", "Preview/PrvImage.png"):
                continue
            data = source.read(name)
            if name in changed:
                data = ET.tostring(changed[name], encoding="UTF-8", xml_declaration=True)
            elif name == "Preview/PrvText.txt":
                data = b""
            target.writestr(deepcopy(entry), data)
    return output.getvalue()


def mapping(data):
    with ZipFile(BytesIO(data)) as package:
        root = ET.fromstring(package.read("Contents/section0.xml"))
    anchor, = (item["id"] for _, item in targets(root, 0) if "repeatTable" in item)
    return dict(sha256=sha256(data).hexdigest(), slots={anchor: "전체"},
                properties={anchor: {"tableRows": "repeat", "rowNumber": "circled"}})


if __name__ == "__main__":
    data = build()
    Path("blank.hwpx").write_bytes(data)
    Path("layout.json").write_text(json.dumps(mapping(data), ensure_ascii=False, indent=2), encoding="utf-8")
