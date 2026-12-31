"""Pipe tables embedded in variable document text, rendered as editable HWPX cells."""

from copy import deepcopy
import re
from unicodedata import combining, east_asian_width

import lxml.etree as et

from .policy import check

_HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
_HH = "{http://www.hancom.co.kr/hwpml/2011/head}"
_HC = "{http://www.hancom.co.kr/hwpml/2011/core}"
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_BREAK = re.compile(r"<br\s*/?>", re.I)
_MAX_CELLS = 4096


def _cells(line):
    """Handle optional outer pipes, empty values and escaped literal pipes."""
    line = line.strip()
    if "|" not in line:
        return []
    # An odd backslash escapes a pipe. Consume only the pipe escape.
    cells = []
    start = 0
    for pos, character in enumerate(line):
        if character != "|":
            continue
        back = pos
        while back > start and line[back - 1] == "\\":
            back -= 1
        if (pos - back) % 2:
            continue
        if pos:
            cells.append(line[start:pos].strip().replace(r"\|", "|"))
        start = pos + 1
    if not start:
        return []
    if start < len(line):
        cells.append(line[start:].strip().replace(r"\|", "|"))
    return cells


def parse_tables(lines: list[str]) -> dict[int, tuple[int, list[list[str]], list[str]]]:
    """Return nonoverlapping [start, end) tables. Keep ambiguous input as text."""
    tables = {}
    fence = ""
    i = 0
    while i + 1 < len(lines):
        first = lines[i]
        i += 1
        if fence:
            if first.strip().startswith(fence) and not first.strip().strip(fence[0]):
                fence = ""
            continue
        if marker := _FENCE.match(first):
            fence = marker[1]
            continue
        if "|" not in first or "|" not in lines[i]:
            continue
        rule = _cells(lines[i])
        if not rule or not all(re.fullmatch(":?-+:?", cell) for cell in rule):
            continue
        head = _cells(first)
        if len(head) != len(rule) or not any(head):
            continue
        align = [
            "CENTER" if c.startswith(":") and c.endswith(":") else "RIGHT" if c.endswith(":") else "LEFT"
            for c in rule
        ]
        rows = [head]
        end = i + 1
        while end < len(lines) and not _FENCE.match(lines[end]):
            row = _cells(lines[end])
            if not row:
                break
            rows.append(row)
            end += 1
        # GFM would truncate extra cells. Keep the whole source block verbatim instead.
        if (
            len(head) <= 32
            and len(rows) * len(head) <= _MAX_CELLS
            and all(len(row) == len(head) for row in rows)
        ):
            tables[i - 1] = (end, rows, align)
        i = end
    return tables


def _integer(value, default=0):
    return int(value) if value and len(value) <= 10 and value.isascii() and value.isdigit() else default


def _width(root):
    page = root.find(".//{*}pagePr")
    if page is None:
        return 48190
    span = _integer(page.get("width"), 59528)
    if page.get("landscape") == "NARROWLY":
        span = _integer(page.get("height"), span)
    margin = page.find("{*}margin")
    if margin is not None:
        span -= sum(_integer(margin.get(key)) for key in ("left", "right", "gutter"))
    columns = root.find(".//{*}colPr")
    if columns is not None:
        count = max(1, _integer(columns.get("colCount")))
        if count > 1:
            span = (span - _integer(columns.get("sameGap")) * (count - 1)) // count
    return span


def _units(text):
    return sum(2 if east_asian_width(c) in "FW" else 1 for c in text if not combining(c))


def _columns(rows, span):
    # Give short categories enough room while reserving width for long explanations.
    weights = [max(9, min(42, max(_units(c) for c in column) + 2)) for column in zip(*rows)]
    minimum = span // (len(weights) * 2)
    remaining = span - minimum * len(weights)
    total = sum(weights)
    result = [minimum + remaining * w // total for w in weights]
    result[-1] += span - sum(result)
    return result


def _register(parent, style):
    ident = max((_integer(x.get("id")) for x in parent), default=0) + 1
    check(ident < 65535, "editor_size", 413)
    style.set("id", str(ident))
    parent.append(style)
    parent.set("itemCnt", str(len(parent)))
    return str(ident)


def _border(shaded):
    style = et.Element(
        _HH + "borderFill", threeD="0", shadow="0", centerLine="NONE", breakCellSeparateLine="0"
    )
    for name in ("slash", "backSlash"):
        et.SubElement(style, _HH + name, type="NONE", Crooked="0", isCounter="0")
    for name in ("leftBorder", "rightBorder", "topBorder", "bottomBorder", "diagonal"):
        et.SubElement(style, _HH + name, type="SOLID", width="0.12 mm", color="#444444")
    if shaded:
        brush = et.SubElement(style, _HC + "fillBrush")
        et.SubElement(brush, _HC + "winBrush", faceColor="#E7EDF4", hatchColor="#000000", alpha="0")
    return style


class BodyTables:
    """One per section. All existing header entries and non-table paragraphs stay intact."""

    def __init__(self, header_root, section_root):
        self.width = _width(section_root)
        self._ids = {_integer(e.get("id")) for e in section_root.iter() if e.get("id")}
        self._next = 1
        self._borders = header_root.find(".//{*}borderFills") if header_root is not None else None
        self._paras = header_root.find(".//{*}paraProperties") if header_root is not None else None
        self._chars = header_root.find(".//{*}charProperties") if header_root is not None else None
        self.supported = (
            self.width > 0
            and self._borders is not None
            and self._paras is not None
            and self._paras.find("{*}paraPr") is not None
            and self._paras.find("{*}paraPr").find("{*}align") is not None
            and self._chars is not None
            and self._chars.find("{*}charPr") is not None
        )
        self._styles = {}
        self._cell_count = 0

    def _id(self):
        while self._next in self._ids:
            self._next += 1
        ident = self._next
        self._next += 1
        return str(ident)

    def _paragraph(self, alignment):
        if self._paras is None:
            raise ValueError("missing_template_structure")
        if alignment not in self._styles:
            prop = deepcopy(self._paras.find("{*}paraPr"))
            prop.find("{*}align").set("horizontal", alignment)
            for m in prop.iter("{*}margin"):
                for dim in m:
                    dim.set("value", "0")
            for spacing in prop.iter("{*}lineSpacing"):
                spacing.attrib.update({"type": "PERCENT", "value": "140"})
            for setting in prop.iter("{*}breakSetting"):
                setting.attrib.update(
                    {
                        "keepWithNext": "0",
                        "keepLines": "0",
                        "pageBreakBefore": "0",
                        "breakNonLatinWord": "BREAK_WORD",
                        "breakLatinWord": "BREAK_WORD",
                    }
                )
            for h in prop.iter("{*}heading"):
                h.attrib.update({"type": "NONE", "idRef": "0", "level": "0"})
            self._styles[alignment] = _register(self._paras, prop)
        return self._styles[alignment]

    def _init_styles(self, run):
        if self._styles:
            return
        if self._chars is None:
            raise ValueError("missing_template_structure")
        base = next(
            (c for c in self._chars if c.get("id") == run.get("charPrIDRef")), self._chars.find("{*}charPr")
        )
        self._size = min(1200, max(1000, _integer(base.get("height"), 1100)))
        for header in (False, True):
            self._styles["border", header] = _register(self._borders, _border(header))
            style = deepcopy(base)
            style.set("height", str(self._size))
            for b in style.findall("{*}bold") + style.findall("{*}italic"):
                style.remove(b)
            if header:
                offset = style.find("{*}offset")
                style.insert(
                    style.index(offset) + 1 if offset is not None else len(style), et.Element(_HH + "bold")
                )
            self._styles["char", header] = _register(self._chars, style)

    def insert(self, p, rows, alignments, *, cells=None, place_object=None):
        """Replace a dedicated variable-body paragraph, never an existing table or a control."""
        check(
            self.supported
            and p.tag == _HP + "p"
            and next(p.iterancestors(_HP + "tc"), None) is None
            and all(x.tag in (_HP + "run", _HP + "linesegarray") for x in p)
            and all(x.tag == _HP + "t" and not len(x) for r in p.findall(_HP + "run") for x in r),
            "editor_template_paragraph",
            422,
        )
        return self._insert(p, rows, alignments, cells, place_object, self.width, False)

    def nested(self, run, width, rows, cells, place_object):
        # Only the newly created empty paragraph inside our own cell.
        check(not len(run) and run.getparent().getparent().tag == _HP + "subList",
              "editor_agent_position", 422)
        return self._insert(run.getparent(), rows, ["LEFT"] * len(rows[0]), cells, place_object, width, True)

    def _insert(self, p, rows, alignments, cells, place_object, width, nested):
        run = p.find(_HP + "run")
        check(
            run is not None and rows and alignments and all(len(row) == len(alignments) for row in rows),
            "editor_template",
            422,
        )
        self._cell_count += len(rows) * len(alignments) + sum(
            1 for row in rows for value in row for _ in _BREAK.finditer(value)
        )
        check(self._cell_count <= _MAX_CELLS, "editor_size", 413)
        self._init_styles(run)
        widths = _columns(rows, width)
        check(not nested or min(widths) >= self._size * 4 // 3, "editor_agent_position", 422)
        pad = min(450, min(widths) // 8)
        margins = dict(left=str(pad), right=str(pad), top="220", bottom="220")
        p[:] = []
        p.set("paraPrIDRef", self._paragraph("LEFT"))
        holder = et.SubElement(p, _HP + "run", charPrIDRef=self._styles["char", False])
        table = et.SubElement(
            holder,
            _HP + "tbl",
            id=self._id(),
            zOrder="0",
            numberingType="NONE",
            textWrap="TOP_AND_BOTTOM",
            textFlow="BOTH_SIDES",
            lock="0",
            dropcapstyle="None",
            pageBreak="NONE" if nested else "CELL",
            repeatHeader="1",
            rowCnt=str(len(rows)),
            colCnt=str(len(widths)),
            cellSpacing="0",
            borderFillIDRef=self._styles["border", False],
            noAdjust="0",
        )
        size = et.SubElement(
            table, _HP + "sz", width=str(width), widthRelTo="ABSOLUTE", heightRelTo="ABSOLUTE", protect="0"
        )
        et.SubElement(
            table,
            _HP + "pos",
            # Keep the table in the text flow but allow cell pagination across pages.
            treatAsChar="1" if nested else "0",
            affectLSpacing="1" if nested else "0",
            flowWithText="1",
            allowOverlap="0",
            holdAnchorAndSO="0",
            vertRelTo="PARA",
            horzRelTo="PARA",
            vertAlign="TOP",
            horzAlign="LEFT",
            vertOffset="0",
            horzOffset="0",
        )
        et.SubElement(table, _HP + "outMargin", left="0", right="0", top="280", bottom="280")
        et.SubElement(table, _HP + "inMargin", **margins)
        heights = [0] * len(rows)
        spans = []
        for y, row in enumerate(rows):
            header = y == 0
            tr = et.SubElement(table, _HP + "tr")
            for x, value in enumerate(row):
                if cells is not None and (y, x) not in cells:
                    continue
                across, down, parts = (cells[y, x] if cells is not None else (1, 1, _BREAK.split(value)))
                span = sum(widths[x:x+across])
                cell = et.SubElement(
                    tr,
                    _HP + "tc",
                    name="",
                    header=str(int(header)),
                    hasMargin="0",
                    protect="0",
                    editable="0",
                    dirty="0",
                    borderFillIDRef=self._styles["border", header],
                )
                body = et.SubElement(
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
                alignment = "CENTER" if header else alignments[x]
                units = max(1, (span - pad * 2) * 2 // self._size)
                n = 0
                extra = 0
                for part in parts:
                    para = et.SubElement(
                        body,
                        _HP + "p",
                        id=self._id(),
                        paraPrIDRef=self._paragraph(alignment),
                        styleIDRef="0",
                        pageBreak="0",
                        columnBreak="0",
                        merged="0",
                    )
                    cell_run = et.SubElement(para, _HP + "run", charPrIDRef=self._styles["char", header])
                    if not isinstance(part, str):
                        check(callable(place_object), "editor_template", 422)
                        extra += place_object(cell_run, part, span - pad * 2)
                        continue
                    et.SubElement(cell_run, _HP + "t").text = part
                    n += max(1, (_units(part) + units - 1) // units)
                required = self._size * max(0, 14 * n - 4) // 10 + 440 + extra
                if down == 1:
                    heights[y] = max(heights[y], required)
                et.SubElement(cell, _HP + "cellAddr", colAddr=str(x), rowAddr=str(y))
                et.SubElement(cell, _HP + "cellSpan", colSpan=str(across), rowSpan=str(down))
                dims = et.SubElement(cell, _HP + "cellSz", width=str(span))
                spans.append((dims, y, down, required))
                et.SubElement(cell, _HP + "cellMargin", **margins)
        for _, y, down, required in spans:
            missing = required - sum(heights[y:y+down])
            if missing > 0:
                heights[y+down-1] += missing
        for dims, y, down, _ in spans:
            dims.set("height", str(sum(heights[y:y+down])))
        size.set("height", str(sum(heights)))
        return sum(heights) + 560
