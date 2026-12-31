"""Keep a short, mapped closing table with an adjacent strip of artwork."""
from copy import deepcopy
import re

import lxml.etree as etree


_LIST = re.compile(r"^(?:[-+*–—]\s|[•·●○□■※▶☞▪▫◦①-⑳]|(?:\d+|[가나다라마바사아자차카타파하])[.)]\s|\(\d+\)\s)")


# A written marker can span several differently styled runs. A numeric value,
# range, date or decimal point must never be turned into a list.
_SYMBOL = r"[•·●○◯□■※▶☞▪▫◦◇◆▷▣◎①-⑳㉮-㉻]"
_BULLET = re.compile(rf"^([ \u3000]{{0,24}}(?:{_SYMBOL}|[-+*–—ㅇ](?=[ \u3000]))[ \u3000]{{0,8}})(?=\S)")
_NUMBERED = re.compile(r"^([ \u3000]{0,24}(?:\d{1,3}[.)]|[가나다라마바사아자차카타파하A-Za-z][.)]|\((?:\d{1,3}|[가나다라마바사아자차카타파하A-Za-z])\))[ \u3000]{1,8})(?=\S)")


def bullet_prefix(text, *, numbered=False):
    match = _BULLET.match(text)
    if not match and numbered and not re.match(r"^\s*\d+\.\s*\d+\.", text):
        match = _NUMBERED.match(text)
    return match[1] if match else ""


def _visible_marker(p):
    text = ""
    for t in p.findall("{*}run/{*}t"):
        text += (t.text or "")[:40]
        if len(text) >= 40:
            break
    return bullet_prefix(text, numbered=True)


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


def clear_bullets(emptied, header):
    """An empty paragraph can still display its automatic bullet. Clone per style."""
    doc = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True))
    if doc.getroottree().docinfo.doctype:
        return
    styles = doc.find(".//{*}paraProperties")
    if styles is None:
        return
    props = {x.get("id"): x for x in styles.findall("{*}paraPr")}
    next_id = max(map(_number, props), default=0) + 1
    cleared = {}
    for p in emptied:
        key = p.get("paraPrIDRef")
        prop = props.get(key)
        if prop is None:
            continue
        if key not in cleared:
            marker = prop.find("{*}heading")
            # Numbered items affect subsequent paragraphs. Do not renumber them.
            if marker is None or marker.get("type") != "BULLET" or next_id >= 65535:
                continue
            copy = deepcopy(prop)
            copy.set("id", str(next_id))
            copy.find("{*}heading").attrib.update({"type": "NONE", "idRef": "0", "level": "0"})
            styles.append(copy)
            cleared[key] = str(next_id)
            next_id += 1
        p.set("paraPrIDRef", cleared[key])
    if cleared:
        styles.set("itemCnt", str(len(props) + len(cleared)))
        return etree.tostring(doc, encoding="UTF-8", xml_declaration=True)


def _hang_values(nodes, height):
    # The HwpUnitChar switch case uses HWPUNIT. Legacy/default paragraph
    # indents use twice that value. A dash and space occupy about one em.
    result = []
    for node in nodes:
        case = node.getparent().getparent()
        modern = etree.QName(case).localname == "case" and any(
            ns.endswith("/HwpUnitChar") for ns in case.attrib.values())
        width = height if modern else 2 * height
        current = node.get("value", "")
        # Preserve the author's marker width when it fits this text style.
        old = _number(current[1:]) if current.startswith("-") else 0
        result.append(current if abs(old - width) <= width // 8 else str(-width))
    return tuple(result)


def apply_indents(paragraphs, header, cache):
    """Clone only changed styles. A subtitle may share a source style with prose."""
    doc = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True))
    if doc.getroottree().docinfo.doctype:
        return
    styles = doc.find(".//{*}paraProperties")
    if styles is None:
        return
    definitions = styles.findall("{*}paraPr")
    props = {x.get("id"): x for x in definitions}
    if len(props) != len(definitions) or any(str(_number(k)) != k for k in props):
        return
    next_id = max(map(_number, props), default=0) + 1
    added = 0
    heights = {}
    if any(hang for _, _, _, hang in paragraphs):
        heights = {c.get("id"): _number(c.get("height")) for c in doc.iter("{*}charPr")}
    for p, field, prefix, hanging in paragraphs:
        key = p.get("paraPrIDRef")
        prop = props.get(key)
        if prop is None or any(h.get("type") != "NONE" for h in prop.iter("{*}heading")):
            continue
        first = next((t for t in p.findall("{*}run/{*}t") if t.text), None)
        # Literal markers are aligned together once all value runs exist.
        if _visible_marker(p):
            continue
        if first is None or ((field == "본문" or prefix) and _LIST.match(first.text.lstrip())):
            continue
        nodes = prop.findall(".//{*}margin/{*}intent")
        if hanging:
            align = prop.find("{*}align")
            if align is None or align.get("horizontal") not in ("LEFT", "JUSTIFY"):
                continue
            text = first.text.lstrip()
            if not text or (_LIST.match(text) and not text.startswith("- ")):
                continue
            height = heights.get(first.getparent().get("charPrIDRef"))
            if not height or not nodes or any(n.get("unit", "HWPUNIT") != "HWPUNIT" for n in nodes):
                continue
            first.text = "- " + text.removeprefix("- ").lstrip()
            values = _hang_values(nodes, height)
        else:
            if not prefix or not first.text.startswith(prefix):
                first.text = first.text.lstrip(" \t\u3000")
            values = ("0",) * len(nodes)
        if all(n.get("value", "0") == v for n, v in zip(nodes, values)):
            continue
        target = key, values
        if target not in cache:
            if next_id >= 65535:
                continue
            copy = deepcopy(prop)
            copy.set("id", str(next_id))
            for node, value in zip(copy.findall(".//{*}margin/{*}intent"), values):
                node.set("value", value)
            styles.append(copy)
            cache[target] = str(next_id)
            next_id += 1
            added += 1
        p.set("paraPrIDRef", cache[target])
    if added:
        styles.set("itemCnt", str(len(props) + added))
        return etree.tostring(doc, encoding="UTF-8", xml_declaration=True)


def hang_bullets(root, header, cache):
    """Give literal list markers a hanging indent without changing their text or left margin."""
    from .variable_body import _WIDTHS

    candidates = [(p, prefix) for p in root.iter("{*}p") if (prefix := _visible_marker(p))
                  and not any(t.get("protect", "0") != "0" for t in p.iterancestors("{*}tc"))]
    if not candidates:
        return
    doc = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True))
    styles = doc.find(".//{*}paraProperties")
    if doc.getroottree().docinfo.doctype or styles is None:
        return
    definitions = styles.findall("{*}paraPr")
    props = {x.get("id"):x for x in definitions}
    if len(props) != len(definitions) or any(str(_number(k)) != k for k in props):
        return
    next_id = max(map(_number, props),default=0)+1
    heights = {c.get("id"):_number(c.get("height")) for c in doc.iter("{*}charPr")}
    added = 0
    for p,prefix in candidates:
        key = p.get("paraPrIDRef","0")
        prop = props.get(key)
        # Native bullets/numbering already define their own marker and offset.
        if prop is None or any(h.get("type")!="NONE" for h in prop.iter("{*}heading")):
            continue
        align = prop.find("{*}align")
        if align is not None and align.get("horizontal") in ("CENTER","RIGHT"):
            continue
        nodes = prop.findall(".//{*}margin/{*}intent")
        if not nodes or any(n.get("unit","HWPUNIT")!="HWPUNIT" for n in nodes):
            continue
        if all(n.get("value","").startswith("-") and _number(n.get("value")[1:]) for n in nodes):
            continue
        width = 0
        left = len(prefix)
        for t in p.findall("{*}run/{*}t"):
            piece = (t.text or "")[:left]
            height = heights.get(t.getparent().get("charPrIDRef","0"),0)
            if piece and not 0 < height <= 10000:
                break
            width += height * sum(_WIDTHS.get(c,0.5 if c in "-*+" else 0.56 if c.isascii() else 1) for c in piece)
            left -= len(piece)
            if not left:
                break
        if left or not width:
            continue
        values = _hang_values(nodes, round(width))
        target = key,values
        if target not in cache:
            if next_id >= 65535:
                continue
            copy = deepcopy(prop)
            copy.set("id",str(next_id))
            for node,value in zip(copy.findall(".//{*}margin/{*}intent"),values):
                node.set("value",value)
            styles.append(copy)
            cache[target] = str(next_id)
            next_id += 1
            added += 1
        p.set("paraPrIDRef",cache[target])
        for stale in p.findall("{*}linesegarray"):
            p.remove(stale)
    if added:
        styles.set("itemCnt",str(len(props)+added))
        return etree.tostring(doc,encoding="UTF-8",xml_declaration=True)
