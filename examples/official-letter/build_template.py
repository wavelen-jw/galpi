"""Create an empty, reusable Korean dispatch form. No draft or saved document is read."""

from copy import deepcopy
import hashlib
import json
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import lxml.etree as ET

from galpi.onedit.reading import BLANK
from galpi.onedit.body_tables import _register, _HP, _HH


def build(agency, sender):
    output = BytesIO()
    with ZipFile(BLANK) as source, ZipFile(output, "w") as target:
        header = ET.fromstring(source.read("Contents/header.xml"))
        section = ET.fromstring(source.read("Contents/section0.xml"))
        paras = header.find(".//{*}paraProperties")
        chars = header.find(".//{*}charProperties")
        borders = header.find(".//{*}borderFills")

        def char(pt, bold=False):
            style = deepcopy(chars[0])
            style.set("height", str(pt * 100))
            refs = style.find("{*}fontRef")
            for lang in refs.attrib:
                refs.set(lang, "0")
            if bold:
                style.insert(style.index(style.find("{*}offset")) + 1, ET.Element(_HH + "bold"))
            return _register(chars, style)

        def border(edge, width, color):
            style = deepcopy(borders[0])
            style.find("{*}" + edge + "Border").attrib.update(dict(type="SOLID", width=width, color=color))
            return _register(borders, style)

        def para(align="LEFT", before=0, after=0, hang=0, spacing=160, line=None, keep=False):
            style = deepcopy(paras[0])
            style.find("{*}align").set("horizontal", align)
            style.find("{*}breakSetting").attrib.update(
                dict(breakNonLatinWord="BREAK_WORD", keepWithNext=str(int(keep)))
            )
            for space in style.iter("{*}lineSpacing"):
                space.set("value", str(spacing))
            for margin in style.iter("{*}margin"):
                for field, pt in [("prev", before), ("next", after), ("intent", -hang)]:
                    margin.find("{*}" + field).set(
                        "value", str((200 if margin.getparent().tag == _HP + "default" else 100) * pt)
                    )
            if line:
                style.find("{*}border").attrib.update(dict(borderFillIDRef=line, offsetBottom="0"))
            return _register(paras, style)

        first = section.find("{*}p")
        first.set("paraPrIDRef", para("CENTER", after=12, keep=True))
        title = first.findall("{*}run")[-1]
        title.clear()
        title.set("charPrIDRef", char(18, True))
        ET.SubElement(title, _HP + "t").text = agency

        def paragraph(parent, ident, style, font, text):
            p = ET.SubElement(
                parent,
                _HP + "p",
                id=str(ident),
                paraPrIDRef=style,
                styleIDRef="0",
                pageBreak="0",
                columnBreak="0",
                merged="0",
            )
            r = ET.SubElement(p, _HP + "run", charPrIDRef=font)
            if text:
                ET.SubElement(r, _HP + "t").text = text
            return r

        label = char(12)
        label_style = para(hang=36, keep=True)
        paragraph(section, 1, label_style, label, "수신  {{수신}}")
        paragraph(section, 2, label_style, label, "(경유)")
        line = border("bottom", "0.25 mm", "#202020")
        paragraph(section, 3, para(hang=36, line=line, keep=True), label, "제목  {{제목}}")
        paragraph(section, 4, para(before=4), char(13), "{{본문}}")
        # A bottom-anchored closing block. All unknown approval and address fields are empty.
        small = char(9)
        plain = para(spacing=130)
        signature = para("CENTER", spacing=150)
        signature_char = char(15, True)
        sep = border("top", "2.0 mm", "#C0C0C0")
        block = [
            (3600, [(12, sender)], signature, signature_char),
            (1900, [(12, "수신자 명단")], plain, small),
            (2250, [(3, ""), (3, ""), (3, ""), (3, "")], plain, small),
            (1720, [(1, "협조자"), (11, "")], plain, small),
            (1720, [(1, "시행"), (5, ""), (1, "접수"), (5, "")], plain, small),
            (1720, [(1, "우"), (6, ""), (5, "/")], plain, small),
            (1720, [(3, "전화번호"), (3, "팩스번호"), (4, "/"), (2, "/")], plain, small),
        ]
        run = paragraph(section, 5, plain, small, "")
        tbl = ET.SubElement(
            run,
            _HP + "tbl",
            id="1000",
            zOrder="0",
            numberingType="NONE",
            textWrap="TOP_AND_BOTTOM",
            textFlow="BOTH_SIDES",
            lock="0",
            dropcapstyle="None",
            pageBreak="NONE",
            repeatHeader="0",
            rowCnt=str(len(block)),
            colCnt="12",
            cellSpacing="0",
            borderFillIDRef="2",
            noAdjust="0",
        )
        width = 48190
        ET.SubElement(
            tbl,
            _HP + "sz",
            width=str(width),
            widthRelTo="ABSOLUTE",
            height=str(sum(row[0] for row in block)),
            heightRelTo="ABSOLUTE",
            protect="0",
        )
        ET.SubElement(
            tbl,
            _HP + "pos",
            treatAsChar="0",
            affectLSpacing="0",
            flowWithText="1",
            allowOverlap="0",
            holdAnchorAndSO="0",
            vertRelTo="PAGE",
            horzRelTo="PAGE",
            vertAlign="BOTTOM",
            horzAlign="LEFT",
            vertOffset="0",
            horzOffset="0",
        )
        for name in ["outMargin", "inMargin"]:
            ET.SubElement(tbl, _HP + name, left="0", right="0", top="0", bottom="0")
        n = 10
        for y, (height, values, style, font) in enumerate(block):
            row = ET.SubElement(tbl, _HP + "tr")
            x = 0
            for span, value in values:
                cell = ET.SubElement(
                    row,
                    _HP + "tc",
                    name="",
                    header="0",
                    hasMargin="1" if y == 1 else "0",
                    protect="0",
                    editable="0",
                    dirty="0",
                    borderFillIDRef=sep if y == 2 else "2",
                )
                sub = ET.SubElement(
                    cell,
                    _HP + "subList",
                    id="",
                    textDirection="HORIZONTAL",
                    lineWrap="BREAK",
                    vertAlign="CENTER",
                    linkListIDRef="0",
                    linkListNextIDRef="0",
                    textWidth="0",
                    textHeight="0",
                    hasTextRef="0",
                    hasNumRef="0",
                )
                paragraph(sub, n, style, font, value)
                n += 1
                ET.SubElement(cell, _HP + "cellAddr", colAddr=str(x), rowAddr=str(y))
                ET.SubElement(cell, _HP + "cellSpan", colSpan=str(span), rowSpan="1")
                ET.SubElement(
                    cell,
                    _HP + "cellSz",
                    width=str(width * (x + span) // 12 - width * x // 12),
                    height=str(height),
                )
                # Leave room for the thick rule under a wrapping recipients list.
                ET.SubElement(
                    cell, _HP + "cellMargin", left="0", right="0", top="0", bottom="620" if y == 1 else "0"
                )
                x += span
        replaced = {
            f"Contents/{key}.xml": ET.tostring(root, encoding="UTF-8", xml_declaration=True)
            for key, root in [("header", header), ("section0", section)]
        }
        replaced["Preview/PrvText.txt"] = agency.encode()
        for entry in source.infolist():
            if entry.filename not in ("META-INF/rhwp-hwp5-origin", "Preview/PrvImage.png"):
                target.writestr(deepcopy(entry), replaced.get(entry.filename, source.read(entry)))
    return output.getvalue()


def mapping(template):
    """Link only editable positions. The sender and agency belong to the institution."""
    slots = {"P0_1": "수신", "P0_2": "경유", "P0_3": "제목", "P0_4": "본문", "P0_7": "수신자"}
    rules = {
        position: dict(prefix=name + "  ", size="auto", missing="blank") for position, name in slots.items()
    }
    for position in ("P0_1", "P0_7"):
        rules[position]["repeated"] = "join"
    rules["P0_2"].update(prefix="(경유)  ", suffix="", missing="original")
    rules["P0_4"].update(prefix="", indent="outline", listLabel="붙임", endMark="끝.")
    return dict(sha256=hashlib.sha256(template).hexdigest(), slots=slots, properties=rules)


if __name__ == "__main__":
    template = build("해  솔  시", "해 솔 시 장")
    Path("official-letter.hwpx").write_bytes(template)
    Path("layout.json").write_text(
        json.dumps(mapping(template), ensure_ascii=False, indent=2), encoding="utf-8"
    )
