"""Use upright text for answers and black ink for red bullet examples."""
from copy import deepcopy
import re

import lxml.etree as etree

from .footer_group import bullet_prefix
from .form_guide import _TIMES


# Publication times often use red as a permanent highlight.
_RELEASE = _TIMES | {"온라인시점", "지면시점", "온라인보도", "지면보도"}
_SUFFIX = re.compile(r"(?:[0-9]+행)?(?:\([0-9]+\))?$")


def _red(value):
    # HWPX RGB. Include saturated dark red but leave orange, violet, pastels
    # and inherited colours alone.
    if not re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return False
    r, g, b = bytes.fromhex(value[1:])
    return r >= 176 and max(g, b) * 4 <= r and abs(g - b) <= 24


def _keep_marker(run, key):
    """Keep a shared run's initial bullet and matched label in the old colour."""
    texts = run.findall("{*}t")
    if len(texts) != len(run) or any(len(t) for t in texts):
        return
    if any((t.text or "").strip() for prev in run.itersiblings(preceding=True) for t in prev.findall("{*}t")):
        return
    text = "".join(t.text or "" for t in texts)
    prefix = bullet_prefix(text)
    if not prefix:
        return
    # A label such as '○ (사업 기간) ' can share its style with the example.
    label = re.match(r"\(([^()]{1,64})\)\s*", text[len(prefix):])
    if label and "".join(label[1].split()) == key:
        prefix += label[0]
    if not text[len(prefix):].strip():
        return
    marker = etree.Element(run.tag, dict(run.attrib))
    etree.SubElement(marker, texts[0].tag).text = prefix
    run.addprevious(marker)
    remaining = len(prefix)
    for t in texts:
        segment = t.text or ""
        t.text = segment[remaining:]
        remaining -= min(remaining, len(segment))
        if not remaining:
            break


def _inline_answers(inline, pattern, values, italic):
    # A single run can contain both fixed wording and several placeholders.
    for run, source, bullet in inline:
        if run.get("charPrIDRef", "0") not in italic:
            continue
        def insert(text):
            part = etree.Element(run.tag, dict(run.attrib))
            etree.SubElement(part, run[0].tag, dict(run[0].attrib)).text = text
            run.addprevious(part)
            return part

        start = 0
        for match in pattern.finditer(source):
            key = match[1].strip()
            if key not in values:
                continue
            if start < match.start():
                insert(source[start:match.start()])
            if values[key]:
                yield insert(values[key]), key, bullet
            start = match.end()
        if start < len(source):
            insert(source[start:])
        run.getparent().remove(run)


def apply_colors(entries, header, *, inline=(), pattern=None, values=None):
    """Rebind only inserted value runs. Return header bytes only on change."""
    # Never parse a second copy of a large style catalogue for plain text.
    if b"BULLET" not in header and b"italic" not in header:
        entries = [entry for entry in entries if entry[2]]
    if not entries and not (inline and b"italic" in header):
        return
    if b"textColor" not in header and b"italic" not in header:
        return
    root = etree.fromstring(header, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    if root.getroottree().docinfo.doctype:
        return
    styles = root.find(".//{*}charProperties")
    if styles is None:
        return
    props = styles.findall("{*}charPr")
    red = {p.get("id"): p for p in props if _red(p.get("textColor", ""))}
    italic = {p.get("id"): p for p in props if p.find("{*}italic") is not None}
    if not red and not italic:
        return
    ids = {p.get("id", "") for p in props}
    if len(ids) != len(props) or not all(re.fullmatch("[0-9]{1,5}", i) for i in ids):
        return
    next_id = max(map(int, ids)) + 1
    native = {p.get("id") for p in root.iter("{*}paraPr") if p.get("id") and
              p.find("{*}heading[@type='BULLET']") is not None}
    replacements = {}
    if inline and italic:
        entries = [*entries, *_inline_answers(inline, pattern, values, italic)]
    for run, key, has_bullet in entries:
        if run is None or run.getparent() is None:
            continue
        style = run.get("charPrIDRef", "0")
        name = _SUFFIX.sub("", "".join(key.split()))
        black = (style in red and name not in _RELEASE
                 and (has_bullet or run.getparent().get("paraPrIDRef") in native))
        if not black and style not in italic:
            continue
        if not any((t.text or "").strip() for t in run.findall("{*}t")):
            continue
        # One source style may be shared by a fixed label, a red release
        # time and a bullet answer. Never mutate the source definition.
        target = style, black
        if target not in replacements:
            if next_id >= 65535:
                continue
            fresh = deepcopy(red[style] if black else italic[style])
            fresh.set("id", str(next_id))
            for slant in fresh.findall("{*}italic"):
                fresh.remove(slant)
            if black:
                fresh.set("textColor", "#000000")
            styles.append(fresh)
            replacements[target] = str(next_id)
            next_id += 1
        if has_bullet:
            _keep_marker(run, name)
        run.set("charPrIDRef", replacements[target])
    if replacements:
        styles.set("itemCnt", str(len(props) + len(replacements)))
        return etree.tostring(root, encoding="UTF-8", xml_declaration=True)
