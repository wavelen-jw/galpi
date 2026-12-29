"""Build a clean, editable meeting record using Galpi's blank HWPX."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import lxml.etree as ET

from galpi.onedit.body_tables import _HH, _HP, _register
from galpi.onedit.layout_map import targets
from galpi.onedit.reading import BLANK


def _layout(header, section):
    chars = header.find(".//{*}charProperties")
    paras = header.find(".//{*}paraProperties")
    borders = header.find(".//{*}borderFills")

    def char(pt, face="0", color="#141E30", bold=False):
        style = deepcopy(chars[0])
        style.attrib.update(dict(height=str(pt * 100), textColor=color))
        refs = style.find("{*}fontRef")
        for lang in refs.attrib:
            refs.set(lang, face)
        if bold:
            style.insert(style.index(style.find("{*}offset")) + 1, ET.Element(_HH + "bold"))
        return _register(chars, style)

    def para(before, after, *, align="LEFT", spacing=150, keep=False, line=False):
        style = deepcopy(paras[0])
        style.set("snapToGrid", "0")
        style.find("{*}align").set("horizontal", align)
        style.find("{*}breakSetting").attrib.update(
            dict(breakNonLatinWord="BREAK_WORD", keepWithNext=str(int(keep)))
        )
        for space in style.iter("{*}lineSpacing"):
            space.set("value", str(spacing))
        for margin in style.iter("{*}margin"):
            scale = 200 if margin.getparent().tag == _HP + "default" else 100
            margin.find("{*}prev").set("value", str(before * scale))
            margin.find("{*}next").set("value", str(after * scale))
        if line:
            border = deepcopy(borders[0])
            border.find("{*}bottomBorder").attrib.update(dict(type="SOLID", width="0.5 mm", color="#1C476F"))
            style.find("{*}border").attrib.update(dict(borderFillIDRef=_register(borders, border), offsetBottom="280"))
        return _register(paras, style)

    # Keep page/section controls outside the editable title.
    first = section.find(_HP + "p")
    for cache in first.findall(_HP + "linesegarray"):
        first.remove(cache)
    first.set("paraPrIDRef", para(0, 0, keep=True, spacing=100))
    first.findall(_HP + "run")[-1].set("charPrIDRef", char(2))

    def paragraph(text, style, font):
        p = ET.SubElement(section, _HP + "p", dict(first.attrib, id=str(len(section)), paraPrIDRef=style))
        run = ET.SubElement(p, _HP + "run", charPrIDRef=font)
        ET.SubElement(run, _HP + "t").text = text

    paragraph("{{제목}}", para(0, 7, align="CENTER", keep=True, line=True), char(19, bold=True))
    heading = para(9, 4, keep=True, spacing=135)
    label = char(14, color="#174A76", bold=True)
    body = para(1, 4, spacing=153)
    text = char(13, face="1")
    for i, name in enumerate(("회의 개요", "논의 결과", "후속 조치"), 1):
        paragraph(f"{i}. {name}", heading, label)
        paragraph("{{" + name + "}}", body, text)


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
    slots = {info["id"]: info["sample"][2:-2] for _, info in targets(root, 0)
             if info["sample"].startswith("{{") and info["sample"].endswith("}}")}
    properties = {pid: {"indent": "outline"} for pid, name in slots.items() if name == "논의 결과"}
    return dict(sha256=sha256(data).hexdigest(), slots=slots, properties=properties)


if __name__ == "__main__":
    data = build()
    Path("blank.hwpx").write_bytes(data)
    Path("layout.json").write_text(json.dumps(mapping(data), ensure_ascii=False, indent=2), encoding="utf-8")
