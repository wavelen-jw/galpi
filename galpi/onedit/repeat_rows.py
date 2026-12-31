"""Opt-in repetition of a native table's data rows. No document-specific labels."""
from copy import deepcopy
import re
import unicodedata

import lxml.etree as etree

from .body_tables import parse_tables
from .policy import check


_BREAK = re.compile(r"<br\s*/?>", re.I)
_ORDINAL = re.compile(r"^[①-⑳㉑-㉟㊱-㊿]\s*")


def _numbered(value, index):
    # Unicode has circled numbers up to 50, in three separate blocks.
    for start, end, first in ((1, 20, "①"), (21, 35, "㉑"), (36, 50, "㊱")):
        if index <= end:
            prefix = chr(ord(first) + index - start)
            break
    else:
        prefix = f"({index})"
    return (prefix + " " + _ORDINAL.sub("", value.lstrip())).rstrip()


def _name(text):
    return "".join(unicodedata.normalize("NFC", text).split())


def _headers(names):
    names = [_name(t) for t in names]
    return names if all(names) and len(set(names)) == len(names) else []


def describe(root, positions):
    """Only expose complete rectangular tables. Cell 2,1 owns the binding."""
    by_paragraph = dict(positions)
    for table in root.iter("{*}tbl"):
        rows = table.findall("{*}tr")
        if len(rows) < 2 or table.get("rowCnt") != str(len(rows)):
            continue
        width = len(rows[0].findall("{*}tc"))
        if (not 1 <= width <= 32 or table.get("colCnt") != str(width)
                or table.find("{*}sz") is None or table.find("{*}pos") is None
                or table.find("{*}cellzoneList/{*}cellzone") is not None
                or any(t.get("lock", "0") != "0" for t in table.iterancestors("{*}tbl"))
                or table.get("lock", "0") != "0"):
            continue
        members = []
        names = []
        anchor = None
        for y, row in enumerate(rows):
            cells = row.findall("{*}tc")
            if len(cells) != width:
                break
            for x, cell in enumerate(cells):
                addr, span, sub = (cell.find("{*}" + tag) for tag in ("cellAddr", "cellSpan", "subList"))
                if (addr is None or span is None or sub is None or not len(sub)
                        or addr.get("colAddr") != str(x) or addr.get("rowAddr") != str(y)
                        or span.get("rowSpan") != "1" or span.get("colSpan") != "1"
                        or cell.find("{*}cellSz") is None or cell.get("protect", "0") != "0"
                        or (y and cell.get("header") == "1") or cell.get("name")
                        or any(p not in by_paragraph or p.find(".//{*}ctrl") is not None for p in sub)):
                    break
                if y == 0:
                    names.append("".join(by_paragraph[p]["sample"] for p in sub).strip())
                    if sum(by_paragraph[p]["length"] for p in sub) > 100:
                        break
                if (y, x) == (1, 0):
                    anchor = by_paragraph[sub[0]]
                members.extend(by_paragraph[p]["id"] for p in sub)
            else:
                continue
            break
        else:
            if anchor is not None and _headers(names):
                anchor["repeatTable"] = dict(headers=names, rows=len(rows)-1, members=members)


def data_paragraphs(positions, properties, *, headers=None):
    """Rows replaced by a binding must never travel as fixed text in a shared copy."""
    result = set()
    for p, item in positions:
        pid = item["id"]
        if properties.get(pid, {}).get("tableRows") != "repeat":
            continue
        check("repeatTable" in item, "editor_table_rows", 422)
        if headers is not None:
            names = item["repeatTable"]["headers"]
            # The same source table may be used more than once. It must still
            # occur just once in the answer, so that matching is unambiguous.
            headers.setdefault(frozenset(_headers(names)), (pid, names))
        table = next(p.iterancestors("{*}tbl"))
        for row in table.findall("{*}tr")[1:]:
            result.update(row.iter("{*}p"))
    return result


def validate(items, slots, properties):
    available = {i["id"]: i["repeatTable"] for i in items if "repeatTable" in i}
    for pid, rule in properties.items():
        if "tableRows" not in rule and "rowNumber" not in rule:
            continue
        check(rule in ({"tableRows": "repeat"}, {"tableRows": "repeat", "rowNumber": "circled"})
              and slots.get(pid) == "전체" and pid in available
              and slots.keys() & set(available[pid]["members"]) == {pid}, "editor_table_rows", 422)


def _fill_cell(cell, value, index, color_runs, key):
    cell.find("{*}cellAddr").set("rowAddr", str(index))
    sub = cell.find("{*}subList")
    # The first source row supplies one style per paragraph. Repeat the last
    # style for any further lines, without cloning fields or sample text.
    styles = [(dict(p.attrib), dict(p.find("{*}run").attrib)) for p in sub]
    sub[:] = []
    ns = cell.tag[:-2]
    parts = _BREAK.split(value)
    check(len(parts) <= 500, "editor_size", 413)
    for j, part in enumerate(parts):
        pstyle, style = styles[min(j, len(styles)-1)]
        p = etree.SubElement(sub, ns+"p", dict(pstyle, id="2147483648", pageBreak="0", columnBreak="0"))
        run = etree.SubElement(p, ns+"run", style)
        etree.SubElement(run, ns+"t").text = part.strip()
        if color_runs is not None and part.strip():
            from .footer_group import bullet_prefix
            color_runs.append((run,key,bool(bullet_prefix(part.strip()))))


def _height(row):
    return max(int(tc.find("{*}cellSz").get("height", "0")) for tc in row.findall("{*}tc"))


def fill(paragraph, meta, tables, remaining, *, numbered, color_runs=None):
    names = _headers(meta["headers"])
    matches = [(rows, cols) for _, rows, _ in tables.values()
               if (cols := _headers(rows[0])) and set(cols) == set(names)]
    check(len(matches) == 1 and len(matches[0][0]) >= 2, "editor_table_headers", 422)
    rows, cols = matches[0]
    order = [cols.index(k) for k in names]
    # Bound the number of new XML nodes too, including empty cells and line breaks.
    remaining[0] -= sum(len(v) + 32 * (1 + len(_BREAK.findall(v))) for row in rows for v in row)
    check(remaining[0] >= 0, "editor_size", 413)
    # Only discard complete copies of the source header before the first item.
    start = 1
    if numbered:
        while start < len(rows) and _headers(rows[start]) == cols:
            start += 1
    data = rows[start:]
    check(data, "editor_table_headers", 422)
    table = next(paragraph.iterancestors("{*}tbl"))
    header, prototype, *others = table.findall("{*}tr")
    # Bounded work even when the source contains unusually large style records.
    check(len(etree.tostring(prototype)) * len(data) <= 32*1024**2, "editor_size", 413)
    for old in others:
        table.remove(old)
    height = _height(header) + _height(prototype) * len(data)
    for i, values in enumerate(data, 1):
        row = deepcopy(prototype)
        for cell, col in zip(row.findall("{*}tc"), order, strict=True):
            value = values[col]
            if numbered and col == order[0]:
                value = _numbered(value, i)
            _fill_cell(cell, value, i, color_runs, cols[col])
        prototype.addprevious(row)
    table.remove(prototype)
    table.set("rowCnt", str(len(data) + 1))
    table.set("repeatHeader", "1")
    for cell in header.findall("{*}tc"):
        cell.set("header", "1")
    table.find("{*}sz").set("height", str(height))
    for parent in table.iterancestors("{*}p"):
        for cached in parent.findall("{*}linesegarray"):
            parent.remove(cached)


def exclude_bound_tables(value, repeated):
    """Keep other tables and the surrounding narrative in a separate body slot."""
    lines = value.splitlines()
    for start, (end, rows, _) in reversed(parse_tables(lines).items()):
        if frozenset(_headers(rows[0])) in repeated:
            del lines[start:end]
    return "\n".join(lines).strip()


def apply(positions, section, slots, properties, values, remaining, used, *, color_runs=None):
    repeated = set()
    selected = {k: v for k, v in properties.items()
                if k.startswith(f"P{section}_") and ("tableRows" in v or "rowNumber" in v)}
    if not selected:
        return repeated
    validate([info for _, info in positions], slots, selected)
    tables = parse_tables(values.get("전체", "").splitlines())
    for p, info in positions:
        if info["id"] in selected:
            meta = info["repeatTable"]
            fill(p, meta, tables, remaining, color_runs=color_runs, numbered=selected[info["id"]].get("rowNumber") == "circled")
            repeated.add(frozenset(_headers(meta["headers"])))
            used[info["location"].rsplit(" · ", 1)[0]] = True
    return repeated
