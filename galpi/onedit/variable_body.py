"""Paragraph and table layout for editable HWPX template regions."""

from copy import deepcopy
from unicodedata import east_asian_width
import re

import lxml.etree as etree

from .body_tables import BodyTables, _register, parse_tables
from .policy import check

_HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"
# Numbered/lettered lists, parenthesized entries and Unicode bullets. Match
# explicit markers only, never infer a list from paragraph order or a date.
_MARKER = re.compile(
    r"^( *)(\d{1,3}[.)]|[가나다라마바사아자차카타파하A-Za-z][.)]|\((?:\d{1,3}|[가나다라마바사아자차카타파하A-Za-z])\)|[①-⑳㉮-㉻○□※•-]) +(?=\S)"
)
_WIDTHS = {" ": 0.5, ".": 0.28, "(": 0.34, ")": 0.34}


class VariableBody:
    """A table occupies one template position regardless of its source line count."""

    def __init__(self, section, header):
        self.section = section
        self.header = header
        self.root = None
        self.tables = None
        self.changed = False
        self.styles = {}

    def _load(self):
        if self.header and self.root is None:
            self.root = etree.fromstring(
                self.header, etree.XMLParser(resolve_entities=False, no_network=True)
            )
            check(not self.root.getroottree().docinfo.doctype, "editor_template", 422)
        return self.root

    def serialize(self):
        if self.changed:
            return etree.tostring(self.root, encoding="UTF-8", xml_declaration=True)
        return self.header

    def blocks(self, source, paragraphs, *, skip_empty=False):
        raw = source.splitlines()
        lines = [s for s in raw if s.strip()] if skip_empty else raw
        if not self.header or "|" not in source or len(lines) < 2:
            return lines, {}
        # Never split a cell, data field, drawing or protected control to make a table.
        if any(
            p.tag != _HP + "p"
            or p.getparent() is not self.section
            or any(x.tag != _HP + "t" or len(x) for r in p.findall(_HP + "run") for x in r)
            for p in paragraphs
        ):
            return lines, {}
        spans = parse_tables(raw)
        if not spans:
            return lines, {}
        if self.tables is None:
            self.tables = BodyTables(self._load(), self.section)
        if not self.tables.supported:
            return lines, {}
        blocks, grids = [], {}
        i = 0
        while i < len(raw):
            if i in spans:
                i, rows, alignments = spans[i]
                grids[len(blocks)] = rows, alignments
                blocks.append("")
            else:
                if not skip_empty or raw[i].strip():
                    blocks.append(raw[i])
                i += 1
        return blocks, grids

    @staticmethod
    def align_ending(lines, grids, rule):
        """Only space existing marks. Do not infer, insert or remove any words."""
        if not lines or rule.get("indent") != "outline" or rule.get("size") == "fixed":
            return
        mark = rule.get("endMark", "").strip()
        last = len(lines) - 1
        if mark and lines[last].strip() == mark and last:
            if last - 1 in grids:
                lines[last] = "  " + mark
            elif lines[last - 1].endswith((".", "!", "?", "。")):
                lines[last - 1] += "  " + mark
                lines.pop()
        elif mark and lines[last].endswith(mark):
            before = lines[last][: -len(mark)]
            if before and before[-1].isspace() and before.rstrip().endswith((".", "!", "?", "。")):
                lines[last] = before.rstrip() + "  " + mark

        # Align a final, explicitly labelled numbered list. A gap in the
        # numbering or intervening prose leaves the original paragraphs intact.
        label = rule.get("listLabel", "").strip()
        if not label:
            return
        start = len(lines) - 1
        numbered = re.compile(r"(?:%s\s+)?(?:[2-9]|[1-9]\d{1,2})\.\s+\S" % re.escape(label))
        while start > 0 and numbered.match(lines[start].lstrip()):
            start -= 1
        first = re.fullmatch(re.escape(label) + r"\s+(.+)", lines[start])
        if not first:
            return
        if start < len(lines) - 1:
            if not first[1].startswith("1. "):
                return
            tail = [re.sub("^" + re.escape(label) + r"\s+", "", line.lstrip()) for line in lines[start + 1 :]]
            if any(not row.startswith(f"{i}. ") for i, row in enumerate(tail, 2)):
                return
            columns = sum(2 if east_asian_width(c) in "FW" else 1 for c in label) + 2
            lines[start + 1 :] = [" " * columns + row for row in tail]
        lines[start] = label + "  " + first[1]

    def place(self, p, grid, rule):
        if grid:
            if self.tables is None:
                raise ValueError("missing_template_structure")
            self.tables.insert(p, *grid)
            self.changed = True
            return
        if rule.get("indent") != "outline" or p.getparent() is not self.section:
            return
        run = p.find("{*}run")
        text = run.find("{*}t") if run is not None else None
        if run is None or text is None or not text.text:
            return
        marker = _MARKER.match(text.text)
        if not marker or self._load() is None:
            return
        para_id, char_id = p.get("paraPrIDRef"), run.get("charPrIDRef")
        # Two spaces denote one level. Allow the extra Markdown list padding.
        level = min(len(marker[1]) // 2, 12)
        prefix = marker[0].lstrip()
        if len(prefix) > 16:
            return
        width = sum(_WIDTHS.get(c, 0.56 if c.isascii() else 1) for c in prefix)
        cache = (para_id, char_id, level, round(width, 2))
        if cache not in self.styles:
            self.styles[cache] = self._outline(para_id, char_id, level, width)
        if style := self.styles[cache]:
            p.set("paraPrIDRef", style)
            text.text = text.text.lstrip(" ")

    def _outline(self, para_id, char_id, level, width):
        if self.root is None:
            raise ValueError("missing_template_structure")
        paras = self.root.find(".//{*}paraProperties")
        if paras is None:
            return
        base = next((x for x in paras if x.get("id") == para_id), None)
        char = next((x for x in self.root.iter("{*}charPr") if x.get("id") == char_id), None)
        if base is None or char is None or base.find(".//{*}margin") is None:
            return
        size = int(char.get("height", "0"))
        if not 0 < size <= 10000:
            return
        style = deepcopy(base)
        for m in style.iter("{*}margin"):
            left, intent = m.find("{*}left"), m.find("{*}intent")
            if left is None or intent is None:
                return
            # The legacy fallback in a HwpUnitChar switch stores doubled units.
            scale = 2 if m.getparent().tag == _HP + "default" else 1
            left.set("value", str(int(left.get("value", "0")) + scale * size * level))
            intent.set("value", str(-round(scale * size * width)))
        self.changed = True
        return _register(paras, style)
