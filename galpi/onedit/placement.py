"""Opt-in placement of existing artwork in a new, already filled HWPX section."""

from itertools import islice
from math import isclose

from .footer_group import _number


def _size(obj, *, inline):
    sz, pos = obj.find("{*}sz"), obj.find("{*}pos")
    if (sz is None or pos is None or obj.get("lock", "0") != "0" or sz.get("protect", "0") != "0"
            or sz.get("widthRelTo") != "ABSOLUTE" or sz.get("heightRelTo") != "ABSOLUTE"
            or pos.get("treatAsChar") != inline or pos.get("allowOverlap", "0") != "0"
            or any(pos.get(k, "0") != "0" for k in ("vertOffset", "horzOffset"))):
        return 0, 0
    return _number(sz.get("width")), _number(sz.get("height"))


def _objects(paragraph, tag, *, allow_column=False):
    """A dedicated run with just the requested objects and empty text."""
    runs = paragraph.findall("{*}run")
    if (not runs or len(paragraph) != len(runs) + len(paragraph.findall("{*}linesegarray"))
            or any(paragraph.get(k, "0") != "0" for k in ("pageBreak", "columnBreak", "merged"))):
        return []
    if len(runs) > 1:
        ctrl = runs[0].find("{*}ctrl")
        if (not allow_column or len(runs) != 2 or len(runs[0]) != 1 or ctrl is None or len(ctrl) != 1
                or ctrl.find("{*}colPr[@colCount='1']") is None):
            return []
    run = runs[-1]
    objects = run.findall("{*}" + tag)
    if len(run) != len(objects) + sum(not len(t) and not t.text for t in run.findall("{*}t")):
        return []
    return objects


def _discard_lines(p):
    for cache in p.findall("{*}linesegarray"):
        p.remove(cache)


def _inline_picture(cell, sub, width, height):
    # A floating picture is not counted towards the row height. Let the
    # line measure the whole image, but only for a dedicated, unmerged cell.
    span = cell.find("{*}cellSpan")
    if (span is None or span.get("colSpan") != "1" or span.get("rowSpan") != "1"
            or len(sub) not in (1, 2) or sub.get("textDirection") != "HORIZONTAL"):
        return False
    if len(sub) == 2 and (len(sub[0].findall("{*}run")) != 1 or sub[0].find("{*}run/*") is not None):
        return False
    p = sub[-1]
    pictures = _objects(p, "pic")
    if len(pictures) != 1:
        return False
    pic = pictures[0]
    w, h = _size(pic, inline="0")
    # Full-bleed art can intentionally span a cell edge.
    if not (0 < w < width and 0 < height < h):
        return False
    pos = pic.find("{*}pos")
    rotation = pic.find("{*}rotationInfo")
    if (pos.get("flowWithText") != "1" or pos.get("vertRelTo") != "PARA"
            or pos.get("horzRelTo") not in ("PARA", "COLUMN") or pos.get("vertAlign") != "TOP"
            or pos.get("horzAlign") != "LEFT" or pic.get("textWrap") != "TOP_AND_BOTTOM"
            or (rotation is not None and rotation.get("angle") != "0")):
        return False
    pos.set("treatAsChar", "1")
    _discard_lines(p)
    return True


def _separate_strip(p, width):
    # A pair of inline tables in a single run can be laid out side by side
    # outside the parent cell. Separate only a final row of pictures.
    pair = _objects(p, "tbl")
    if len(pair) != 2:
        return False
    first, strip = pair
    left, right = (_size(table, inline="1")[0] for table in pair)
    if not (0 < right <= width < left + right) or strip.get("rowCnt") != "1":
        return False
    cells = strip.findall("{*}tr/{*}tc")
    if (not cells or len(strip.findall("{*}tr")) != 1 or strip.find(".//{*}ctrl") is not None
            or strip.find(".//{*}tbl") is not None):
        return False
    for cell in cells:
        paragraphs = cell.findall("{*}subList/{*}p")
        pics = _objects(paragraphs[0], "pic") if len(paragraphs) == 1 else []
        if (cell.get("protect", "0") != "0" or len(pics) != 1 or pics[0].get("lock", "0") != "0"
                or pics[0].find("{*}sz") is None or pics[0].find("{*}sz").get("protect", "0") != "0"):
            return False
    if first.find(".//{*}ctrl") is not None:
        return False
    run = strip.getparent()
    new = p.makeelement(p.tag, dict(p.attrib, id="2147483648"))
    target = run.makeelement(run.tag, run.attrib)
    target.append(strip)
    target.append(run.makeelement(run.tag[:-3] + "t"))
    new.append(target)
    p.addnext(new)
    _discard_lines(p)
    return True


def _restore_header(root):
    # A cell can carry an empty duplicate of the section's picture header.
    # Only ignore a redundant control, never a second section-level reset,
    # a parity-specific header or content hidden on the first page.
    headers = list(islice(root.iter("{*}header"), 3))
    if len(headers) != 2:
        return False
    art, empty = headers
    if (art is not root.find("{*}p/{*}run/{*}ctrl/{*}header")
            or not art.get("id") or art.attrib != empty.attrib or art.get("applyPageType") != "BOTH"
            or root.find("{*}p/{*}run/{*}secPr/{*}visibility[@hideFirstHeader='0']") is None
            or root.find(".//{*}pageHiding") is not None
            or any(v.get("hideFirstHeader", "0") != "0" for v in root.iter("{*}visibility"))):
        return False
    for header in headers:
        sub = header.find("{*}subList")
        if (len(header) != 1 or sub is None or len(sub) != 1 or sub.find("{*}p") is None
                or sub.get("textDirection") != "HORIZONTAL"
                or any(sub.get(k, "0") != "0" for k in ("linkListIDRef", "linkListNextIDRef", "hasTextRef", "hasNumRef"))):
            return False
    pics = _objects(art[0][0], "pic")
    ctrl = empty.getparent()
    cell = next(empty.iterancestors("{*}tc"), None)
    table = next(empty.iterancestors("{*}tbl"), None)
    if (len(pics) != 1 or not _size(pics[0], inline="1")[0] or len(ctrl) != 1
            or pics[0].find("{*}img[@binaryItemIDRef]") is None
            or cell is None or cell.get("protect", "0") != "0"
            or table is None or not _size(table, inline="1")[0]
            or next(cell.iterancestors("{*}tc"), None) is not None
            or empty not in cell.findall("{*}subList/{*}p/{*}run/{*}ctrl/{*}header")):
        return False
    blank = empty[0][0]
    runs = blank.findall("{*}run")
    if (len(runs) != 1 or len(runs[0]) or len(blank) != 1 + len(blank.findall("{*}linesegarray"))
            or any(blank.get(k, "0") != "0" for k in ("pageBreak", "columnBreak", "merged"))):
        return False
    ctrl.getparent().remove(ctrl)
    return True


def _fit_width(table, cell, sub, width):
    # Shrink the display box only for a dedicated cell with an inline image
    # larger than the entire cell. Margin-only overlap can be intentional.
    span = cell.find("{*}cellSpan")
    if (not width or span is None or span.get("colSpan") != "1" or span.get("rowSpan") != "1"
            or len(sub) != 1 or sub.get("textDirection") != "HORIZONTAL" or sub.find("{*}p") is None):
        return False
    p = sub[0]
    pictures = _objects(p, "pic", allow_column=True)
    if len(pictures) != 1 or pictures[0].get("groupLevel", "0") != "0":
        return False
    pic = pictures[0]
    w, h = _size(pic, inline="1")
    if w <= width or not h:
        return False
    if pic.find("{*}img[@binaryItemIDRef]") is None:
        return False
    custom = cell.get("hasMargin") == "1"
    margin = cell.find("{*}cellMargin") if custom else table.find("{*}inMargin")
    if custom and margin is None:
        return False
    inner = width
    for node in (margin, pic.find("{*}outMargin")):
        if node is not None:
            inner -= _number(node.get("left")) + _number(node.get("right"))
    segment = p.find("{*}linesegarray/{*}lineseg")
    if segment is not None:
        # Rounding in the cached line may narrow it slightly. Do not
        # trust a stale line or non-trivial indentation to resize artwork.
        line = _number(segment.get("horzsize"))
        if abs(line - inner) > 4:
            return False
        inner = min(inner, line)
    if inner <= 0 or (h * inner // w) < 1:
        return False
    for tag, keys in (("rotationInfo", ("angle",)), ("flip", ("horizontal", "vertical"))):
        node = pic.find("{*}" + tag)
        if node is not None and any(node.get(k, "0") != "0" for k in keys):
            return False
    # HWPX has two display sizes and may also store a drawing transform.
    # Do not change the embedded file, cropping, origin or translation.
    sz, current = pic.find("{*}sz"), pic.find("{*}curSz")
    if current is not None and any(current.get(k) != sz.get(k) for k in ("width", "height")):
        return False
    render = pic.find("{*}renderingInfo")
    height = (h * inner + w // 2) // w
    if render is not None:
        original = pic.find("{*}orgSz")
        scales = render.findall("{*}scaMatrix")
        if (len(scales) != 1 or original is None or current is None
                or any(n.get(k) != "0" for n in render for k in ("e2", "e4"))
                or any(n.get(k) != "1" for n in render if n is not scales[0] for k in ("e1", "e5"))):
            return False
        ow, oh = _number(original.get("width")), _number(original.get("height"))
        if not ow or not oh:
            return False
        try:
            if not (isclose(float(scales[0].get("e1", "")), w / ow, abs_tol=1e-6)
                    and isclose(float(scales[0].get("e5", "")), h / oh, abs_tol=1e-6)):
                return False
        except ValueError:
            return False
        scales[0].set("e1", f"{inner / ow:.9f}")
        scales[0].set("e5", f"{height / oh:.9f}")
    for node in (sz, current):
        if node is not None:
            node.set("width", str(inner))
            node.set("height", str(height))
    _discard_lines(p)
    return True


def fit(root) -> dict[str, int]:
    """Adjust simple picture and table placement after resolving input IDs.

    No rendering, binary decoding, pixel resizing, page settings or style
    changes. Counts are structural changes, not a guarantee of visible fit.
    The added paragraph is confined to a trailing, non-editable picture strip.
    """
    pictures = tables = scaled = 0
    headers = int(_restore_header(root))
    for table in root.iterfind("{*}p/{*}run/{*}tbl"):
        if not _size(table, inline="1")[0]:
            continue
        anchor = table.getparent().getparent()
        end = (anchor.getnext() is None and table.get("rowCnt") == table.get("colCnt") == "1"
               and _objects(anchor, "tbl") == [table] and len(table.findall("{*}tr/{*}tc")) == 1)
        for cell in table.iterfind("{*}tr/{*}tc"):
            size, sub = cell.find("{*}cellSz"), cell.find("{*}subList")
            if cell.get("protect", "0") != "0" or size is None or sub is None or not len(sub):
                continue
            w, h = _number(size.get("width")), _number(size.get("height"))
            if _inline_picture(cell, sub, w, h):
                pictures += 1
            elif _fit_width(table, cell, sub, w):
                scaled += 1
            elif end and sub.get("textDirection") == "HORIZONTAL" and _separate_strip(sub[-1], w):
                tables += 1
    counts = dict(pictures=pictures + scaled + headers, tables=tables)
    if headers:
        counts["headerPictures"] = headers
    if scaled:
        counts["scaledPictures"] = scaled
    return counts
