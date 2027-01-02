"""Generate a new editable HWPX from explicit text slots. Never modify a saved file."""
from copy import deepcopy
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from fastapi import HTTPException, Response
import lxml.etree as etree

from .template_xml import parse_xml
from PIL import Image

from ..backend.store import digest
from .policy import check, ms, record

SLOT = re.compile(r"\{\{\s*([^{}\n]{1,64}?)\s*\}\}")
FIELD = re.compile(r"^([^:：|]{1,64})[:：]\s*(.+)$")
LIST_MARKER = re.compile(r"^\s*[-+*•]\s+")
HEADING = re.compile(r"^#{1,6}\s+(.+)$")
TITLE_FIELD = re.compile(r"^제목\s*[:：]\s*(\S.*)$")
LIMIT = 30 * 1024 * 1024


def _section(lines, headings, pos, named):
    """Keep nested headings with their mapped parent unless separately bound."""
    start, name, depth = headings[pos]
    end = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
    parts = lines[start + 1:end]
    if "".join(name.split()) in named:
        # Heading depth is bounded by six. Skip an independently mapped
        # subtree in its entirety, then resume with the next sibling.
        skip = None
        for j in range(pos + 1, len(headings)):
            child, label, level = headings[j]
            if level <= depth:
                break
            if skip is not None and level > skip:
                continue
            if "".join(label.split()) in named:
                skip = level
                continue
            skip = None
            end = headings[j + 1][0] if j + 1 < len(headings) else len(lines)
            parts.append(label)
            parts.extend(lines[child + 1:end])
    return "\n".join(parts)


def _display_lines(lines, strong, first, *, heading=False):
    """A bold title block or a bold subtitle directly under a Markdown title."""
    if not heading and first not in strong:
        return 0
    end = first + 1
    if end < len(lines) and lines[end] and (end in strong or strong.get(first)):
        end += 1
    if end >= len(lines) or lines[end] or not any(lines[end + 1:]) or any(i >= end for i in strong):
        return 0
    if any(len(line) > 120 or re.search(r"[:：|]|^[-+•#>]|^\d+[.)]\s", line.strip())
           for line in lines[first + int(heading):end]):
        return 0
    return end - first


def fields(answer, *, mapped=(), split_subtitle=True):
    """Titles, section headings, label/value pairs and the complete visible answer."""
    values, conflicts = {}, set()

    def put(key, value):
        key = key.strip()
        if value.strip():
            if key in values and values[key] != value.strip():
                conflicts.add(key)
            values[key] = value.strip()

    lines, strong = [], {}
    for line in answer.splitlines():
        text = re.sub(r"\[S\d+\]", "", line).rstrip()
        if re.fullmatch(r"\*\*[^*]{1,120}\*\*", text) and text[2:-2].strip():
            strong[len(lines)] = line.endswith("  ")  # Markdown hard break before an unbolded subtitle.
        lines.append(re.sub(r"\*\*([^*]+)\*\*", r"\1", text))
    headings = [(i, m[1], len(line) - len(line.lstrip("#"))) for i, line in enumerate(lines) if (m := HEADING.match(line))]
    display = 0
    title = next((i for i, line in enumerate(lines) if re.match(r"^#{1,2}\s+", line)), None)
    if title is not None and title + 1 in strong and "부제" in mapped:
        display = _display_lines(lines, strong, title, heading=True)
    if title is None and {"제목", "본문"}.issubset(mapped):
        # A bracketed document type is not the title if the author has an
        # explicit title line. Don't guess between competing drafts.
        explicit = [i for i, line in enumerate(lines) if TITLE_FIELD.fullmatch(line.strip())]
        if len(explicit) == 1:
            following = next((s.strip() for s in lines[explicit[0]+1:] if s.strip()), "")
            if re.match(r"(?:부제|본문)\s*[:：]", following):
                title = explicit[0]
        elif not explicit:
            first = next((i for i, line in enumerate(lines) if line.strip()), None)
            if first is not None and any(line.strip() for line in lines[first+1:]):
                label = re.fullmatch(r"\[([^\[\]]{1,120})\]", lines[first].strip())
                if label and not re.search(r"[:：]", label[1]) and label[1].strip():
                    title = first
                    put("제목", label[1])
                elif not headings and (display := _display_lines(lines, strong, first)):
                    title = first
                    put("제목", lines[first])
    named = {"".join(k.split()) for k in mapped} - {"전체", "제목", "부제", "본문", "비우기"}
    for pos, (i, name, _) in enumerate(headings):
        if i == title:
            put("제목", name)
        else:
            put(name, _section(lines, headings, pos, named))
    for i, line in enumerate(lines):
        if m := FIELD.match(line.strip()):
            put(m[1], m[2])
            # Only alias an explicitly mapped label before the title. Apply
            # the same conflict handling as for ordinary label/value pairs.
            if named and title is not None and i < title and LIST_MARKER.match(m[1]):
                label = LIST_MARKER.sub("", m[1]).strip()
                if "".join(label.split()) in named:
                    put(label, m[2])
        elif line.startswith("|") and line.endswith("|") and line.count("|") == 3:
            key, value = line[1:-1].split("|")
            if key.strip() and not re.fullmatch("[-: ]+", key):
                put(key, value)
    if title is not None:
        i = title + 1
        if split_subtitle and display == 2 and "부제" not in values and "부제" not in conflicts:
            put("부제", lines[i])
            i += 1
        while i < len(lines) and not lines[i]:
            i += 1
        if i < len(lines) and "부제" not in conflicts and re.fullmatch(r"부제\s*[:：]\s*\S.*", lines[i].strip()):
            i += 1
            while i < len(lines) and not lines[i]:
                i += 1
        if i < len(lines) and TITLE_FIELD.fullmatch(lines[title].strip()) and "본문" not in conflicts:
            if match := re.match(r"^본문\s*[:：]\s*(.*)", lines[i].strip()):
                # Keep continuation paragraphs of a labelled body.
                bodies = [match[1], *lines[i+1:]]
                values.pop("본문", None)
                put("본문", "\n".join(bodies))
                i = len(lines)
        start = i
        has_slot = "부제" in mapped and "부제" not in values
        while i < len(lines) and (lines[i].startswith("- ") or
                                  (has_slot and lines[i][:1] in ("*", "+", "•") and LIST_MARKER.match(lines[i]))):
            i += 1
        # A dedicated subtitle slot also accepts a single marked subtitle
        # followed immediately by plain prose. Never swallow a nested list.
        adjacent = (has_slot and i == start + 1 and i < len(lines) and lines[i]
                    and not lines[i][0].isspace() and not LIST_MARKER.match(lines[i]))
        if split_subtitle and i > start and i < len(lines) and (not lines[i] or adjacent):
            put("부제", "\n".join(LIST_MARKER.sub("", line) for line in lines[start:i]))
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


def check_image_size(image):
    if max(image.size) > 4096:
        check(image.width * image.height <= 4_000_000, "editor_template_pixels", 413)


def normalize_empty_bullets(root):
    """An empty picture reference breaks editor open even with useImage=0."""
    changed = False
    for bullet in root.iter("{*}bullet"):
        images = bullet.findall("{*}img")
        if not bullet.get("char") or len(images) != 1:
            continue
        image = images[0]
        if (image.get("binaryItemIDRef") == "" and not len(image)
                and not (image.text or "").strip() and not (image.tail or "").strip()):
            bullet.remove(image)
            bullet.set("useImage", "0")
            changed = True
    return changed


def compatible_asset(name, data, resized):
    if name == "Contents/header.xml" and b"bullet" in data and b"binaryItemIDRef" in data:
        root = parse_xml(data)
        check(not root.getroottree().docinfo.doctype, "editor_template", 422)
        if normalize_empty_bullets(root):
            return etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    if name.startswith("BinData/") and data.startswith(b"\x89PNG\r\n\x1a\n"):
        # Keep the placement and dimensions in the document. Only the new
        # copy's static PNG may need fewer pixels for guarded editor open.
        with Image.open(BytesIO(data), formats=["PNG"]) as image:
            if max(image.size) > 4096:
                check_image_size(image)
                check(not getattr(image, "is_animated", False), "editor_size", 413)
                image.thumbnail((4096,4096), Image.Resampling.LANCZOS)
                buffer = BytesIO()
                image.save(buffer, "PNG")
                data = buffer.getvalue()
                resized.append(name)
    return data


def compact_cleared(root, emptied):
    """Opt-in removal of explicitly cleared blocks, without moving IDs during mapping."""
    if not emptied:
        return 0
    # Keep everything up through the last closed field, even the apparently
    # blank paragraphs between the controls. Reject unbalanced fields.
    stack=[]
    start=1
    for index,block in enumerate(root):
        for marker in block.iter("{*}fieldBegin","{*}fieldEnd"):
            start=index+1
            if marker.tag.endswith("fieldBegin"):
                if not marker.get("id"):
                    return 0
                stack.append(marker.get("id"))
            elif not stack or stack.pop()!=marker.get("beginIDRef"):
                return 0
    if stack:
        return 0
    cleared=set(emptied)
    pending=[]
    remove=[]

    def finish(trailing):
        if not cleared.isdisjoint(pending):
            # Keep the existing separation before the next live block. Do
            # not remove an interior page or column boundary.
            remove.extend(pending if trailing else pending[1:])
        pending.clear()

    for p in list(root)[start:]:
        if (not isinstance(p.tag,str) or etree.QName(p).localname!="p" or p.get("columnBreak")=="1"
                or p.get("merged")=="1" or any(not isinstance(c.tag,str) or etree.QName(c).localname
                not in ("run","linesegarray") for c in p)
                or any(not isinstance(c.tag,str) or etree.QName(c).localname!="t" or len(c)
                       or (c.text or "").strip() for c in p.findall("{*}run/*"))):
            finish(False)
            continue
        if p.get("pageBreak")=="1":
            finish(False)
        pending.append(p)
    finish(True)
    for p in remove:
        root.remove(p)
    return len(remove)


def _native_tabs(root):
    """Encode text tabs after styling, without replacing runs or existing tab stops."""
    for text in root.iter("{*}t"):
        run = text.getparent()
        if run is None or etree.QName(run).localname != "run":
            continue
        # Mixed content: the head and each existing control's tail are independent.
        # Take a snapshot so inserted controls never get processed a second time.
        for anchor in (None, *text):
            value = text.text if anchor is None else anchor.tail
            if not value or "\t" not in value:
                continue
            head, *parts = value.split("\t")
            if anchor is None:
                text.text = head
            else:
                anchor.tail = head
            for part in parts:
                tab = etree.Element(text.tag[:-1] + "tab", width="0", leader="0", type="1")
                if anchor is None:
                    text.insert(0, tab)
                else:
                    anchor.addnext(tab)
                tab.tail = part
                anchor = tab


def render(raw, answer, *, labels=False, slots=None, properties=None, clear_other=False,
           fit_placement=False, agent=None, inputs=None, compact_blanks=False, arrange=None, form_styles=False):
    from . import layout_map, raster
    from .variable_body import VariableBody
    remaining = [250000]
    resized = []
    template_crops = False
    # A leading list belongs to the body unless the author reserved a subtitle,
    # selected a lead layout, or explicit publication times identify a masthead.
    split_subtitle = (not slots or any("".join(k.split()) == "부제" for k in slots.values())
                      or any(r.get("lead") for r in (properties or {}).values()))
    values = dict(inputs) if inputs is not None else fields(answer, mapped=(slots or {}).values(), split_subtitle=split_subtitle)
    if inputs is None and slots and not split_subtitle and layout_map.press_headers(values):
        values = fields(answer, mapped=slots.values())
    used, pending, retained = {}, set(), set()
    cell_fields = set()
    included = []
    fitted = dict(pictures=0, tables=0)
    press_fit = set()
    fit_press = any(r.get("pressFit") for r in (properties or {}).values())
    result = BytesIO()
    total = 0
    try:
        with ZipFile(BytesIO(raw)) as src, ZipFile(result, "w") as dst:
            entries = list(checked_entries(src))
            rich_agent = agent if agent is not None and agent.objects else None
            if rich_agent:
                check(not any(re.fullmatch(r"Contents/section[1-9]\d*\.xml", i.filename) for i in entries),
                      "editor_agent_position", 422)
                manifest = rich_agent.register(src)
            if slots:
                layout_map.checked_sections(entries)
            header = "Contents/header.xml"
            linked = None
            indent_styles = {}
            single = slots and header in src.namelist() and "Contents/section1.xml" not in src.namelist()
            rich = header in src.namelist() and (
                "|" in answer or any(r.get("indent") == "outline" for r in (properties or {}).values())
            )
            if header in src.namelist():
                # Process the section before writing its shared style definitions.
                entries.sort(key=lambda entry: entry.filename == header)
            for info in entries:
                name = info.filename
                data = linked if name == header and linked else src.read(info)
                if rich_agent and name == "Contents/content.hpf" and manifest:
                    data = manifest
                if slots:
                    data = compatible_asset(name, data, resized)
                if slots and name == "Preview/PrvText.txt":
                    # The preview must never include unselected parts of the answer.
                    data = values.get("제목","").encode() if "제목" in slots.values() else b""
                if slots and name == "Preview/PrvImage.png":
                    # Do not expose the previous document in a shell thumbnail.
                    continue
                if slots and name == "Contents/content.hpf":
                    package = parse_xml(data)
                    check(not package.getroottree().docinfo.doctype, "editor_template", 422)
                    for title in package.iter("{*}title"):
                        title.text = values.get("제목", "") if "제목" in slots.values() else ""
                    data = etree.tostring(package, encoding="UTF-8", xml_declaration=True)
                if match := re.fullmatch(r"Contents/section(\d+)\.xml", name):
                    root = parse_xml(data)
                    check(not root.getroottree().docinfo.doctype, "editor_template", 422)
                    template_crops = template_crops or raster.has_crops(root)
                    color_runs = []
                    inline = []
                    body = VariableBody(root, linked or src.read(header)) if rich else None
                    if slots:
                        links = {}
                        emptied = []
                        flush = []
                        press = {} if fit_press else None
                        mapped = layout_map.apply(root, int(match[1]), slots, values, used, pending, remaining,
                                                  properties, links, retained, clear_other, emptied, cell_fields,
                                                  flush, press, body, included, color_runs=color_runs)
                        if body and body.changed:
                            linked = body.serialize()
                        if flush and header in src.namelist():
                            from .footer_group import apply_indents
                            linked = apply_indents(flush, linked or src.read(header), indent_styles) or linked
                        if emptied and header in src.namelist():
                            from .footer_group import clear_bullets
                            linked = clear_bullets(emptied, linked or src.read(header)) or linked
                        if (single or links) and header in src.namelist():
                            from .footer_group import apply_links
                            linked = apply_links(root, mapped, linked or src.read(header), links, single) or linked
                        if press and header in src.namelist():
                            from . import press_layout
                            press_layout.fit(press, linked or src.read(header), press_fit)
                        if fit_placement:
                            from .placement import fit
                            for key, count in fit(root).items():
                                fitted[key] = fitted.get(key, 0) + count
                        if compact_blanks:
                            compact_cleared(root, emptied)
                        if arrange and name == "Contents/section0.xml" and header in src.namelist():
                            linked = arrange(root, linked or src.read(header), mapped, emptied, links) or linked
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
                        field = SLOT.fullmatch(t.text)
                        if not field and len(run) == len(parts) == 1 and etree.QName(run).localname == "run":
                            inline.append((run, t.text, bool(layout_map.bullet_prefix(layout_map.paragraph_text(p)))))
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
                        if field and len(run) == 1:
                            for q in expanded:
                                target = run if q is expanded[0] else q[0]
                                color_runs.append((target,field[1].strip(),bool(layout_map.bullet_prefix(layout_map.paragraph_text(q)))))
                        if body and grids:
                            for index, grid in grids.items():
                                body.place(expanded[index], grid, {})
                    if not slots and body and body.changed:
                        linked = body.serialize()
                    if rich_agent:
                        check(header in src.namelist(), "editor_agent_position", 422)
                        linked = rich_agent.place(root, linked or src.read(header))
                    if (form_styles or inputs is not None) and header in src.namelist():
                        from .form_color import apply_colors
                        from .footer_group import hang_bullets
                        if color_runs or inline:
                            linked = apply_colors(color_runs, linked or src.read(header),
                                                  inline=inline, pattern=SLOT, values=values) or linked
                        linked = hang_bullets(root,linked or src.read(header),indent_styles) or linked
                    _native_tabs(root)
                    data = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
                dst.writestr(deepcopy(info), data)
                check(result.tell() <= LIMIT, "editor_size", 413)
            if rich_agent:
                rich_agent.write(dst)
    except (BadZipFile, etree.XMLSyntaxError, ValueError, OSError, RuntimeError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "editor_template") from exc
    check(used, "editor_template_no_match" if slots else "editor_template_slots", 422)
    check(result.tell() <= LIMIT, "editor_size", 413)
    summary: dict[str, object] = dict(filled=list(used), pending=sorted(pending))
    if template_crops:
        summary["templateCrops"] = True
    if rich_agent:
        summary["agentObjects"] = rich_agent.summary
    if fit_placement:
        summary["fitted"] = fitted
    if press_fit:
        summary["pressFit"] = sorted(press_fit)
    if cell_fields:
        summary["cellFields"] = sorted(cell_fields)
    if retained:
        summary["retained"] = sorted(retained)
    if slots:
        summary.update(mapped=True, resized=len(resized))
        if "본문" in used and "전체" not in used:
            # A selected body omits the masthead. Warn before opening a form
            # without a matching field, without inserting any unapproved text.
            unplaced = [k for k, _ in layout_map.unplaced_releases(values, used) if k not in pending]
            if "부제" in values and not any(values["부제"] in content for content in used.values()
                                            if isinstance(content, str)):
                unplaced.append("부제")
            if included:
                summary["included"] = list(dict.fromkeys(included))
            if unplaced:
                summary["unplaced"] = unplaced
    return result.getvalue(), summary


def build(store, db, session, plan):
    from . import templates, review
    method = templates.validate(db, session, plan)
    text = review.answer(store, db, session, plan["turn"])
    check(digest(text.encode()) == plan["hash"], "editor_changed", 409)
    if plan.get("sharedForm"):
        from . import skill_form
        raw, mapping = skill_form.read(db, plan["sharedForm"]["key"], method)
        return render(raw, text, **mapping)
    source = record(db, session.owner, plan["source"])
    check(source["hash"] == plan["originalHash"])
    raw = (store.file_dir / source["hash"]).read_bytes()
    check(digest(raw) == source["hash"], "editor_changed", 409)
    from .layout_map import scoped
    return render(scoped(raw, plan.get("through"), plan.get("flattenField", False)), text,
                  labels=method == "document-grid", fit_placement=plan.get("fitPlacement", False),
                  slots=plan.get("slots"), properties=plan.get("properties"), clear_other=plan.get("clearOtherText", False))


def download(store, db, session, data):
    plan = session.draft
    check(plan and plan.get("originalHash") and plan["expiresAt"] > ms()
          and plan["operationId"] == data.get("operationId"), "editor_changed", 409)
    session.same(plan["binding"])
    raw, _ = build(store, db, session, plan)
    check(digest(raw) == plan["file"]["sha256"], "editor_changed", 409)
    return Response(raw, media_type="application/octet-stream",
                    headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
