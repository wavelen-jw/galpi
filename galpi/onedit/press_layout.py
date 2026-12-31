"""Opt-in layout for mapped press cells in the new Galpi document."""
import re
from unicodedata import east_asian_width

import lxml.etree as etree

from .footer_group import _number
from .placement import _discard_lines, _objects, _size


def _cell(paragraphs, *, allow_span=False, floating_title=None):
    """Validate plain paragraphs. A spanning cell needs a separate grid check before resizing."""
    if not paragraphs:
        return
    sub = paragraphs[0].getparent()
    if sub is None:
        return
    cell = sub.getparent()
    if cell is None or not cell.tag.endswith("}tc") or cell.get("protect", "0") != "0":
        return
    span = cell.find("{*}cellSpan")
    if span is None or span.get("rowSpan") != "1":
        return
    merged = allow_span and _number(span.get("colSpan")) > 1
    if not merged and span.get("colSpan") != "1":
        return
    table = next(cell.iterancestors("{*}tbl"), None)
    if (table is None or not (table is floating_title or all(_size(table, inline="1"))
                              or (merged and all(_size(table, inline="0"))))
            or next(table.iterancestors("{*}tc"), None) is not None
            or cell.findall("{*}subList") != [sub] or sub.get("textDirection", "HORIZONTAL") != "HORIZONTAL"):
        return
    ps = sub.findall("{*}p")
    mapped = set(paragraphs)
    if len(ps) != len(sub) or not all(p.getparent() is sub for p in mapped):
        return
    for p in ps:
        if any(p.get(k, "0") != "0" for k in ("pageBreak", "columnBreak", "merged")):
            return
        runs = p.findall("{*}run")
        if len(p) != len(runs) + len(p.findall("{*}linesegarray")):
            return
        for run in runs:
            for node in run:
                if not isinstance(node.tag, str):
                    return
                if node.tag.endswith("}t") and not len(node) and (not node.text or p in mapped):
                    continue
                if node.tag.endswith("}ctrl") and len(node) == 1 and node.find("{*}colPr[@colCount='1']") is not None:
                    continue
                return
    return table, cell, ps


def _half_units(text):
    return sum(2 if east_asian_width(c) in "WFA" else 1 for c in text)


def _minimum(group, styles, fonts, *, wrap=False):
    table, cell, paragraphs = group
    margin = cell.find("{*}cellMargin") if cell.get("hasMargin") == "1" else table.find("{*}inMargin")
    if margin is None:
        return 0
    minimum = _number(margin.get("top")) + _number(margin.get("bottom"))
    width = 0
    if wrap:
        size = cell.find("{*}cellSz")
        if size is None:
            return 0
        width = _number(size.get("width")) - _number(margin.get("left")) - _number(margin.get("right"))
        if width <= 0:
            return 0
    for p in paragraphs:
        style = styles.get(p.get("paraPrIDRef"))
        if style is None:
            return 0
        spaces = style.findall(".//{*}lineSpacing")
        if not spaces or any(s.get("type") != "PERCENT" for s in spaces):
            return 0
        line = max(_number(s.get("value")) for s in spaces)
        heights = [fonts.get(run.get("charPrIDRef"), 0) for run in p.findall("{*}run")]
        if not line or not heights or not all(heights):
            return 0
        em = max(heights)
        rows = 1
        if wrap:
            # Do not let the renderer borrow the following row's height
            # for a wrapped headline or bullet. Reserve one em for variation
            # in glyph width and the hanging marker, without hard line breaks.
            text = "".join(t.text or "" for t in p.findall("{*}run/{*}t"))
            units = _half_units(text)
            available = width - em
            if available < em:  # The marker and a single syllable must fit.
                return 0
            rows = max(1, (units * em + 2 * available - 1) // (2 * available))
        minimum += rows * ((em * max(line, 100) + 99) // 100)
    return minimum


def _title_anchor(anchor, table):
    # A date table may precede the headline in the very same run. Only
    # allow normal inline flow, and never resize another object in the run.
    tables = _objects(anchor, "tbl", allow_column=True)
    if tables and tables[-1] is table and all(all(_size(t, inline="1")) for t in tables[:-1]):
        return True
    # Page furniture can occupy the same run or an adjacent one. These
    # independent controls stay intact, including pictures inside a footer.
    runs = anchor.findall("{*}run")
    if (len(runs) not in (1, 2) or table not in anchor.findall("{*}run/{*}tbl") or
            len(anchor) != len(runs) + len(anchor.findall("{*}linesegarray")) or
            any(anchor.get(k, "0") != "0" for k in ("pageBreak", "columnBreak", "merged"))):
        return False
    for run in runs:
        for node in run:
            if not isinstance(node.tag, str):
                return False
            if node is table or (node.tag.endswith("}t") and not len(node) and not node.text):
                continue
            if node.tag.endswith("}ctrl") and len(node) == 1 and isinstance(node[0].tag, str):
                control = node[0]
                if control.tag.endswith("}pageNum") and not len(control):
                    continue
                if (control.tag.endswith(("}header", "}footer")) and len(control) == 1
                        and control.find("{*}subList") is not None):
                    continue
            return False
    return True


def _grow_title_row(group, styles, fonts):
    """Grow only a full-width row. No cell can extend across its boundaries."""
    table, target, _ = group
    width, original = _size(table, inline="1")
    rows, cols = table.findall("{*}tr"), _number(table.get("colCnt"))
    if not width or not original or not cols or len(rows) != _number(table.get("rowCnt")):
        return False
    total = 0
    target_size = None
    for i, row in enumerate(rows):
        cells = row.findall("{*}tc")
        column = row_width = height = 0
        for cell in cells:
            addr, span, size = (cell.find("{*}" + name) for name in ("cellAddr", "cellSpan", "cellSz"))
            if (addr is None or span is None or size is None or addr.get("rowAddr") != str(i)
                    or addr.get("colAddr") != str(column) or span.get("rowSpan") != "1"):
                return False
            count = _number(span.get("colSpan"))
            w, h = _number(size.get("width")), _number(size.get("height"))
            if not count or not w or not h or (height and height != h):
                return False
            if cell is target and len(cells) == 1:
                target_size = size
            column += count
            row_width += w
            height = h
        if column != cols or row_width != width:
            return False
        total += height
    if total != original or target_size is None:
        return False
    minimum = _minimum(group, styles, fonts, wrap=True)
    delta = minimum - _number(target_size.get("height"))
    if delta <= 0 or original + delta > 2**31 - 1:
        return False
    target_size.set("height", str(minimum))
    table.find("{*}sz").set("height", str(original + delta))
    _discard_lines(table.getparent().getparent())
    return True


def _reflow_empty_box(anchor, cleared):
    """Invalidate a cleared box's old line position after its preceding headline reflows."""
    following = anchor.getnext()
    if not cleared or following is None or following.find("{*}linesegarray") is None:
        return
    tables = _objects(following, "tbl")
    if len(tables) != 1:
        return
    box = tables[0]
    pos, size = box.find("{*}pos"), box.find("{*}sz")
    if (box.get("rowCnt") != "1" or box.get("colCnt") != "1" or box.get("lock", "0") != "0"
            or box.get("textWrap") != "TOP_AND_BOTTOM" or size is None or size.get("protect", "0") != "0"
            or pos is None or pos.get("treatAsChar") != "0" or pos.get("flowWithText") != "1"
            or pos.get("allowOverlap", "0") != "0" or pos.get("holdAnchorAndSO", "0") != "0"
            or pos.get("vertRelTo") != "PARA" or pos.get("vertAlign") != "TOP"):
        return
    paragraphs = box.findall("{*}tr/{*}tc/{*}subList/{*}p")
    if cleared.issuperset(paragraphs) and _cell(paragraphs, floating_title=box):
        # Let Onedit lay out the anchor. Keep the frame, offsets and page setup.
        _discard_lines(following)


def _fit_title(parts, styles, fonts):
    """Set a minimum for each wrapped row before measuring the whole table."""
    titles, subtitles = parts["제목"], parts.get("부제", [])
    shared = bool(subtitles and subtitles[0].getparent() is titles[0].getparent())
    title = _cell(titles + subtitles if shared else titles, allow_span=True)
    if not title:
        return False
    table = title[0]
    anchor = table.getparent().getparent()
    if (table.get("noAdjust", "0") != "0" or table.get("cellSpacing", "0") != "0"
            or not _title_anchor(anchor, table)):
        return False
    if table.get("colCnt") != "1" or table.find("{*}tr/{*}tc") is not title[1]:
        return (not subtitles or shared) and _grow_title_row(title, styles, fonts)
    if table.get("rowCnt") not in ("1", "2", "3") or title[1].find("{*}cellSpan").get("colSpan") != "1":
        return False
    cells = table.findall("{*}tr/{*}tc")
    if len(cells) != int(table.get("rowCnt")) or len(table.findall("{*}tr")) != len(cells):
        return False
    sizes, remove = [], []
    cleared = parts.get("cleared", set())
    for i, cell in enumerate(cells):
        size = cell.find("{*}cellSz")
        if size is None or not (height := _number(size.get("height"))):
            return False
        if i == 2:
            # Keep the dimensions of a separate, explicitly cleared footnote.
            note = cell.findall("{*}subList/{*}p")
            if not _cell(note) or not cleared.issuperset(note):
                return False
            sizes.append((size, height, height))
            continue
        group = title if not i else _cell(subtitles)
        if not group or cell is not group[1]:
            return False
        # Only drop plain paragraphs the owner explicitly chose to clear.
        # Retain unmapped spacers and all anchors, fields and list controls.
        keep = []
        for p in group[2]:
            if p in cleared and p.find("{*}run/{*}ctrl") is None:
                remove.append(p)
            else:
                keep.append(p)
        row = (table, cell, keep)
        minimum = _minimum(row, styles, fonts, wrap=True)
        if not minimum or not keep:
            return False
        if len(cells) == 1 and not shared and len(titles) == 1:
            # A stand-alone headline is often a banner, not a tight text
            # frame. Retain up to one line of breathing room on either side.
            padding = 3 * _minimum(row, styles, fonts)
            minimum = max(minimum, min(height, padding))
        sizes.append((size, height, minimum))
    outer = table.find("{*}sz")
    original = _number(outer.get("height"))
    saved = sum(h - new for _, h, new in sizes)
    if not remove and all(h == new for _, h, new in sizes):
        return False
    if original < sum(h for _, h, _ in sizes) or original - saved > 2**31 - 1:
        return False
    for p in remove:
        p.getparent().remove(p)
    for size, _, new in sizes:
        size.set("height", str(new))
    outer.set("height", str(original - saved))
    _discard_lines(anchor)
    if saved:
        _reflow_empty_box(anchor, cleared)
    return True


def _space_below_release(parts):
    """Keep a floating headline below an inline date table in the same run."""
    table = next(parts["제목"][0].iterancestors("{*}tbl"), None)
    release = next(parts["보도시점"][0].iterancestors("{*}tbl"), None)
    if table is None or release is None:
        return False
    anchor = table.getparent().getparent()
    if (_objects(anchor, "tbl") != [table, release] or table.get("textWrap") != "TOP_AND_BOTTOM"
            or table.get("colCnt") != "1" or table.get("rowCnt") not in ("1", "2")
            or release.get("rowCnt") != "1" or release.get("colCnt") not in ("2", "3", "4", "5")
            or table.get("lock", "0") != "0" or table.get("noAdjust", "0") != "0"):
        return False
    pos, sz = table.find("{*}pos"), table.find("{*}sz")
    offsets = {"treatAsChar": "0", "allowOverlap": "0", "vertRelTo": "PARA", "horzRelTo": "PARA",
               "vertAlign": "TOP", "horzAlign": "LEFT", "horzOffset": "0"}
    if (pos is None or any(pos.get(k) != v for k, v in offsets.items()) or sz is None
            or sz.get("protect", "0") != "0" or sz.get("widthRelTo") != "ABSOLUTE"
            or sz.get("heightRelTo") != "ABSOLUTE" or not _number(sz.get("height"))
            or not _number(sz.get("width")) or pos.get("holdAnchorAndSO", "0") != "0"):
        return False
    width, height = _size(release, inline="1")
    offset = _number(pos.get("vertOffset"))
    margin, gap = release.find("{*}outMargin"), table.find("{*}outMargin")
    if not width or not height or margin is None or gap is None:
        return False
    needed = height + _number(margin.get("top")) + _number(margin.get("bottom")) + _number(gap.get("top"))
    if not 0 < offset < needed < 2**31:
        return False
    # Refuse mixed content, protected or spanning cells, and other anchors.
    approved = set(parts["제목"]).union(parts.get("부제", []), parts.get("cleared", []))
    if not approved.issuperset(table.findall("{*}tr/{*}tc/{*}subList/{*}p")):
        return False
    for obj in (table, release):
        cells = obj.findall("{*}tr/{*}tc")
        expected = int(obj.get("rowCnt")) * int(obj.get("colCnt"))
        if len(cells) != expected or any(not _cell(c.findall("{*}subList/{*}p"), floating_title=table) for c in cells):
            return False
    pos.set("vertOffset", str(needed))
    _discard_lines(anchor)
    return True


def _separate_inline_rows(table):
    """Retain an existing line boundary when resizing the second of two inline tables."""
    run = table.getparent()
    p = run.getparent()
    runs, lines = p.findall("{*}run"), p.findall("{*}linesegarray/{*}lineseg")
    if (p.getparent() is None or p.getparent().getparent() is not None or len(lines) != 2
            or len(runs) not in (1, 2) or runs[-1] is not run or len(p) != len(runs)+1
            or any(p.get(k, "0") != "0" for k in ("pageBreak", "columnBreak", "merged"))):
        return
    if len(runs) == 2:
        # Keep section/column controls exactly once, on the first line.
        first = runs[0]
        ctrl = first.find("{*}ctrl")
        if (len(first) != 2 or first.find("{*}secPr") is None or ctrl is None
                or len(ctrl) != 1 or ctrl.find("{*}colPr[@colCount='1']") is None):
            return
    tabs = run.findall("{*}tbl")
    tail = run.find("{*}t")
    if (len(tabs) != 2 or tabs[-1] is not table or len(run) != 3 or tail is None
            or run[-1] is not tail or len(tail) or tail.text):
        return
    widths = [_size(t, inline="1")[0] for t in tabs]
    available = _number(lines[0].get("horzsize"))
    if (not all(widths) or not max(widths) <= available < sum(widths)
            or available != _number(lines[1].get("horzsize"))
            or _number(lines[1].get("vertpos")) <= _number(lines[0].get("vertpos"))):
        return
    row = p.makeelement(p.tag, dict(p.attrib, id="2147483648"))
    child = etree.SubElement(row, run.tag, run.attrib)
    child.append(table)
    etree.SubElement(child, tail.tag)
    p.addnext(row)


def _release_size(group, styles, fonts, preferred_width, em):
    """Give both lines room without moving the labels or changing the table width."""
    table, cell, _ = group
    if table.get("rowCnt") != "1" or table.get("colCnt") not in ("2", "3", "4", "5"):
        return
    cells = table.findall("{*}tr/{*}tc")
    if len(cells) != int(table.get("colCnt")) or cells[1] is not cell:
        return
    sizes = []
    for c in cells:
        size = c.find("{*}cellSz")
        if size is None or not _cell(c.findall("{*}subList/{*}p")):
            return
        sizes.append(size)
    def label(c):
        return "".join("".join(t.text or "" for t in c.iter("{*}t")).split())
    if label(cells[0]) not in ("보도시점", "보도일시"):
        return
    outer = table.find("{*}sz")
    original = _number(outer.get("height"))
    widths = [_number(s.get("width")) for s in sizes]
    if len(cells) == 5 and (label(cells[2]) or label(cells[3]) != "배포"):
        return
    if (preferred_width and len(cells) == 4 and label(cells[2]) == "배포" and not label(cells[3])
            and all(widths) and sum(widths) == _number(outer.get("width"))):
        # Preserve most of an empty distribution cell and all populated ones.
        space = min(widths[3] * 2 // 5, preferred_width - widths[1])
        if space > 0:
            sizes[1].set("width", str(widths[1] + space))
            sizes[3].set("width", str(widths[3] - space))
    # Even after borrowing width the date can wrap. Reserve space on
    # a plain single row without moving a neighbouring populated field.
    remaining = _number(sizes[1].get("width"))
    margin = cell.find("{*}cellMargin") if cell.get("hasMargin") == "1" else table.find("{*}inMargin")
    if margin is None:
        return
    padding = _number(margin.get("left")) + _number(margin.get("right"))
    # With no side padding half an em of clearance already fits a final digit.
    threshold = preferred_width if padding else preferred_width - em // 2
    wrap = (remaining < threshold and len(cells) >= 4 and not label(cells[-1])
            and not any(c.get("protect", "0") != "0" for c in cells))
    minimum = _minimum(group, styles, fonts, wrap=wrap)
    if original and original < minimum < 2**31 and all(_number(s.get("height")) == original for s in sizes):
        for s in [outer, *sizes]:
            s.set("height", str(minimum))
        anchor = table.getparent().getparent()
        _separate_inline_rows(table)
        _discard_lines(anchor)


def numeric_date(text):
    return re.sub(r"^(?:(\d{4})년\s*)?(\d{1,2})월\s*(\d{1,2})일",
                  lambda m: (m[1]+"." if m[1] else "") + m[2]+"."+m[3]+".", text)


def time_pair(lines, *, pad=False):
    """Only abbreviate a complete pair with explicit, distinct channels."""
    from .layout_map import release_headers

    channels = set()
    result = []
    for text in lines:
        parsed = release_headers([text])
        if len(parsed) != 1:
            return
        channel, values = next(iter(parsed.items()))
        if channel in channels or len(values) != 1 or next(iter(values.values())) != text:
            return
        channels.add(channel)
        date = numeric_date(next(iter(values)))
        label = "온라인" if channel == "온라인시점" else ("지면　" if pad else "지면")
        result.append(label + " " + date)
    if len(channels) == 2:
        return result


def _date_width(node, text, fonts, spacing):
    key = node.getparent().get("charPrIDRef")
    # Wide tracking is common in short labels. When a date inherits that
    # style use its positive spacing, never change the original style.
    units = (_half_units(text) + 2) * 50 + spacing.get(key, 0) * max(0, len(text) - 1)
    return fonts.get(key, 0) * units // 100


def _align_release(paragraphs, styles, fonts, spacing):
    if len(paragraphs) != 2:
        return False
    group = _cell(paragraphs)
    # Merged release fields may carry text, never resize their grid.
    if not group and not _cell(paragraphs, allow_span=True):
        return False
    nodes = []
    for p in paragraphs:
        texts = [t for t in p.findall("{*}run/{*}t") if t.text]
        style = styles.get(p.get("paraPrIDRef"))
        if (len(texts) != 1 or style is None or style.find("{*}align") is None
                or any(h.get("type") != "NONE" for h in style.findall("{*}heading"))):
            return False
        nodes.append(texts[0])
    pair = time_pair([node.text for node in nodes], pad=True)
    if not pair:
        return False
    edits = list(zip(nodes, pair))
    # Preserve both horizontal and vertical alignment from the template.
    for node, line in edits:
        node.text = line
    if group:
        # A time with 오전/오후 can wrap even without a year. Reserve one em
        # for padding and variation in glyph widths on the longer line.
        width = max(_date_width(node, line, fonts, spacing) for node, line in edits)
        em = max(fonts.get(node.getparent().get("charPrIDRef"), 0) for node in nodes)
        _release_size(group, styles, fonts, width, em)
    return True


def fit(parts, header, applied):
    doc = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True))
    props = doc.find(".//{*}paraProperties")
    if doc.getroottree().docinfo.doctype or props is None:
        return
    definitions = props.findall("{*}paraPr")
    styles = {x.get("id"): x for x in definitions}
    if len(styles) != len(definitions) or any(str(_number(k)) != k for k in styles):
        return
    fonts = {x.get("id"): _number(x.get("height")) for x in doc.iter("{*}charPr")}
    if parts.get("inline"):
        applied.add("inline")
    if parts.get("제목") and _fit_title(parts, styles, fonts):
        applied.add("title")
    if not parts.get("보도시점"):
        return
    spacing = {x.get("id"): min(100, max(_number(s.get("hangul")), _number(s.get("latin"))))
               for x in doc.iter("{*}charPr") if (s := x.find("{*}spacing")) is not None}
    if _align_release(parts["보도시점"], styles, fonts, spacing):
        applied.add("release")
        if parts.get("제목") and _space_below_release(parts):
            applied.add("title")
