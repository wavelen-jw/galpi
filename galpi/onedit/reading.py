"""Build a new large-print reading copy using the editor's bundled blank page."""
from copy import deepcopy
from io import BytesIO
from pathlib import Path
import re
from zipfile import ZipFile

from fastapi import Response
import lxml.etree as etree

from ..backend.store import digest
from .policy import check, ms

BODY_PT = 18
BLANK = Path(__file__).with_name("blank-1.8.0.hwpx")


def render(text):
    check(len(text.encode()) <= 524288, "editor_too_long", 413)
    # Strip presentation markers, never interpret model content as XML or a template.
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^#{1,6}\s+", "", line.strip())
        line = re.sub(r"\[S\d+\]", "", line)
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line).strip()
        if line:
            lines.append(line)
    check(lines and len(lines) <= 4096 and not re.search(r"[\x00-\x08\x0e-\x1f\ufffe\uffff]", text),
          "editor_format", 422)
    output = BytesIO()
    with ZipFile(BLANK) as blank, ZipFile(output, "w") as out:
        section = etree.fromstring(blank.read("Contents/section0.xml"))
        header = etree.fromstring(blank.read("Contents/header.xml"))
        initial = section.find("{*}p")
        run = initial.findall("{*}run")[-1]
        char_id = run.get("charPrIDRef")
        style = header.find(f".//{{*}}charPr[@id='{char_id}']")
        style.set("height", str(BODY_PT * 100))
        # Keep section controls only in the first paragraph. No inherited line cache.
        para = etree.QName(initial).namespace
        run.clear()
        run.set("charPrIDRef", char_id)
        for n, line in enumerate(lines):
            if n:
                paragraph = etree.SubElement(section, initial.tag, dict(initial.attrib, id=str(n)))
                run = etree.SubElement(paragraph, run.tag, charPrIDRef=char_id)
            etree.SubElement(run, f"{{{para}}}t").text = line
        replacements = {"Contents/header.xml": etree.tostring(header, encoding="utf-8", xml_declaration=True),
                        "Contents/section0.xml": etree.tostring(section, encoding="utf-8", xml_declaration=True),
                        "Preview/PrvText.txt": "\r\n".join(lines).encode()}
        for entry in blank.infolist():
            if entry.filename == "META-INF/rhwp-hwp5-origin":
                continue
            out.writestr(deepcopy(entry), replacements.get(entry.filename, blank.read(entry)))
    return output.getvalue()


def build(store, db, session, plan):
    from .review import answer
    text = answer(store, db, session, plan["turn"], reading=True)
    check(digest(text.encode()) == plan["hash"], "editor_changed", 409)
    return render(text)


def download(store, db, session, data):
    plan = session.draft
    check(plan and plan.get("reading") and plan["operationId"] == data.get("operationId")
          and plan["expiresAt"] > ms(), "editor_changed", 409)
    session.same(plan["binding"])
    raw = build(store, db, session, plan)
    check(digest(raw) == plan["file"]["sha256"], "editor_changed", 409)
    return Response(raw, media_type="application/octet-stream",
                    headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})
