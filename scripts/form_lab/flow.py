"""Explicit lab option. Reanchor simple floating tables before filling the working copy."""
from io import BytesIO
from zipfile import ZipFile

from lxml import etree
from galpi.onedit import share_form, template_fill


def _reflow(root, cleared=None):
    changed=0
    for p in root.findall("{*}p"):
        tables=p.findall("{*}run/{*}tbl")
        if not tables:
            continue
        table=tables[0]
        if cleared is not None:
            # Automatic fitting may only move a completely cleared text box.
            if (not any(x in cleared for x in table.iter("{*}p"))
                    or any((x.text or "").strip() for x in table.iter("{*}t"))
                    or any(etree.QName(x).localname != "t" for x in table.findall(".//{*}run/*"))):
                continue
        pos=table.find("{*}pos")
        size=table.find("{*}sz")
        if (size is None or pos is None or size.get("protect","0")!="0" or table.get("lock","0")!="0"
                or pos.get("treatAsChar")!="0" or pos.get("vertRelTo")!="PARA"
                or pos.get("horzRelTo")!="PARA" or pos.get("horzOffset")!="0"
                or pos.get("vertAlign")!="TOP" or pos.get("holdAnchorAndSO","0")!="0"
                or any(c.get("protect","0")!="0" for c in table.iter("{*}tc"))
                or any(etree.QName(c).localname not in ("t","secPr","ctrl","tbl") for c in p.findall("{*}run/*"))):
            continue
        # Only a displaced standalone table or a foreground strip on top of
        # an inline table. Keep the table, its content and all paragraph ids.
        if len(tables)==1:
            if table.get("textWrap")!="TOP_AND_BOTTOM" or pos.get("vertOffset","0")=="0":
                continue
        elif not (len(tables)==2 and table.get("textWrap")=="IN_FRONT_OF_TEXT"
                  and tables[1].find("{*}pos[@treatAsChar='1']") is not None):
            continue
        table.set("textWrap","TOP_AND_BOTTOM")
        pos.attrib.update(dict(treatAsChar="1",flowWithText="1",allowOverlap="0",vertOffset="0"))
        for cache in p.findall("{*}linesegarray"):
            p.remove(cache)
        changed+=1
    return changed


def reflow(raw):
    with ZipFile(BytesIO(raw)) as src:
        entries=list(template_fill.checked_entries(src))
        root=share_form._xml(src.read("Contents/section0.xml"))
        count=_reflow(root)
        if not count:
            return raw,0
        out=BytesIO()
        with ZipFile(out,"w") as dst:
            for entry in entries:
                data=(etree.tostring(root,encoding="UTF-8",xml_declaration=True)
                      if entry.filename=="Contents/section0.xml" else src.read(entry))
                dst.writestr(entry.filename,data,compress_type=entry.compress_type)
        return out.getvalue(),count


def group_artwork(root, header, mapped, emptied, links):
    """Lab-only. Work on populated paragraphs, before serializing the copy."""
    from copy import deepcopy
    from galpi.onedit.footer_group import _inline, _number

    doc = share_form._xml(header)
    styles = doc.find(".//{*}paraProperties")
    if styles is None:
        return
    props = {x.get("id"): x for x in styles.findall("{*}paraPr")}
    highest = max(map(_number, props), default=0)
    changed = {}
    heights = {x.get("id"): _number(x.get("height")) for x in doc.iter("{*}charPr")}

    def revise(p, kind, attr, value):
        key = p.get("paraPrIDRef")
        style = props.get(key)
        if style is None or style.find("{*}"+kind) is None:
            return
        if (key, kind) not in changed:
            uid = highest + len(changed) + 1
            if uid >= 65535:
                return
            clone = deepcopy(style)
            clone.set("id",str(uid))
            clone.find("{*}"+kind).set(attr,value)
            styles.append(clone)
            changed[key,kind] = str(uid)
        p.set("paraPrIDRef",changed[key,kind])

    def simple(p):
        style = props.get(p.get("paraPrIDRef"))
        return (p.get("pageBreak","0") == p.get("columnBreak","0") == p.get("merged","0") == "0"
                and style is not None and style.find("{*}breakSetting[@pageBreakBefore='1']") is None
                and style.find("{*}heading[@type='NONE']") is not None)

    # Preserve field controls. Only remove explicitly emptied plain paragraphs
    # strictly inside a matched, non-nested click field.
    cleared = set(emptied)
    pending = []
    active = None
    drop = []
    for p in root.findall("{*}p"):
        markers = list(p.iter("{*}fieldBegin","{*}fieldEnd"))
        if markers:
            if len(markers)!=1 or markers[0] not in p.findall("{*}run/{*}ctrl/*"):
                return
            marker = markers[0]
            if marker.tag.endswith("fieldBegin"):
                if active or not marker.get("id"):
                    return
                active = marker
            else:
                if active is None or marker.get("beginIDRef") != active.get("id"):
                    return
                if active.get("type") == "CLICK_HERE":
                    drop.extend(x for x in pending if x in cleared)
                active = None
            pending.clear()
            continue
        if not simple(p):
            pending.clear()
            continue
        if (p.getprevious() is not None and all(etree.QName(x).localname in ("run","linesegarray") for x in p)
                and all(etree.QName(x).localname=="t" and not len(x) and not (x.text or "").strip()
                        for x in p.findall("{*}run/*"))):
            if p in mapped and p not in cleared:
                pending.clear()
            else:
                pending.append(p)
            continue
        if active is None and len(pending)>1 and p.find("{*}run/{*}pic/{*}pos[@treatAsChar='1']") is not None:
            drop.extend(pending[1:])
        pending.clear()
    if active is not None:
        return
    for p in drop:
        root.remove(p)

    # A short inline table and its following strip can also occur before an appendix.
    for first in root.findall("{*}p"):
        last = first.getnext()
        if last is None or last.tag != first.tag or not simple(first) or not simple(last):
            continue
        art = _inline(last)
        if art is None or art.find(".//{*}pic") is None or any((t.text or "").strip() for t in art.iter("{*}t")):
            continue
        table = _inline(first)
        if table is None or table.find(".//{*}pic") is not None:
            continue
        if any(_number(t.find("{*}sz").get("height")) not in range(1,10001)
               or t.find("{*}sz").get("protect")=="1" or t.find(".//{*}tc[@protect='1']") is not None
               for t in (table,art)):
            continue
        cells = [p for p in table.iter("{*}p") if p in mapped and p not in cleared]
        if not cells:
            continue
        if first not in links:
            revise(first,"breakSetting","keepWithNext","1")
        for p in cells:
            style = props.get(p.get("paraPrIDRef"))
            if style is None or style.find("{*}align[@horizontal='RIGHT']") is None:
                continue
            cell = next(p.iterancestors("{*}tc"),None)
            if cell is None or cell.find("{*}cellSz") is None:
                continue
            width = _number(cell.find("{*}cellSz").get("width"))
            # Conservative estimate for mixed text. Leave short values and
            # unknown fonts alone. The renderer checks actual line bounds.
            length = sum(len((t.text or "").strip()) * heights.get(t.getparent().get("charPrIDRef"),0)
                         for t in p.findall("{*}run/{*}t"))
            if width and length > 2 * width:
                revise(p,"align","horizontal","LEFT")
    if changed:
        styles.set("itemCnt",str(len(styles.findall("{*}paraPr"))))
        return etree.tostring(doc,encoding="UTF-8",xml_declaration=True)


def trim_cleared_breaks(root, emptied):
    """Compact only explicitly cleared text, never across an open field."""
    if len(root) < 2 or not emptied:
        return
    cleared = set(emptied)
    pending = []
    remove = []
    for p in root:
        # The ordinary cleanup stops before the last form control. Only
        # proceed if every field opens and closes within the same block.
        stack = []
        for marker in p.iter("{*}fieldBegin", "{*}fieldEnd"):
            if marker.tag.endswith("fieldBegin"):
                if not marker.get("id"):
                    return
                stack.append(marker.get("id"))
            elif not stack or stack.pop() != marker.get("beginIDRef"):
                return
        if stack:
            return
        if p.get("pageBreak") == "1":
            remove.extend(pending[1:])
            pending.clear()
        if (p.get("columnBreak") != "1" and p.get("merged") != "1"
                and all(isinstance(x.tag, str) and etree.QName(x).localname in
                        {"p", "run", "t", "linesegarray", "lineseg"} and not (x.text or "").strip()
                        for x in p.iter())):
            if p in cleared:
                pending.append(p)
        else:
            pending.clear()
    if pending and pending[0].get("pageBreak") == "1" and len(pending) < len(root):
        remove.extend(pending)
    for p in remove:
        root.remove(p)


def fit_heading(root, header, mapped, slots):
    """Reserve wrapped lines only for the mapped title in a simple table row."""
    from galpi.onedit.footer_group import _number
    from galpi.onedit.placement import _discard_lines
    from galpi.onedit.press_layout import _minimum

    targets = [k for k, value in slots.items() if value == "제목"]
    if len(targets) != 1:
        return
    for index, p in enumerate(root.iter("{*}p")):
        if p not in mapped or f"P0_{index}" != targets[0]:
            continue
        cell = next(p.iterancestors("{*}tc"), None)
        table = next(p.iterancestors("{*}tbl"), None)
        if cell is None or table is None or table.get("lock", "0") != "0":
            return
        size = table.find("{*}sz")
        pos = table.find("{*}pos")
        if (size is None or size.get("protect", "0") != "0" or pos is None
                or p.getparent().get("textDirection", "HORIZONTAL") != "HORIZONTAL"
                or any(len(t) for t in p.iter("{*}t"))):
            return
        row = cell.getparent().findall("{*}tc")
        if any(c.get("protect") == "1" or c.find("{*}cellSpan[@rowSpan='1']") is None for c in row):
            return
        sizes = [c.find("{*}cellSz") for c in row]
        if not sizes or any(s is None for s in sizes):
            return
        old = _number(sizes[0].get("height"))
        total = _number(size.get("height"))
        if not 0 < old <= total or any(_number(s.get("height")) != old for s in sizes):
            return
        doc = share_form._xml(header)
        styles = {x.get("id"): x for x in doc.iter("{*}paraPr")}
        fonts = {x.get("id"): _number(x.get("height")) for x in doc.iter("{*}charPr")}
        needed = _minimum((table, cell, [p]), styles, fonts, wrap=True)
        frame = next(p.iterancestors("{*}drawText"), None)
        if frame is not None and needed > old:
            if needed > 30000 or total + needed - old >= 2**31 or not _flow_boxes(root, table, frame):
                return "fixed"
        if pos.get("treatAsChar") != "1":
            return
        if not old < needed <= 30000 or total + needed - old >= 2**31:
            return
        for s in sizes:
            s.set("height", str(needed))
        size.set("height", str(total + needed - old))
        _discard_lines(table.getparent().getparent())
        return "flow" if frame is not None else None


def fit_empty_rows(root, cleared):
    """Cap an oversized, cleared writing area at one printable page."""
    from galpi.onedit.footer_group import _number
    from galpi.onedit.placement import _discard_lines

    pages = list(root.iter("{*}pagePr"))
    if len(pages) != 1 or pages[0].get("landscape") != "WIDELY":
        return
    margin = pages[0].find("{*}margin")
    height = _number(pages[0].get("height"))
    if margin is None:
        return
    limit = height - sum(_number(margin.get(k)) for k in ("top","bottom","header","footer"))
    if not height // 2 < limit < height:
        return
    for table in root.findall("{*}p/{*}run/{*}tbl"):
        if (table.get("pageBreak") != "CELL" or table.get("lock","0") != "0"
                or table.find("{*}sz[@protect='0']") is None):
            continue
        for row in table.findall("{*}tr"):
            cells = row.findall("{*}tc")
            sizes = row.findall("{*}tc/{*}cellSz")
            if (not sizes or len(sizes) != len(cells)
                    or len({s.get("height") for s in sizes}) != 1
                    or _number(sizes[0].get("height")) <= height
                    or any(c.find("{*}cellSpan[@rowSpan='1']") is None for c in cells)
                    or any(c.get("protect","0") != "0" for c in row.iter("{*}tc"))
                    or any(etree.QName(x).localname not in ("t","tbl") for x in row.findall(".//{*}run/*"))):
                continue
            areas = [c for c in cells if any(p in cleared for p in c.iter("{*}p"))
                     and not any((t.text or "").strip() for t in c.iter("{*}t"))]
            if (not areas
                    or any(len(list(c.iter("{*}p"))) > 4 or len("".join(c.itertext()).strip()) > 32
                           for c in cells if c not in areas)
                    or sum(_number(s.get("height")) for s in row.findall(".//{*}tbl/{*}sz")) > limit // 2):
                continue
            for c in areas:
                for content in c.findall("{*}subList"):
                    template_fill.compact_cleared(content, cleared)
            for s in sizes:
                s.set("height", str(limit))
            _discard_lines(table.getparent().getparent())


def _flow_boxes(root, table, frame):
    """Unwrap a stack of plain text frames only when it is the entire layout."""
    from galpi.onedit.footer_group import _number
    from galpi.onedit.placement import _discard_lines

    anchors = root.findall("{*}p")
    if not anchors or any(p.find("{*}run/{*}pic/{*}pos[@treatAsChar='1']") is None
                          or any((t.text or "").strip() for t in p.iter("{*}t"))
                          or any(etree.QName(x).localname not in ("pic","t") for x in p.findall("{*}run/*"))
                          for p in anchors[1:]):
        return False
    anchor = anchors[0]
    boxes = anchor.findall("{*}run/{*}rect")
    if (not boxes or boxes[0] is not frame.getparent()
            or any((t.text or "").strip() for t in anchor.findall("{*}run/{*}t"))
            or any(etree.QName(x).localname not in ("secPr","ctrl","rect","t")
                   for x in anchor.findall("{*}run/*"))
            or list(anchor.iter("{*}tbl")) != [table]):
        return False
    left = None
    bottom = 0
    paragraphs = []
    for i, box in enumerate(boxes):
        pos = box.find("{*}pos")
        size = box.find("{*}sz")
        content = box.find("{*}drawText/{*}subList")
        if (pos is None or size is None or content is None or box.get("lock","0") != "0"
                or box.get("href") or box.get("groupLevel","0") != "0"
                or box.get("textWrap") != "IN_FRONT_OF_TEXT" or size.get("protect","0") != "0"
                or box.find("{*}lineShape[@style='NONE']") is None
                or box.find("{*}rotationInfo[@angle='0']") is None
                or box.find("{*}flip[@horizontal='0'][@vertical='0']") is None
                or any(etree.QName(b).localname != "winBrush" or b.get("faceColor") not in ("#FFFFFF","none")
                       for b in box.findall("{*}fillBrush/*"))
                or pos.get("vertRelTo") != "PAPER" or pos.get("horzRelTo") != "PAPER"
                or pos.get("vertAlign") != "TOP" or pos.get("horzAlign") != "LEFT"
                or content.get("textDirection") != "HORIZONTAL"
                or content.get("linkListNextIDRef","0") != "0"
                or content.get("linkListIDRef","0") != "0"
                or any(etree.QName(c).localname not in ("tbl","t") for c in content.findall(".//{*}run/*"))):
            return False
        alignment = (pos.get("horzOffset"), size.get("width"))
        top = _number(pos.get("vertOffset"))
        if i and (alignment != left or top < bottom):
            return False
        left, bottom = alignment, top + _number(size.get("height"))
        if i:
            paragraphs.extend(content.findall("{*}p"))
        elif (table not in content.findall("{*}p/{*}run/{*}tbl")
              or any((t.text or "").strip() for t in content.findall("{*}p/{*}run/{*}t"))):
            return False

    pos = table.find("{*}pos")
    pos.attrib.update(dict(treatAsChar="1", flowWithText="1", allowOverlap="0", vertOffset="0", horzOffset="0"))
    table.set("textWrap","TOP_AND_BOTTOM")
    boxes[0].getparent().replace(boxes[0],table)
    for box in boxes[1:]:
        box.getparent().remove(box)
    _discard_lines(anchor)
    for p in reversed(paragraphs):
        _discard_lines(p)
        anchor.addnext(p)
    return True
