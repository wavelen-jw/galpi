"""Keep a short, mapped closing table with an adjacent strip of artwork."""
from lxml import etree


def _number(value):
    return int(value) if value and value.isascii() and value.isdigit() and len(value) <= 10 else 0


def _inline(p):
    runs = p.findall("{*}run")
    if len(runs) != 1 or p.get("pageBreak") == "1" or p.get("columnBreak") == "1":
        return None
    tables = runs[0].findall("{*}tbl")
    if len(tables) != 1 or any(x is not tables[0] and (not x.tag.endswith("}t") or x.text or len(x))
                               for x in runs[0]):
        return None
    t = tables[0]
    pos, sz = t.find("{*}pos"), t.find("{*}sz")
    if (pos is None or pos.get("treatAsChar") != "1" or t.get("lock") == "1" or
            sz is None or sz.get("widthRelTo") != "ABSOLUTE" or sz.get("heightRelTo") != "ABSOLUTE"
            or t.find(".//{*}tbl") is not None or t.find(".//{*}ctrl") is not None):
        return None
    return t


def _border(header, paragraphs):
    doc = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True))
    if doc.getroottree().docinfo.doctype:
        return None
    styles = {p.get("paraPrIDRef") for p in paragraphs}
    for prop in doc.iter("{*}paraPr"):
        br = prop.find("{*}breakSetting")
        if prop.get("id") in styles and br is not None and br.get("pageBreakBefore") == "1":
            return None
    for fill in doc.iter("{*}borderFill"):
        if fill.find("{*}fillBrush") is None and all(
                fill.find(f"{{*}}{side}Border") is not None and
                fill.find(f"{{*}}{side}Border").get("type") == "NONE"
                for side in ("left", "right", "top", "bottom")):
            return fill.get("id")


def group(root, mapped, header):
    paragraphs = root.findall("{*}p")
    if len(paragraphs) < 2 or not header or not etree.QName(root).namespace:
        return
    first, last = paragraphs[-2:]
    if first.getnext() is not last:
        return
    info, art = _inline(first), _inline(last)
    if info is None or art is None or not any(p in mapped for p in info.iter("{*}p")):
        return
    if (art.find(".//{*}pic") is None or info.find(".//{*}pic") is not None or
            any((x.text or "").strip() for x in art.iter("{*}t")) or
            any(len("".join(x.text or "" for x in c.iter("{*}t"))) > 80 for c in info.iter("{*}tc"))):
        return
    page = root.find(".//{*}pagePr")
    if page is None or page.find("{*}margin") is None:
        return
    margin = page.find("{*}margin")
    available = _number(page.get("height")) - sum(_number(margin.get(k)) for k in ("top","bottom","header","footer"))
    width = height = 0
    for table in (info, art):
        size, outside = table.find("{*}sz"), table.find("{*}outMargin")
        if outside is None or not _number(size.get("height")) or not _number(size.get("width")):
            return
        width = max(width, _number(size.get("width")) + _number(outside.get("left")) + _number(outside.get("right")))
        height += _number(size.get("height")) + _number(outside.get("top")) + _number(outside.get("bottom"))
    # Never make a large part of a document indivisible.
    if height > available // 4:
        return
    border = _border(header, (first,last))
    if not border:
        return
    ns = etree.QName(first).namespace
    def child(node, tag, **attrs):
        return etree.SubElement(node, f"{{{ns}}}{tag}", attrs)

    # Onedit 2.1.14 can split consecutive inline tables despite keepWithNext.
    # Place the original editable paragraphs in one non-splitting cell.
    anchor = etree.Element(first.tag, dict(first.attrib, id="2147483648"))
    run = child(anchor, "run", charPrIDRef=first.find("{*}run").get("charPrIDRef","0"))
    ids = {x.get("id") for x in root.iter()}
    uid = next(str(n) for n in range(1,len(ids)+2) if str(n) not in ids)
    box = child(run, "tbl", id=uid, zOrder=info.get("zOrder","0"), numberingType="TABLE",
                textWrap="TOP_AND_BOTTOM", textFlow="BOTH_SIDES", lock="0", dropcapstyle="None",
                pageBreak="NONE", repeatHeader="0", rowCnt="1", colCnt="1", cellSpacing="0",
                borderFillIDRef=border, noAdjust="1")
    dimensions = dict(width=str(width), height=str(height))
    child(box,"sz",**dimensions,widthRelTo="ABSOLUTE",heightRelTo="ABSOLUTE",protect="0")
    child(box,"pos",**info.find("{*}pos").attrib)
    zero = dict(left="0",right="0",top="0",bottom="0")
    child(box,"outMargin",**zero)
    child(box,"inMargin",**zero)
    cell = child(child(box,"tr"),"tc",name="",header="0",hasMargin="0",protect="0",editable="0",
                 dirty="0",borderFillIDRef=border)
    body = child(cell,"subList",id="",textDirection="HORIZONTAL",lineWrap="BREAK",vertAlign="TOP",
                 linkListIDRef="0",linkListNextIDRef="0",textWidth="0",textHeight="0",hasTextRef="0",hasNumRef="0")
    child(cell,"cellAddr",colAddr="0",rowAddr="0")
    child(cell,"cellSpan",colSpan="1",rowSpan="1")
    child(cell,"cellSz",**dimensions)
    child(cell,"cellMargin",**zero)
    child(run,"t")
    first.addprevious(anchor)
    for p in (first,last):
        for cache in p.findall("{*}linesegarray"):
            p.remove(cache)
        body.append(p)
