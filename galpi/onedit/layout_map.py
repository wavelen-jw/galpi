"""Private HWPX positions. Only structural hints may leave the mapping screen."""
from io import BytesIO
import re
from zipfile import ZipFile, BadZipFile

from fastapi import HTTPException
import lxml.etree as etree

from ..backend.store import digest
from .policy import check, ident, record
from .templates import LIST, front_only
from . import repeat_rows, static_fields
from .footer_group import bullet_prefix

# A manual scan remains local. The proposal UI separately bounds model input.
LIMIT = 5120
SECTION_BUDGET = 8 * 1024**2
TEXT_CONTROLS = frozenset(("lineBreak", "fwSpace", "nbSpace", "tab", "markpenBegin", "markpenEnd", "hyphen"))
_SPACING = {"lineBreak": "\n", "fwSpace": " ", "nbSpace": " ", "tab": "\t", "hyphen": "-"}


def paragraph_text(p):
    """HWPX stores text after spacing/marker elements in child tails."""
    parts = []
    for t in p.findall("{*}run/{*}t"):
        parts.append(t.text or "")
        for child in t:
            parts.extend((_SPACING.get(etree.QName(child).localname, ""), child.tail or ""))
    return "".join(parts)


LABELS = set("보도자료 보도시점 배포일 배포일시 담당부서 담당자 연락처 책임자 기관명 부서명 성명 직위 직급 제목 부제 기간 장소 일시 사업명 대상 내용 비고 주소 전화 신청기간".split())


def hint(text):
    compact = re.sub(r"\s+", "", text)
    if compact in LABELS:
        return compact
    if compact.startswith(("(온라인)", "(지면)")):
        return compact.split(")")[0][1:] + "시점"
    if re.fullmatch(r"\(?[\d()-]{8,19}\)?", compact):
        return "전화형"
    if compact.startswith((">>", "▶")):
        return "소제목형"
    if compact.startswith("-"):
        return "불릿형"
    return "문자" if compact else "빈칸"


def _pair(text):
    text = text.strip()
    if len(text) >= 3 and text[0]+text[-1] in ("()", "[]", "【】", "「」", "〈〉", "《》", "“”"):
        if text.count(text[0]) == text.count(text[-1]) == 1:
            return text[0], text[-1]


def _body_space(root, p, runs):
    # Some cover sheets have only spacer paragraphs after their title table.
    # Offer the first two plain lines (often a small gap then the normal style).
    # A selection must survive truncation, so never rely on the *next* node.
    if (p.getparent() is not root or p.get("pageBreak", "0") != "0" or p.get("columnBreak", "0") != "0"
            or len(runs) != 1 or any(etree.QName(t).localname != "t" or len(t) for t in runs[0])):
        return False
    previous = p.getprevious()
    # A cover heading can be a styled paragraph rather than a table.
    # Require an actual style change and never enable a forced page break.
    for _ in range(2):
        if (previous is not None and previous.get("paraPrIDRef") is not None
                and previous.get("paraPrIDRef") != p.get("paraPrIDRef")
                and 0 < len(paragraph_text(previous).strip()) <= 100):
            return True
        if previous is None:
            break
        if previous.find("{*}run/{*}tbl") is not None:
            return True
        previous = previous.getprevious()
    return False


def _table_anchor(p, root):
    """Outermost table paragraph. Never escape a header, shape, or protected cell."""
    node = p
    while node.getparent() is not root:
        for tag in ("subList", "tc", "tr", "tbl", "run", "p"):
            node = node.getparent()
            if node is None or etree.QName(node).localname != tag:
                return None
            if tag == "tc" and node.get("protect", "0") != "0":
                return None
            if tag == "tbl":
                pos = node.find("{*}pos")
                if pos is None or pos.get("treatAsChar") != "1":
                    return None
    return node if node is not p else None


def uses_repeats(properties):
    return any("tableRows" in r or "rowNumber" in r for r in properties.values())


def targets(root, section, *, details=True, repeats=True):
    """Keep eligibility and limits identical when only paragraph IDs are needed."""
    positions = []
    for pair in _positions(root, section, details):
        check(len(positions) < LIMIT, "editor_template_positions", 413)
        positions.append(pair)
    if details and repeats:
        repeat_rows.describe(root, positions)
    yield from positions


def _positions(root, section, details):
    supported = static_fields.controls(root)
    following_picture = {}
    tables = {t: n for n, t in enumerate(root.iter("{*}tbl"), 1)}
    for index, p in enumerate(root.iter("{*}p")):
        runs = p.findall("{*}run")
        cell = next(p.iterancestors("{*}tc"), None)
        if not runs or any(t.get("protect", "0") != "0" for t in p.iterancestors("{*}tc")):
            continue
        if any(etree.QName(x).localname not in ("run", "linesegarray") for x in p):
            continue
        # Onedit places section and column properties in the first paragraph.
        # Only its text can be mapped. The controls must remain exactly once.
        first = index == 0 and p.getparent() is root and p.find("{*}run/{*}secPr") is not None

        def safe(x):
            if first and etree.QName(x).localname == "secPr":
                return x.find(".//{*}p") is None
            if etree.QName(x).localname == "t":
                return all(isinstance(c.tag, str) and etree.QName(c).localname in TEXT_CONTROLS
                           and not len(c) and not c.text for c in x)
            if etree.QName(x).localname != "ctrl" or len(x) != 1:
                return False
            c = x[0]
            return (x in supported or
                    (first and etree.QName(c).localname in ("pageNum", "newNum") and not len(c) and not c.text) or
                    ((first or cell is not None) and etree.QName(c).localname in ("colPr", "pageHiding")
                     and c.find(".//{*}p") is None) or
                    etree.QName(c).localname == "fieldEnd" or
                    (etree.QName(c).localname == "fieldBegin" and c.get("type") == "CLICK_HERE"
                     and c.get("editable") == "1"))
        if not all(safe(x) for run in runs for x in run):
            continue
        text = paragraph_text(p) if cell is None or details else ""
        if cell is None and not text.strip() and not (index < 128 and _body_space(root, p, runs)):
            continue
        anchor = p
        merged = False
        loc = f"구역 {section+1} · 문단 {index+1}"
        if cell is not None:
            addr = cell.find("{*}cellAddr")
            table = next(cell.iterancestors("{*}tbl"), None)
            if addr is None or table is None:
                continue
            loc = f"구역 {section+1} · 표 {tables[table]} · {int(addr.get('rowAddr'))+1}행 {int(addr.get('colAddr'))+1}열"
            if details:
                span = cell.find("{*}cellSpan")
                merged = span is not None and any(span.get(k, "1") != "1" for k in ("rowSpan", "colSpan"))
                anchor = next(table.iterancestors("{*}p"), None)
        key = f"P{section}_{index}"
        if not details:
            yield p, {"id": key}
            continue
        following = anchor.getnext() if anchor is not None else None
        shape = []
        if following is not None and following not in following_picture:
            following_picture[following] = following.find(".//{*}pic") is not None
        if following_picture.get(following):
            shape.append("다음 영역 그림")
        if pair := _pair(text):
            shape.append("괄호" if pair == ("(", ")") else "기호 " + "".join(pair))
        primary = next((r for r in runs if r.find("{*}t") is not None), runs[0])
        yield p, dict(id=key, shape=", ".join(shape), location=loc, sample=text[:100], length=len(text),
                      hint=hint(text), style=primary.get("charPrIDRef", "0")[:10],
                      **({"merged": True} if merged else {}))


def read_source(store, db, owner, handle, prefix_only=False):
    row = db.execute(LIST+" AND t.handle=?", (owner, ident(handle))).fetchone()
    check(row and row["method"]=="document", "editor_template_gone", 409)
    source = record(db, owner, row["id"])
    if source["status"] == "failed":
        check(prefix_only and front_only(source), "editor_template", 422)
    path = store.file_dir/source["hash"]
    check(path.stat().st_size <= 30*1024**2, "editor_size", 413)
    data = path.read_bytes()
    check(digest(data) == source["hash"], "editor_changed", 409)
    return data, source["hash"]


def scoped(raw, through, flatten_field=False):
    check(type(flatten_field) is bool and (not flatten_field or through is not None), "editor_input", 422)
    if through is not None:
        from .form_scope import prefix
        return prefix(raw, through, flatten_field=flatten_field)
    return raw


def checked_sections(entries):
    sections = [(i, match) for i in entries
                if (match := re.fullmatch(r"Contents/section(\d+)\.xml", i.filename))]
    check(sum(i.file_size for i, _ in sections) <= SECTION_BUDGET, "editor_template_positions", 413)
    return sections


def _units(value):
    return int(value) if value and re.fullmatch(r"[0-9]{1,8}", value) else 0


def _styles(data):
    """Read the bounded style dictionary, without copying any original text or font names."""
    with ZipFile(BytesIO(data)) as z:
        if "Contents/header.xml" not in z.namelist() or z.getinfo("Contents/header.xml").file_size > 2 * 1024**2:
            return {}
        try:
            header = etree.fromstring(z.read("Contents/header.xml"),
                                      etree.XMLParser(resolve_entities=False, no_network=True))
        except (BadZipFile, ValueError, RuntimeError, etree.XMLSyntaxError):
            return {}
        if header.getroottree().docinfo.doctype:
            return {}
    fonts = {}
    for s in header.iter("{*}charPr"):
        key = s.get("id", "")
        if not re.fullmatch(r"0|[1-9][0-9]{0,6}", key) or key in fonts:
            return {}
        fonts[key] = s
    return fonts


def text_styles(styles):
    """One existing plain dark character style per standard body size."""
    choices = {}
    for key, s in styles.items():
        pt = _units(s.get("height"))
        if not 1000 <= pt <= 1800 or pt % 100 or pt in choices:
            continue
        if (s.get("textColor", "").upper() != "#000000" or s.get("shadeColor", "none").lower() != "none"
                or any(s.find("{*}" + name) is not None for name in
                       ("bold", "italic", "supscript", "subscript", "emboss", "engrave"))
                or any(c.get("type", "NONE") != "NONE" for c in s.iter("{*}underline", "{*}shadow", "{*}outline"))):
            continue
        choices[pt] = key
    return [dict(id=choices[pt], pt=pt // 100) for pt in sorted(choices)]


def guides(data, items, styles=None):
    """Offer wide, prominent positions and nearby paragraphs for manual review.

    Reuse the scan's paragraph order and read only the small style dictionary.
    Never infer the meaning of the old text or change an existing connection.
    """
    if styles is None:
        styles = _styles(data)
    fonts = {key: _units(s.get("height")) for key, s in styles.items()}
    # Reuse the scanned header. Only local placement suggestions need these
    # flags, and no original glyph, paragraph ID or text goes into the prompt.
    if styles:
        root = next(iter(styles.values())).getroottree().getroot()
        dashes = {b.get("id") for b in root.iter("{*}bullet") if b.get("char") == "-"}
        paragraphs = {p.get("id"): p for p in root.iter("{*}paraPr")}
        for item in items[:128]:
            prop = paragraphs.get(item.get("_para"))
            if prop is None:
                continue
            heading = prop.find("{*}heading")
            if heading is not None and heading.get("type") == "BULLET" and heading.get("idRef") in dashes:
                item["dashBullet"] = True
            if prop.find("{*}align[@horizontal='CENTER']") is not None:
                item["centered"] = True
    titles, bodies = [], []
    for i, x in enumerate(items[:128]):
        font = fonts.get(x["style"], 0)
        size = x.get("_size")
        if not font or size is False:
            continue
        x["fontPt"] = font / 100
        first_section = x["id"].startswith("P0_")
        if not x["length"] and not size:
            # Small spacers remain available in the full position list.
            if font >= 900:
                bodies.append((not first_section, 1, -font, i, x["id"]))
            continue
        if x["hint"] not in ("문자", "불릿형", "소제목형"):
            continue
        # Allow for rounding in a cell about fourteen full-width glyphs wide.
        if size and (size[0] < font * 13.9 or size[1] < font):
            continue
        if first_section and i < 32:
            titles.append((-font, i, x["id"]))
        if size and size[1] < font * 4:
            continue
        # A full body panel on the first page may precede several pages of
        # annexes. Offer it alongside flowing text, ahead of smaller cells.
        panel = size and size[0] >= font * 22 and size[1] >= font * 10
        priority = (2 if panel else 3) if size else 0
        bodies.append((not first_section, priority, 0, i, x["id"]))
    if not titles:
        return {}
    titles.sort()
    first = titles[0][1]
    # A later annex table should not displace an earlier body or empty
    # writing area. Keep both options available for the author's review.
    options = sorted(row for row in bodies if row[3] > first)
    body = [row[4] for row in options]
    panel_index = next((k for k, row in enumerate(options) if not row[0] and row[1] == 2), None)
    if panel_index and options[panel_index][3] < options[0][3]:
        body.insert(0, body.pop(panel_index))
    return dict(title=[key for _, _, key in titles[:6]], body=body[:6])


def _scan(data, *, details, flow_position=None, unmapped=None, cell_geometry=False):
    from .template_fill import checked_entries
    items, ids = [], set()
    try:
        with ZipFile(BytesIO(data)) as z:
            entries = list(checked_entries(z))
            for info, match in checked_sections(entries):
                root = etree.fromstring(z.read(info), etree.XMLParser(resolve_entities=False, no_network=True))
                check(not root.getroottree().docinfo.doctype, "editor_template", 422)
                containers = {}
                editable = set()
                for p, item in targets(root, int(match[1]), details=details):
                    check(item["id"] not in ids, "editor_template", 422)
                    ids.add(item["id"])
                    if unmapped is not None:
                        editable.add(p)
                    check(len(ids) <= LIMIT, "editor_template_positions", 413)
                    if flow_position == item["id"]:
                        check(_table_anchor(p, root) is not None, "editor_input", 422)
                    if details:
                        parent = p.getparent()
                        if parent not in containers:
                            containers[parent] = parent is not root and _table_anchor(p, root) is not None
                        extra: dict[str, object] = {"canFlow": True} if containers[parent] else {}
                        if len(items) < 128:
                            extra["_para"] = p.get("paraPrIDRef")
                        if (cell_geometry or len(items) < 128) and p.getparent() is not root:
                            tc = next(p.iterancestors("{*}tc"), None)
                            cell = tc.find("{*}cellSz") if tc is not None else None
                            size = ((_units(cell.get("width")), _units(cell.get("height")))
                                    if cell is not None else False)
                            if cell_geometry and size:
                                extra["cellWidth"] = size[0]
                            if len(items) < 128:
                                extra["_size"] = size
                            items.append({**item, **extra})
                        else:
                            items.append({**item, **extra})
                if unmapped is not None:
                    for p, protected in _unmapped_paragraphs(root, editable):
                        if paragraph_text(p).strip():
                            unmapped["protected" if protected else "clearable"] += 1
    except (BadZipFile, ValueError, TypeError, RuntimeError, etree.XMLSyntaxError) as exc:
        raise HTTPException(422, "editor_template") from exc
    check(ids, "editor_template_slots", 422)
    return items, ids


def inspect(store, db, owner, handle, through=None, flatten_field=False):
    data, hash_value = read_source(store, db, owner, handle, through is not None)
    data = scoped(data, through, flatten_field)
    return describe(data, handle, hash_value, through, flatten_field)


def describe(data, handle, hash_value, through=None, flatten_field=False, *, cell_geometry=False):
    # Report counts only to the owner. These paragraphs cannot be selected
    # and their text must never be part of an AI location proposal.
    unmapped = {"protected": 0, "clearable": 0}
    items, _ = _scan(data, details=True, unmapped=unmapped, cell_geometry=cell_geometry)
    styles = _styles(data)
    result: dict = dict(handle=handle, sha256=hash_value, items=items,
                        guides=guides(data, items, styles), textStyles=text_styles(styles))
    if any(unmapped.values()):
        result["unmappedText"] = unmapped
    if flatten_field:
        result["flattenField"] = True
    for item in items[:128]:
        item.pop("_size", None)
        item.pop("_para", None)
    with ZipFile(BytesIO(data)) as z:
        if any(n.lower().endswith((".wmf", ".emf")) for n in z.namelist()):
            result["vectors"] = True
    if through is not None:
        result["through"] = through
    return result


def validate(store, db, owner, mapping, *, preparing=False):
    return validate_source(mapping, lambda handle, prefix: read_source(store, db, owner, handle, prefix),
                           preparing=preparing)


def validate_source(mapping, read, *, preparing=False):
    """Validate positions against the exact source supplied by the owning host."""
    check(isinstance(mapping, dict) and set(mapping) - {
          "properties", "through", "flattenField", "fitPlacement", "clearOtherText", "blankVectors"}
          == {"handle","sha256","slots"} and type(mapping.get("clearOtherText", False)) is bool
          and type(mapping.get("fitPlacement", False)) is bool and type(mapping.get("blankVectors", False)) is bool,
          "editor_input", 422)
    data, hash_value = read(mapping["handle"], mapping.get("through") is not None)
    check(hash_value == mapping["sha256"], "editor_changed", 409)
    data = scoped(data, mapping.get("through"), mapping.get("flattenField", False))
    slots = mapping["slots"]
    check(isinstance(slots, dict) and 0 < len(slots) <= LIMIT
          and any(v != "비우기" for v in slots.values())
          and all(isinstance(v, str) and re.fullmatch(r"[^{}\x00-\x1f]{1,64}", v) and v.strip()==v
                  for v in slots.values()), "editor_template_slots", 422)
    properties = mapping.get("properties", {})
    check(isinstance(properties, dict) and properties.keys() <= slots.keys(), "editor_input", 422)
    selectable = flow_position = None
    single_body = list(slots.values()).count("본문") == 1
    for position, rule in properties.items():
        check(isinstance(rule, dict), "editor_input", 422)
        for key, value in rule.items():
            if key == "pressFit":
                check((value, slots[position]) in (("title", "제목"), ("release", "보도시점"))
                      or (value == "inline" and slots[position] == "보도시점"
                          and not ({"size", "prefix", "suffix", "label"} & rule.keys())
                          and list(slots.values()).count("보도시점") == 1),
                      "editor_input", 422)
                continue
            if key == "indent" and value not in OPTIONS["indent"]:
                check((value == "none" and slots[position] in ("제목", "부제", "본문"))
                      or (value == "hanging" and slots[position] == "부제"), "editor_input", 422)
                continue
            if key == "lead":
                check(value in ("unmapped", "marked", "hanging") and single_body and slots[position] == "본문", "editor_input", 422)
                continue
            if key == "overflow":
                check(value == "afterTable" and single_body and slots[position] == "본문"
                      and rule.get("size") != "fixed", "editor_input", 422)
                flow_position = position
                continue
            if key == "textStyle":
                if selectable is None:
                    selectable = {item["id"] for item in text_styles(_styles(data))}
                check(slots[position] != "비우기" and isinstance(value, str) and value in selectable, "editor_input", 422)
                continue
            check(isinstance(value, str) and (
                value in OPTIONS.get(key, ()) or
                (key in ("prefix", "suffix", "headings", "listLabel", "endMark") and len(value) <= (80 if key=="headings" else 32)
                 and value.isprintable())), "editor_input", 422)
    # During sharing prepare() verifies mapped IDs as it scrubs the source.
    # Repeat bindings also need the original table structure before scrubbing.
    repeat = uses_repeats(properties)
    if not preparing or repeat:
        items, ids = _scan(data, details=repeat, flow_position=flow_position)
        check(slots.keys() <= ids, "editor_template_slots", 422)
        if repeat:
            repeat_rows.validate(items, slots, properties)
    return data


def _unmapped_paragraphs(root, editable):
    for p in root.iter("{*}p"):
        if p not in editable:
            yield p, any(c.get("protect", "0") != "0" for c in p.iterancestors("{*}tc"))


def clear_other_text(root, positions):
    """Opt-in removal from object-bearing paragraphs. Leave protected cells alone."""
    editable = {p for p, _ in positions}
    for p, protected in _unmapped_paragraphs(root, editable):
        if protected:
            continue
        for t in p.findall("{*}run/{*}t"):
            t.text = ""
            for child in t:
                child.tail = ""


OPTIONS = dict(tableRows=("repeat",), rowNumber=("circled",), repeated=("original","join"), indent=("original","outline"), label=("auto","hide","show"), duplicate=("exclude","keep"),
               missing=("blank","remove","original"), size=("auto","fixed"),
               next=("auto","link","split"))


def _compact(label):
    return "".join(label.split())


_TAG = re.compile(r"^\(([^()\n]{1,24})\)\s*[:：]?\s*(\S.*)$")
_STRUCTURAL_FIELDS = {"비우기", "전체", "본문", "제목", "부제"}

_RELEASE = re.compile(
    r"(?:보도(?:\s*시점)?\s*\((온라인|인터넷|지면)\)|"
    r"(?:\((온라인|인터넷|지면)\)|(온라인|인터넷|지면))(?:\s*보도)?(?:\s*시점)?)"
    r"(?:\s*[:：]\s*|\s+(?=\d))(.+)"
)


def release_headers(lines):
    """Explicit fields in a masthead can be on separate lines or a single row."""
    from .template_fill import LIST_MARKER
    parsed = {}
    for line in lines:
        line = LIST_MARKER.sub("", line)
        for part in re.split(r"\||[,，/／·](?=\s*\(?(?:(?:조간|석간)\s+지면|온라인|인터넷|지면))", line):
            value = re.sub(r"^보도\s*시점(?:\s*[:：]\s*|\s+(?=\(?(?:온라인|인터넷|지면)))", "", part.strip())
            # An edition can qualify the print label instead of the date.
            # Keep the source label in a joint cell and the edition in a split one.
            edition = re.fullmatch(r"(조간|석간)\s+지면\s*보도(?:\s*시점)?\s*[:：]\s*(.+)", value)
            if edition:
                date = edition[2].strip()
                if date.endswith(("조간", "석간")) and not date.endswith(edition[1]):
                    continue
                if not date.endswith(edition[1]):
                    date += " " + edition[1]
                parsed.setdefault("지면시점", {}).setdefault(date, value)
                continue
            match = _RELEASE.fullmatch(value)
            if match:
                label = match[1] or match[2] or match[3]
                key = "지면시점" if label == "지면" else "온라인시점"
                parsed.setdefault(key, {}).setdefault(match[4].strip(), value)
    return parsed


def press_headers(values):
    lines = masthead(values) or ()
    headers = release_headers(lines)
    # A lone ‘온라인’ can just as easily be an application channel.
    return headers if len(headers) == 2 or any("보도" in line for line in lines) else {}


def unplaced_releases(values, selected):
    """An identical date in the other channel does not cover this channel."""
    for key, entries in press_headers(values).items():
        aliases = ("지면",) if key == "지면시점" else ("온라인", "인터넷")
        if any(not any(line in content or (value in content and any(tag in name for tag in aliases))
                       for name, content in selected.items() if isinstance(content, str)) for value, line in entries.items()):
            yield key, entries


def with_lead(body, values, slots, fields, *, mark_subtitle=False, included=None):
    """Only unmapped, unambiguous fields, never the entire private masthead."""
    names = {_compact(k) for k in slots.values()}
    parts = []
    subtitle = values.get("부제")
    if subtitle and "부제" not in names and subtitle not in body:
        from .template_fill import LIST_MARKER
        if included is not None:
            included.append("부제")
        parts.append("- " + subtitle if mark_subtitle and not LIST_MARKER.match(subtitle) else subtitle)
    subtitle_lines = len(parts[0].splitlines()) if parts else 0
    times = []
    selected = {k: fields[k] for k in names if k in fields}
    for key, entries in unplaced_releases(values, selected):
        if key not in names and len(entries) == 1:
            if included is not None:
                included.append(key)
            times.append(next(iter(entries.values())))
    if times:
        # Keep both channels together even when only the first paragraph
        # stays in the table.
        parts.append(" / ".join(times))
    return "\n".join([*parts, body]), subtitle_lines


def masthead(values):
    from .template_fill import TITLE_FIELD
    lines = values.get("전체", "").splitlines()
    title = next((i for i, line in enumerate(lines) if re.match(r"^#{1,2}\s+", line)), None)
    if title is None and values.get("제목") and values.get("본문"):
        title = next((i for i, line in enumerate(lines) if TITLE_FIELD.fullmatch(line.strip())), None)
    return lines[:title] if title is not None else None


def named_values(values, slots, groups=None):
    """Resolve one-to-one labels from the approved map, without guessing from prose."""
    names = {_compact(k) for k in slots.values()} - _STRUCTURAL_FIELDS
    exact = {}
    for label, value in values.items():
        key = _compact(label)
        if key in exact and exact[key] != value:
            exact[key] = None
        else:
            exact[key] = value
    result = {k: v for k, v in exact.items() if v}
    aliases = {}
    # A qualified key can supply the short field only when its qualifier is
    # itself mapped and the full key has no dedicated destination.
    candidates = {}
    for key, value in exact.items():
        if key in names or not value:
            continue
        matches = [key[i:] for i in range(1, len(key)) if key[:i] in names and key[i:] in names]
        if len(matches) == 1:
            candidates.setdefault(matches[0], []).append(key)
    for target, keys in candidates.items():
        if len(keys) == 1 and target not in exact:
            result[target] = exact[keys[0]]
            aliases[keys[0]] = target

    # Only standalone markers before the document title. Parse these before
    # interpreting punctuation inside values such as 12:00 as a separator.
    markers = {}
    for key, nodes in (groups or {}).items():
        for _, info in nodes:
            if sample := _TAG.fullmatch(info["sample"].strip()):
                markers.setdefault(_compact(sample[1]), set()).add(_compact(key))
    tagged = {}
    headers = masthead(values)
    for line in headers or ():
        if match := _TAG.fullmatch(line.strip()):
            tag = _compact(match[1])
            if not tag:
                continue
            # A shared prefix by itself is insufficient (e.g. 접수 and 접수자).
            targets = [tag] if tag in names else sorted(markers.get(tag, set()) & names)
            if len(targets) == 1:
                tagged.setdefault(targets[0], set()).add(match[2])
    for key, choices in tagged.items():
        if len(choices) == 1 and key not in exact and key not in candidates:
            result[key] = next(iter(choices))
    # Release times may share a single masthead. Never infer them from
    # body prose or a bare time of day, or join conflicting alternatives.
    releases = release_headers(headers or ())
    if ("보도시점" in names and "보도시점" not in exact and not names.intersection(releases)
            and len(releases) == 2 and all(len(entries) == 1 for entries in releases.values())):
        # For a single, explicitly mapped field, keep both channel labels
        # and the wording of the source. Do not fill a distribution date.
        result["보도시점"] = "\n".join(next(iter(entries.values())) for entries in releases.values())
    for mode, labels in (("온라인", ("온라인", "인터넷")), ("지면", ("지면",))):
        target = mode+"시점"
        if target not in names:
            continue
        choices = set(releases.get(target, {}))
        if headers is None and "본문" not in values:
            # A standalone structured response can consist entirely of fields.
            keys = [key for label in labels for key in (
                f"보도시점({label})", f"{label}보도시점", f"{label}보도", f"보도({label})", label)]
            choices.update(result[k] for k in keys if k in result)
        if target in exact and exact[target]:
            choices.add(exact[target])
        if len(choices) == 1 and target not in exact:
            result[target] = next(iter(choices))
        elif len(choices) > 1:
            result.pop(target, None)
    return result, aliases


def _release_row_space(p):
    """Release only the removed paragraph's measured space in a full-width row."""
    cell = next(p.iterancestors("{*}tc"), None)
    if cell is None or cell.get("protect", "0") != "0":
        return
    table = next(cell.iterancestors("{*}tbl"), None)
    if table is None or table.get("lock", "0") != "0" or table.get("colCnt") != "1":
        return
    size = table.find("{*}sz")
    row = cell.find("{*}cellSz")
    if size is None or row is None or size.get("heightRelTo") != "ABSOLUTE" or size.get("protect") != "0":
        return
    if any(span.get("rowSpan") != "1" for span in table.iter("{*}cellSpan")):
        return
    segments = p.findall("{*}linesegarray/{*}lineseg")
    amount = sum(int(s.get("vertsize", "0")) + int(s.get("spacing", "0")) for s in segments)
    heights = [int(n.get("height", "0")) for n in (row, size)]
    if 0 < amount < min(heights):
        for node, height in zip((row, size), heights):
            node.set("height", str(height - amount))
        anchor = next(table.iterancestors("{*}p"), None)
        if anchor is not None:
            for cache in anchor.findall("{*}linesegarray"):
                anchor.remove(cache)


def _remove_unused(p, first, last, *, release_space=True):
    parent = p.getparent()
    if (p.find("{*}run/{*}secPr") is not None or parent is not first.getparent() or p.get("pageBreak") == "1" or
            p.get("columnBreak") == "1" or len(parent.findall("{*}p")) <= 1):
        return False
    controls = p.findall("{*}run/{*}ctrl")
    if controls:
        # A closing marker can share the last populated paragraph only if it
        # closes this group's editable field and we cross no other content.
        if len(controls) != 1 or p.getprevious() is not last:
            return False
        end = controls[0].find("{*}fieldEnd")
        begin = first.findall("{*}run/{*}ctrl/{*}fieldBegin")
        if (end is None or len(begin) != 1 or not begin[0].get("id") or
                end.get("beginIDRef") != begin[0].get("id")):
            return False
        last.findall("{*}run")[-1].append(controls[0])
    if release_space:
        _release_row_space(p)
    parent.remove(p)
    return True


def _value_with_wrapper(info, text):
    # Parentheses are often the only separator between adjacent borderless cells.
    sample = info["sample"].strip()
    if (info["hint"] == "전화형" and sample.startswith("(") and sample.endswith(")")
            and sample.count("(") == sample.count(")") == 1 and re.fullmatch(r"[0-9-]{8,19}", text.strip())):
        return "(" + text.strip() + ")"
    return text


def _trim_body(lines, slots, fields, properties, aliases):
    # Match only a contiguous, mapped label/value block at the very end.
    exclusions = {}
    for pos, key in slots.items():
        name = re.sub(r"\s+", "", key)
        rule = properties.get(pos, {})
        titles = exclusions.setdefault(name, set())
        # A field read only above the title cannot be a duplicate of a body line.
        if rule.get("duplicate") == "keep" or rule.get("repeated") == "join":
            exclusions[name] = None
        elif titles is not None:
            titles.update(h.strip() for h in rule.get("headings", "").split(",") if h.strip())
    titles = set()
    retained = []
    while lines:
        label, sep, text = lines[-1].replace("：", ":", 1).partition(":")
        field = aliases.get(_compact(label), _compact(label))
        if not sep or field not in exclusions or fields.get(field) != text.strip():
            break
        if exclusions[field] is None:
            retained.append(lines.pop())
        else:
            titles.update(exclusions[field])
            lines.pop()
    if retained:
        lines.extend(reversed(retained))
        return
    if titles and lines and re.sub(r"^#{1,6}\s+", "", lines[-1].strip()) in titles:
        lines.pop()


def prefix_runs(texts, prefix):
    """Return only a complete, configured prefix split at its own run boundaries."""
    if not prefix:
        return []
    parts = []
    for node in texts[:-1]:
        if len(node) or not prefix.startswith(node.text or ""):
            return []
        part = node.text or ""
        parts.append(part)
        prefix = prefix[len(part):]
        if not prefix or (prefix.isspace() and (texts[len(parts)].text or "").startswith(prefix)):
            return parts
    return []


def value_text_index(p, key, info, start=0):
    """Pick the template's value run before clearing text, also for shared blanks."""
    texts = p.findall("{*}run/{*}t")
    if len(texts) < 2 or key in (None, "비우기"):
        return 0
    if info["hint"] in ("온라인시점", "지면시점"):
        return 1
    if p.find("{*}run/{*}ctrl/{*}fieldEnd") is not None:
        return 0
    first = None
    counts, indexes = {}, {}
    for i, t in enumerate(texts[start:], start):
        text = "".join(t.itertext()).strip()
        if not text:
            continue
        if re.fullmatch(r"\{\{[^{}]{1,64}\}\}", text):
            return i
        if first is None:
            first = i
        style = t.getparent().get("charPrIDRef", "0")
        indexes.setdefault(style, i)
        counts[style] = counts.get(style, 0) + len(re.sub(r"\s+", "", text))
    # A body often begins with spaces or a short emphasis run. In a form cell,
    # the first nonblank run instead carries the field's own base typography.
    if counts and (key in ("본문","전체","부제") or (len(texts)>1 and re.fullmatch(r" *[○◯ㅇ▪•] *",texts[0].text or ""))):
        return indexes[max(counts, key=counts.__getitem__)]
    return first if first is not None else start


def _decorate(key, info, rule, text):
    if not text:
        if not rule and info["hint"] in ("온라인시점", "지면시점") and key == info["hint"]:
            return info["sample"].split(")")[0]+") ", ""
        return "", ""
    # Follow the template's numeric date convention in a narrow print cell.
    # Never abbreviate arbitrary free text, explicit formatting or times.
    if (not rule and key == "지면시점" and " · 표 " in info["location"]
            and re.fullmatch(r"\s*\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.\s*(?:\([월화수목금토일]\))?\s*", info["sample"])
            and re.fullmatch(r"\d{4}년\s*\d{1,2}월\s*\d{1,2}일\s*(?:조간|석간)", text)):
        from .press_layout import numeric_date
        text = numeric_date(text)
    label = rule.get("label")
    if label in ("show", "hide"):
        text = re.sub(r"^\s*" + re.escape(key) + r"\s*[:：]\s*(?=\S)", "", text, count=1)
        if label == "show":
            text = key + ": " + text
    prefix = ""
    suffix = ""
    if info["hint"] in ("온라인시점","지면시점") and key == info["hint"]:
        prefix = info["sample"].split(")")[0]+") "
    elif (key == "부제" or rule) and info["hint"] == "불릿형":
        prefix = "- "
    elif rule and info["length"] == len(info["sample"]) and (pair := _pair(info["sample"])):
        prefix, suffix = pair
    elif _value_with_wrapper(info, text) != text:
        prefix, suffix = "(", ")"
    prefix, suffix = rule.get("prefix", prefix), rule.get("suffix", suffix)
    if not rule:
        return prefix, text + suffix
    return ("" if text.startswith(prefix) else prefix), text + ("" if text.endswith(suffix) else suffix)


def _discard_spacer_cache(cell_text):
    # An empty paragraph can still carry the original cell's line positions.
    # Mixing these with reflowed text can push a single glyph onto another line.
    for p in cell_text.findall("{*}p"):
        runs = p.findall("{*}run")
        if not runs or p.get("pageBreak") == "1" or p.get("columnBreak") == "1":
            continue
        if all(len(r) == len(r.findall("{*}t")) and all(not len(t) and not t.text for t in r) for r in runs):
            for cached in p.findall("{*}linesegarray"):
                p.remove(cached)


def apply(root, section, slots, values, used, pending, remaining, properties=None, links=None,
          retained=None, clear_other=False, emptied=None, cell_fields=None, flush=None, press=None, body=None, included=None, color_runs=None):
    properties = properties or {}
    groups = {}
    positions = list(targets(root, section, repeats=uses_repeats(properties)))
    if clear_other:
        clear_other_text(root, positions)
    repeated = repeat_rows.apply(positions, section, slots, properties, values, remaining, used, color_runs=color_runs)
    for p, info in positions:
        if properties.get(info["id"], {}).get("tableRows"):
            continue
        key = slots.get(info["id"])
        if key:
            groups.setdefault(key, []).append((p,info))
    fields, aliases = named_values(values, slots, groups)
    reflow_cells = set()
    fit_title = press is not None and any(rule.get("pressFit") == "title" for rule in properties.values())
    # An opt-in header list may span several labelled lines. Only combine
    # values above the title, never conflicting labels in a document body.
    header = re.split(r"(?m)^#{1,2}\s+", values.get("전체", ""), maxsplit=1)
    header_lines = header[0].splitlines() if len(header) == 2 else []
    for key, nodes in groups.items():
        name = _compact(key)
        value = fields.get(name, "")
        if name == "본문" and repeated:
            value = repeat_rows.exclude_bound_tables(value, repeated)
        if name not in _STRUCTURAL_FIELDS and all(
            properties.get(info["id"], {}).get("repeated") == "join" for _, info in nodes
        ):
            entries = []
            for line in header_lines:
                parts = re.split("[:：]", line, maxsplit=1)
                if len(parts) == 2 and _compact(parts[0]) == name and parts[1].strip():
                    entries.append(parts[1].strip())
            # Never fall back to a similarly named item in the body or a table.
            value = ", ".join(dict.fromkeys(entries))
        subtitle_lines = 0
        lead = properties.get(nodes[0][1]["id"], {}).get("lead")
        if value and key == "본문" and len(nodes) == 1 and lead in ("unmapped", "marked", "hanging"):
            value, subtitle_lines = with_lead(value, values, slots, fields, mark_subtitle=lead == "marked", included=included)
        if key == "비우기":
            value = ""
        elif value:
            used[key] = value
        else:
            pending.add(key)
        lines = [s for s in value.splitlines() if s.strip()]
        check(len(lines) <= 500, "editor_size", 413)
        grids = {}
        if body and all(properties.get(info["id"], {}).get("size") != "fixed" for _,info in nodes):
            lines, grids = body.blocks(value, [p for p,_ in nodes], skip_empty=True)
        # Do not repeat a separate labelled footer in the body.
        if key == "본문":
            _trim_body(lines, slots, fields, properties, aliases)
        if body and len(nodes) == 1 and nodes[0][0].getparent() is root:
            body.align_ending(lines, grids, properties.get(nodes[0][1]["id"], {}))
        remaining[0] -= len(value)
        check(remaining[0] >= 0, "editor_size", 413)
        first = nodes[0][0]
        placed = None
        if press is not None and (key == "부제" or (lines and key in ("제목", "보도시점"))):
            rules = [properties.get(info["id"], {}) for _, info in nodes]
            if ((key == "부제" or rules[0].get("pressFit")) and list(slots.values()).count(key) == len(nodes)
                    and all(r.get("size") != "fixed" for r in rules)
                    and (key != "보도시점" or all(not ({"prefix", "suffix"} & r.keys()) and
                                               r.get("label", "auto") == "auto" for r in rules))):
                placed = press[key] = []
        body_styles = {}
        if key == "본문" and len(nodes) > 1:
            for paragraph, detail in nodes:
                if detail["hint"] in ("소제목형", "문자"):
                    texts = paragraph.findall("{*}run/{*}t")
                    start = len(prefix_runs(texts, properties.get(detail["id"], {}).get("prefix")))
                    pos = value_text_index(paragraph, key, detail, start)
                    if texts:
                        body_styles[detail["hint"]] = texts[pos].getparent().get("charPrIDRef", "0")
        for i,(p,info) in enumerate(nodes):
            rule = properties.get(info["id"], {})
            inline = key == "보도시점" and rule.get("pressFit") == "inline"
            no_indent = rule.get("indent") == "none" and key in ("제목", "부제", "본문")
            hanging = (key == "부제" and rule.get("indent") == "hanging") or (subtitle_lines and lead == "hanging")
            if no_indent or hanging or "pressFit" in rule:
                # Layout choices alone must not opt into wrappers from the sample.
                rule = {k: v for k, v in rule.items() if k not in ("indent", "pressFit")}
            if inline:
                rule = dict(rule, prefix="보도시점 : ", size="fixed")
            fixed = rule.get("size") == "fixed"
            if links is not None and rule.get("next") in ("link", "split"):
                # A cell's page relationship belongs to its enclosing block.
                anchor = list(p.iterancestors("{*}p"))
                links[anchor[-1] if anchor else p] = rule["next"]
            runs = p.findall("{*}run")
            text_nodes = p.findall("{*}run/{*}t")
            marker = bullet_prefix(info["sample"]) if key != "비우기" and i < len(lines) else ""
            label = rule.get("prefix",marker)
            label_parts = prefix_runs(text_nodes,label)
            index = value_text_index(p,key,info,len(label_parts))
            primary = text_nodes[index].getparent() if text_nodes else runs[0]
            if i >= len(lines) and key != "비우기":
                missing = rule.get("missing")
                if missing == "original":
                    if retained is not None:
                        retained.add(key)
                    continue
                if missing == "remove" or (i and not fixed and (lines or missing is None)):
                    last = nodes[max(0, len(lines)-1)][0]
                    # The title fit computes the whole box once, without the original
                    # line cache (which is absent from scrubbed shared copies).
                    fitting = fit_title and placed is not None and key in ("제목", "부제")
                    if _remove_unused(p, first, last, release_space=not fitting):
                        continue
            if (key == "비우기" or (key == "부제" and i >= len(lines))) and emptied is not None:
                emptied.append(p)
                if key == "비우기" and press is not None and not rule:
                    press.setdefault("cleared", set()).add(p)
            static_fields.clear_paragraph(p)
            for cached in p.findall("{*}linesegarray"):
                p.remove(cached)
            parts = (lines[i:] if i == len(nodes)-1 else lines[i:i+1]) or [""]
            # A date with a year or a channel label can wrap just like a long
            # title. The reviewer must see which header cells need inspection.
            if (cell_fields is not None and parts[0]
                    and key in ("제목", "부제", "본문", "전체", "보도시점", "온라인시점", "지면시점")
                    and next(p.iterancestors("{*}tc"), None) is not None):
                cell_fields.add(key)
            anchor = None
            if rule.get("overflow") == "afterTable":
                anchor = _table_anchor(p, root)
                check(anchor is not None and key == "본문" and len(nodes) == 1 and not fixed,
                      "editor_input", 422)
            if key == "본문" and len(body_styles) == 2:
                heading = re.match(r"^(?:#{2,6}\s+|>>|▶)", parts[0])
                kind = "소제목형" if heading else "문자"
                if kind != info["hint"]:
                    primary.set("charPrIDRef", body_styles[kind])
            if key == "본문":
                parts = [re.sub(r"^#{2,6}\s+", "", part) for part in parts]
            if fixed and len(parts) > 1:
                if inline and press is not None:
                    from .press_layout import time_pair
                    if pair := time_pair(parts):
                        parts = [" / ".join(pair)]
                        press["inline"] = True
                parts = [" ".join(parts)]
            texts = p.findall("{*}run/{*}t")
            if not texts:
                texts = [etree.SubElement(runs[0], runs[0].tag[:-3]+"t")]
            for t in texts:
                # Clearing only .text would leave the previous value after a tab or line break.
                del t[:]
                t.text = ""
            # Use the owner's selected existing character definition only on
            # the new text. Never assign a new style to unchanged source runs.
            if parts[0] and "textStyle" in rule:
                primary.set("charPrIDRef", rule["textStyle"])
                for t in texts:
                    t.getparent().set("charPrIDRef", rule["textStyle"])
            prefix, content = _decorate(key, info, rule, parts[0])
            if marker and parts[0] and "prefix" not in rule:
                prefix = "" if bullet_prefix(parts[0]) else marker
            if label_parts and (prefix == label or (not parts[0] and "prefix" in rule and key != "비우기")):
                for node,part in zip(texts,label_parts):
                    node.text = part
                # A separating space may belong to the answer's font rather
                # than the label. Keep it on its original side of the boundary.
                if parts[0]:
                    content = label[len("".join(label_parts)):] + content
            else:
                texts[0].text = prefix
            texts[index].text = (texts[index].text or "") + content
            expanded = [p]
            if placed is not None and (parts[0] or key == "부제"):
                placed.append(p)
            # A body position can start with several subtitles, followed by a
            # release time and prose. Only the actual subtitle items should hang.
            hanging = bool(hanging and not fixed and "prefix" not in rule and "suffix" not in rule
                           and rule.get("label", "auto") == "auto")
            if hanging and press is not None and placed is not None:
                press["hanging"] = True
            if (no_indent or hanging) and parts[0] and flush is not None:
                parent = p.getparent()
                if parent.getparent() is not None and etree.QName(parent.getparent()).localname == "tc":
                    reflow_cells.add(parent)
                flush.append((p, "부제" if subtitle_lines else key, rule.get("prefix", ""), hanging))
            if len(parts) > 1:
                # Preserve the outer field delimiters once around the whole replacement.
                # The first paragraph stays in the cell. Only plain new text
                # may continue outside it, never a field end or source control.
                tail = p.findall("{*}run/{*}ctrl/{*}fieldEnd") if anchor is None else []
                prev = anchor if anchor is not None else p
                for offset, line in enumerate(parts[1:], 1):
                    attrs = (p.attrib if anchor is None else
                             {k: v for k, v in p.attrib.items() if k in ("styleIDRef", "paraPrIDRef")})
                    new = etree.Element(p.tag, dict(attrs, id="2147483648", pageBreak="0", columnBreak="0"))
                    style = (primary.attrib if anchor is None else
                             {"charPrIDRef": primary.get("charPrIDRef", "0")})
                    run = etree.SubElement(new, primary.tag, style)
                    etree.SubElement(run, texts[0].tag).text = ("".join(_decorate(key, info, rule, line))
                                                               if rule else line)
                    expanded.append(new)
                    prev.addnext(new)
                    if placed is not None:
                        placed.append(new)
                    hang_line = hanging and (key == "부제" or offset < subtitle_lines)
                    if (no_indent or hang_line) and flush is not None:
                        flush.append((new, "부제" if hang_line else key, rule.get("prefix", ""), hang_line))
                    prev = new
                start = anchor if anchor is not None else p
                if links is not None and start in links:
                    links[prev] = links.pop(start)
                for end in tail:
                    run.append(end.getparent())
            if color_runs is not None and parts[0] and "textStyle" not in rule:
                listed = bool(marker or bullet_prefix(prefix + content))
                color_runs.append((primary, key, listed))
                for q in expanded[1:]:
                    color_runs.append((q.find("{*}run"), key, listed or bool(bullet_prefix(paragraph_text(q)))))
            if body and not fixed:
                for j, paragraph in enumerate(expanded, i):
                    body.place(paragraph, grids.get(j), rule)
    for parent in reflow_cells:
        _discard_spacer_cache(parent)
    return {p for nodes in groups.values() for p, _ in nodes}
