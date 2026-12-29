"""Keep a short, mapped closing table with an adjacent strip of artwork."""
from copy import deepcopy

import lxml.etree as etree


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


def link_footer(root, mapped, header):
    """Return revised header bytes only when a native link was added."""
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
    height = 0
    for table in (info, art):
        size, outside = table.find("{*}sz"), table.find("{*}outMargin")
        if outside is None or not _number(size.get("height")) or not _number(size.get("width")):
            return
        height += _number(size.get("height")) + _number(outside.get("top")) + _number(outside.get("bottom"))
    # Never make a large part of a document indivisible.
    if height > available // 4:
        return
    return set_link(first, last, header, True)


def set_link(first, last, header, enabled):
    # Only the first anchor gets the native flag. Its paragraph properties
    # can also be shared by unrelated paragraphs elsewhere in the document.
    doc = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True))
    if doc.getroottree().docinfo.doctype:
        return
    styles = doc.find(".//{*}paraProperties")
    if styles is None:
        return
    props = {x.get("id"): x for x in styles.findall("{*}paraPr")}
    prop = props.get(first.get("paraPrIDRef"))
    following = props.get(last.get("paraPrIDRef"))
    if prop is None or following is None:
        return
    for style in (prop, following):
        setting = style.find("{*}breakSetting")
        if setting is None or setting.get("pageBreakBefore") == "1":
            return
    if (prop.find("{*}breakSetting").get("keepWithNext") == "1") == enabled:
        return
    new_id = max(map(_number, props), default=0) + 1
    if new_id >= 65535:
        return
    linked = deepcopy(prop)
    linked.set("id", str(new_id))
    linked.find("{*}breakSetting").set("keepWithNext", "1" if enabled else "0")
    styles.append(linked)
    styles.set("itemCnt", str(len(props)+1))
    first.set("paraPrIDRef", str(new_id))
    return etree.tostring(doc, encoding="UTF-8", xml_declaration=True)

def apply_links(root, mapped, header, links, single):
    paragraphs = root.findall("{*}p")
    revised = None
    if single and len(paragraphs) >= 2 and paragraphs[-2] not in links:
        revised = link_footer(root, mapped, header)
    for first, last in zip(paragraphs, paragraphs[1:]):
        if first not in links or first.getnext() is not last or last.get("columnBreak") == "1" or last.get("pageBreak") == "1":
            continue
        revised = set_link(first, last, revised or header, links[first]=="link") or revised
    return revised
