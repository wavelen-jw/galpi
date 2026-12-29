"""Generate a new editable HWPX from explicit text slots. Never modify a saved file."""
from copy import deepcopy
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from fastapi import HTTPException, Response
import lxml.etree as etree
from PIL import Image

from ..backend.store import digest
from .policy import check, ms, record

SLOT = re.compile(r"\{\{\s*([^{}\n]{1,64}?)\s*\}\}")
FIELD = re.compile(r"^([^:：|]{1,64})[:：]\s*(.+)$")
HEADING = re.compile(r"^#{1,6}\s+(.+)$")
LIMIT = 30 * 1024 * 1024


def fields(answer, *, split_subtitle=True):
    """Titles, section headings, label/value pairs and the complete visible answer."""
    values, conflicts = {}, set()

    def put(key, value):
        key = key.strip()
        if value.strip():
            if key in values and values[key] != value.strip():
                conflicts.add(key)
            values[key] = value.strip()

    lines = []
    for line in answer.splitlines():
        text = re.sub(r"\[S\d+\]", "", line).rstrip()
        lines.append(re.sub(r"\*\*([^*]+)\*\*", r"\1", text))
    headings = [(i, m[1]) for i, line in enumerate(lines) if (m := HEADING.match(line))]
    title = next((i for i, line in enumerate(lines) if re.match(r"^#{1,2}\s+", line)), None)
    for pos, (i, name) in enumerate(headings):
        if i == title:
            put("제목", name)
        else:
            end = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
            put(name, "\n".join(lines[i+1:end]))
    for line in lines:
        if m := FIELD.match(line.strip()):
            put(m[1], m[2])
        elif line.startswith("|") and line.endswith("|") and line.count("|") == 3:
            key, value = line[1:-1].split("|")
            if key.strip() and not re.fullmatch("[-: ]+", key):
                put(key, value)
    if title is not None:
        i = title + 1
        while i < len(lines) and not lines[i]:
            i += 1
        start = i
        while i < len(lines) and lines[i].startswith("- "):
            i += 1
        if split_subtitle and i > start and i < len(lines) and not lines[i]:
            put("부제", "\n".join(line[2:] for line in lines[start:i]))
        else:
            i = start
        put("본문", "\n".join(lines[i:]))
    put("전체", "\n".join(lines))
    return {k: v for k, v in values.items() if k not in conflicts}


def _label_slots(root, values):
    """Opt-in, unique two-cell label/value rows; no overwrites or merged-cell guesses."""
    rows = {}
    for tr in root.iter("{*}tr"):
        cells = tr.findall("{*}tc")
        if len(cells) != 2:
            continue
        addresses = [tc.find("{*}cellAddr") for tc in cells]
        spans = [tc.find("{*}cellSpan") for tc in cells]
        if (any(a is None or a.get("colAddr") != str(i) for i, a in enumerate(addresses))
                or any(s is None or s.get("rowSpan") != "1" or s.get("colSpan") != "1" for s in spans)
                or any(tc.find(".//{*}tbl") is not None for tc in cells)):
            continue
        key = "".join(t.text or "" for t in cells[0].iter("{*}t")).strip()
        if not key or len(key) > 64 or "{" in key or "}" in key:
            continue
        rows.setdefault(key, []).append(cells[1])
    for key, targets in rows.items():
        if len(targets) != 1 or key not in values or len(values[key].splitlines()) != 1:
            continue
        target = targets[0]
        if target.get("protect", "0") != "0" or target.get("header", "0") != "0":
            continue
        sub = target.find("{*}subList")
        if sub is None or len(sub) != 1 or etree.QName(sub[0]).localname != "p":
            continue
        runs = sub[0].findall("{*}run")
        if len(runs) != 1 or len(runs[0]) > 1:
            continue
        run = runs[0]
        if not len(run):
            t = etree.SubElement(run, run.tag[:-3] + "t")
        else:
            t = run[0]
            if etree.QName(t).localname != "t" or len(t) or t.text:
                continue
        t.text = "{{" + key + "}}"


def checked_entries(src):
    names = src.namelist()
    check(len(names) == len(set(names)) <= 2048 and "Contents/section0.xml" in names
          and sum(i.file_size for i in src.infolist()) <= 64 * 1024 * 1024, "editor_template", 422)
    for info in src.infolist():
        name = info.filename
        check(info.compress_type in (ZIP_STORED, ZIP_DEFLATED) and not info.flag_bits & 1
              and not name.startswith("/") and ".." not in name.split("/") and "\\" not in name,
              "editor_template", 422)
        yield info


def compatible_image(name, data, resized):
    if name.startswith("BinData/") and data.startswith(b"\x89PNG\r\n\x1a\n"):
        # Keep the placement and dimensions in the document. Only the new
        # copy's static PNG may need fewer pixels for guarded editor open.
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            if max(image.size) > 4096:
                check(image.width * image.height <= 4_000_000 and not getattr(image, "is_animated", False),
                      "editor_size", 413)
                image.thumbnail((4096,4096), Image.Resampling.LANCZOS)
                buffer = BytesIO()
                image.save(buffer, "PNG")
                data = buffer.getvalue()
                resized.append(name)
    return data


def render(raw, answer, *, labels=False, slots=None, properties=None):
    from . import layout_map
    from .variable_body import VariableBody
    remaining = [250000]
    resized = []
    # Without a mapped subtitle destination keep the opening bullets in the body.
    # Explicit {{...}} templates still resolve all fields before replacing slots.
    split_subtitle = not slots or any("".join(k.split()) == "부제" for k in slots.values())
    values = fields(answer, split_subtitle=split_subtitle)
    used, pending, retained = {}, set(), set()
    result = BytesIO()
    total = 0
    try:
        with ZipFile(BytesIO(raw)) as src, ZipFile(result, "w") as dst:
            entries = list(checked_entries(src))
            header = "Contents/header.xml"
            linked = None
            single = slots and header in src.namelist() and "Contents/section1.xml" not in src.namelist()
            rich = header in src.namelist() and (
                "|" in answer or any(r.get("indent") == "outline" for r in (properties or {}).values())
            )
            if single or properties or rich:
                # Process the section before writing its shared style definitions.
                entries.sort(key=lambda entry: entry.filename == header)
            for info in entries:
                name = info.filename
                data = linked if name == header and linked else src.read(info)
                if slots:
                    data = compatible_image(name, data, resized)
                if slots and name == "Preview/PrvText.txt":
                    # The preview must never include unselected parts of the answer.
                    data = values.get("제목","").encode() if "제목" in slots.values() else b""
                if slots and name == "Preview/PrvImage.png":
                    # Do not expose the previous document in a shell thumbnail.
                    continue
                if slots and name == "Contents/content.hpf":
                    package = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
                    check(not package.getroottree().docinfo.doctype, "editor_template", 422)
                    for title in package.iter("{*}title"):
                        title.text = values.get("제목", "") if "제목" in slots.values() else ""
                    data = etree.tostring(package, encoding="UTF-8", xml_declaration=True)
                if match := re.fullmatch(r"Contents/section(\d+)\.xml", name):
                    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
                    check(not root.getroottree().docinfo.doctype, "editor_template", 422)
                    body = VariableBody(root, linked or src.read(header)) if rich else None
                    if slots:
                        links = {}
                        mapped = layout_map.apply(root, int(match[1]), slots, values, used, pending,
                                                  remaining, properties, links, retained, body)
                        if body and body.changed:
                            linked = body.serialize()
                        if (single or links) and header in src.namelist():
                            from .footer_group import apply_links
                            linked = apply_links(root, mapped, linked or src.read(header), links, single) or linked
                    elif labels:
                        _label_slots(root, values)
                    for t in ([] if slots else list(root.iter("{*}t"))):
                        if len(t) or not t.text or "{{" not in t.text:
                            continue
                        if any(a.get("protect", "0") != "0" for a in t.iterancestors("{*}tc")):
                            pending.update(m[1] for m in SLOT.finditer(t.text))
                            continue

                        def fill(m):
                            nonlocal total
                            key = m[1].strip()
                            if key not in values:
                                pending.add(key)
                                return m[0]
                            total += len(values[key])
                            check(total <= 250000, "editor_size", 413)
                            used[key] = values[key]
                            return values[key]
                        text = SLOT.sub(fill, t.text)
                        if text == t.text:
                            continue
                        run = t.getparent()
                        p = run.getparent() if run is not None else None
                        if run is None or p is None or etree.QName(p).localname != "p":
                            raise HTTPException(422, "editor_template")
                        for cached in p.findall("{*}linesegarray"):
                            p.remove(cached)
                        parts = text.splitlines() or [""]
                        grids = {}
                        if body and SLOT.fullmatch(t.text) and len(p) == len(run) == 1:
                            check(len(parts) <= 500, "editor_template_paragraph", 422)
                            parts, grids = body.blocks(text, [p])
                            parts = parts or [""]
                        expanded = [p]
                        t.text = parts[0]
                        if len(parts) > 1:
                            # Only repeat a plain, dedicated paragraph. Never clone tables, controls or anchors.
                            check(len(p) == len(run) == 1 and len(parts) <= 500
                                  and etree.QName(run).localname == "run", "editor_template_paragraph", 422)
                            for line in parts[1:]:
                                sibling = deepcopy(p)
                                sibling.set("id", "2147483648")
                                sibling.set("pageBreak", "0")
                                sibling.set("columnBreak", "0")
                                sibling[0][0].text = line
                                expanded.append(sibling)
                                p.addnext(sibling)
                                p = sibling
                        if body and grids:
                            for index, grid in grids.items():
                                body.place(expanded[index], grid, {})
                    if not slots and body and body.changed:
                        linked = body.serialize()
                    data = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
                dst.writestr(deepcopy(info), data)
                check(result.tell() <= LIMIT, "editor_size", 413)
    except (BadZipFile, etree.XMLSyntaxError, ValueError, OSError, RuntimeError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "editor_template") from exc
    check(used, "editor_template_slots", 422)
    check(result.tell() <= LIMIT, "editor_size", 413)
    summary: dict[str, object] = dict(filled=list(used), pending=sorted(pending))
    if retained:
        summary["retained"] = sorted(retained)
    if slots:
        summary.update(mapped=True, resized=len(resized))
    return result.getvalue(), summary


def build(store, db, session, plan):
    from . import templates, review
    method = templates.validate(db, session, plan)
    source = record(db, session.owner, plan["source"])
    check(source["hash"] == plan["originalHash"])
    raw = (store.file_dir / source["hash"]).read_bytes()
    text = review.answer(store, db, session, plan["turn"])
    check(digest(raw) == source["hash"] and digest(text.encode()) == plan["hash"], "editor_changed", 409)
    return render(raw, text, labels=method == "document-grid", slots=plan.get("slots"), properties=plan.get("properties"))


def download(store, db, session, data):
    plan = session.draft
    check(plan and plan.get("originalHash") and plan["expiresAt"] > ms()
          and plan["operationId"] == data.get("operationId"), "editor_changed", 409)
    session.same(plan["binding"])
    raw, _ = build(store, db, session, plan)
    check(digest(raw) == plan["file"]["sha256"], "editor_changed", 409)
    return Response(raw, media_type="application/octet-stream",
                    headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
