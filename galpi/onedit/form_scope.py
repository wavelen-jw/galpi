"""Isolate a chosen prefix of section zero for use as an editable HWPX form."""
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
import lxml.etree as etree
from PIL import Image

from . import layout_map, share_form, static_fields, template_fill
from .policy import check

_SECTION = "Contents/section0.xml"
_PACKAGE = "Contents/content.hpf"
_HEADER = "Contents/header.xml"
_MAX_BLOCKS = 200
_XML_BYTES = 4 * 1024**2
_SHAPE = share_form.SHAPE
_DROPPABLE = re.compile(r"Contents/masterpage\d+\.xml|BinData/[\w.-]+\.(?:wmf|emf|ole)"
                        r"|Contents/memoExtended\.xml|Chart/chart\d+\.xml|Preview/[\w.-]+\.(?:png|txt|jpg|bmp)|META-INF/rhwp-hwp5-origin", re.I)
_ACTIVE = frozenset(("masterpage", "ole", "chart", "script", "scriptcode", "formobject", "video", "hyperlink",
                     "memo", "memolist", "memoitem", "trackchange", "trackchanges", "insertbegin",
                     "deletebegin", "deleteend", "insertend", "hiddencomment", "hidden", "comment"))


def _sample(p):
    # This label stays on the authenticated owner's form selector.
    parts = []
    length = 0
    for paragraph in p.iter("{*}p"):
        sample = " ".join(layout_map.paragraph_text(paragraph).split())
        if sample:
            parts.append(sample)
            length += len(sample)
        if length >= 70:
            break
    return " ".join(parts)[:70]


def _read(src, through, *, samples=True):
    """Read only whole top-level paragraphs, including the tables they contain."""
    parser = etree.XMLPullParser(events=("start", "end"), tag=("{*}sec", "{*}section", "{*}p"),
                                no_network=True, resolve_entities=False, remove_comments=True, remove_pis=True)
    root = None
    rows = []
    seen = 0
    read = 0
    with src.open(_SECTION) as stream:
        while read < _XML_BYTES and len(rows) < (through or _MAX_BLOCKS):
            block = stream.read(min(_XML_BYTES - read, 32768))
            if not block:
                parser.close()
                break
            parser.feed(block)
            read += len(block)
            for event, node in parser.read_events():
                if root is None:
                    check(node.getparent() is None and etree.QName(node).localname in ("sec", "section")
                          and not node.getroottree().docinfo.doctype, _SHAPE, 422)
                    root = node
                if event != "end" or node is root:
                    continue
                seen += 1
                if seen > layout_map.LIMIT:
                    break
                if node.getparent() is root:
                    check(root[len(rows)] is node and etree.QName(node).localname == "p", _SHAPE, 422)
                    # targets() numbers every paragraph, including table cells.
                    # A complete outer paragraph ends at the last such index.
                    rows.append(dict(through=len(rows) + 1, lastIndex=seen - 1,
                                     sample=_sample(node) if through is None and samples else ""))
                    if len(rows) == (through or _MAX_BLOCKS):
                        break
            if seen > layout_map.LIMIT:
                break
    if root is None or not rows:
        raise HTTPException(413, "editor_template_positions")
    check(through is None or len(rows) == through, "editor_input", 422)
    check(not (root.text or "").strip(), _SHAPE, 422)
    del root[len(rows):]
    for p in root:
        check(not (p.tail or "").strip(), _SHAPE, 422)
    return root, rows


def _closed_rows(root, rows):
    """Skip cuts through an input field without renumbering paragraphs or positions.

    Only CLICK_HERE may span paragraphs. The selected prefix still goes through
    full static_fields validation in _derive, including on direct API requests.
    """
    available = []
    active = None
    for paragraph, row in zip(root, rows, strict=True):
        for marker in paragraph.iter("{*}fieldBegin", "{*}fieldEnd"):
            if etree.QName(marker).localname == "fieldBegin":
                if active is not None or not marker.get("id"):
                    return available
                active = marker
            else:
                if (active is None or marker.get("beginIDRef") != active.get("id")
                        or marker.get("fieldid") != active.get("fieldid")):
                    return available
                active = None
        if active is None:
            available.append(row)
        elif active.get("type") != "CLICK_HERE":
            break
    return available


def _plain_input(begin, end):
    # No editable instructions, links, nested paragraphs or unknown controls
    # may disappear under the guise of a field conversion. The metadata of a
    # simple input prompt is discarded, never copied into paragraph text.
    if (begin.get("type") != "CLICK_HERE" or begin.get("editable") != "1"
            or not re.fullmatch(r"[0-9]{1,10}", begin.get("fieldid", ""))
            or begin.getparent().attrib or end.getparent().attrib
            or set(begin.attrib) - {"type", "id", "fieldid", "editable", "dirty", "name", "zorder", "metaTag"}
            or set(end.attrib) - {"beginIDRef", "fieldid"}):
        return False
    for child in begin:
        if (child.tail or "").strip():
            return False
        if etree.QName(child).localname == "metaTag" and not child.attrib and not len(child):
            continue
        if (etree.QName(child).localname != "parameters" or (child.text or "").strip()
                or set(child.attrib) - {"cnt", "name"}):
            return False
        for value in child:
            if (etree.QName(value).localname not in ("stringParam", "integerParam", "booleanParam")
                    or len(value) or (value.tail or "").strip()
                    or set(value.attrib) - {"name", "{http://www.w3.org/XML/1998/namespace}space"}):
                return False
    return True


def _field_cuts(root):
    """Opt-in cuts exist only when both markers are in the bounded scan."""
    try:
        # Validate all wrappers, unique IDs, ordering, types and matched pairs
        # before removing anything. Incomplete scans offer closed rows only.
        for _ in static_fields._pairs(root):
            pass
    except HTTPException:
        return {}
    outer = {p: i for i, p in enumerate(root, 1)}
    cuts = {}
    markers = root.iter("{*}fieldBegin", "{*}fieldEnd")
    for begin, end in zip(markers, markers, strict=True):
        start = outer.get(begin.getparent().getparent().getparent())
        stop = outer.get(end.getparent().getparent().getparent())
        if start and stop and start < stop and _plain_input(begin, end):
            for n in range(start, stop):
                cuts[n] = (begin.getparent(), stop)
    return cuts


def _entries(src):
    entries = list(template_fill.checked_entries(src))
    # Never open executable sidecars. Only the standard, fully declared pair
    # can be discarded, and neither file can enter the derived package.
    scripts = {"Scripts/headerScripts.js", "Scripts/sourceScripts.js"}
    names = set(src.namelist())
    metadata_size = 0
    for info in entries:
        name = info.filename
        if info.is_dir():
            continue
        if share_form.FILES.fullmatch(name) and not name.startswith("Contents/section"):
            metadata_size += info.file_size
            check(metadata_size <= _XML_BYTES, "editor_size", 413)
        check(share_form.FILES.fullmatch(name) or share_form.IMAGE.fullmatch(name)
              or _DROPPABLE.fullmatch(name) or name in scripts, _SHAPE, 422)
    if scripts & names:
        check(scripts <= names and _PACKAGE in names, _SHAPE, 422)
        manifest = share_form._xml(src.read(_PACKAGE))
        declared = {item.get("href") for item in manifest.iter("{*}item")
                    if item.get("media-type", "").split(";")[0].strip() in
                    ("application/x-javascript", "application/javascript")}
        check(scripts <= declared, _SHAPE, 422)
    # Even when extraction stopped at the XML limit, never inspect or
    # repackage a protected document as a partial template.
    if "META-INF/manifest.xml" in src.namelist():
        manifest = share_form._xml(src.read("META-INF/manifest.xml"))
        check(not any(etree.QName(e).localname.lower() in ("encryption-data", "encryptedkey")
                      for e in manifest.iter()), _SHAPE, 422)
    return entries


def _prune_package(roots, names, retained):
    manifest = roots.get(_PACKAGE)
    declared = {}
    if manifest is not None:
        for item in manifest.iter("{*}item"):
            key, link = item.get("id"), item.get("href")
            check(key and key not in declared and link in names, _SHAPE, 422)
            declared[key] = link
        for item in list(manifest.iter("{*}itemref")):
            key = item.get("idref")
            check(key in declared, _SHAPE, 422)
            if declared[key] not in retained:
                item.getparent().remove(item)
    for key, root in roots.items():
        if key != _PACKAGE and not key.startswith("META-INF/"):
            continue
        for element in list(root.iter()):
            for attr, value in element.attrib.items():
                if etree.QName(attr).localname not in ("href", "full-path", "resource", "about"):
                    continue
                if key == "META-INF/container.rdf" and (
                        (attr == share_form.RDF + "about" and not value)
                        or (attr == share_form.RDF + "resource" and element.tag == share_form.RDF + "type"
                            and re.fullmatch(r"https?://www\.hancom\.co\.kr/hwpml/\d+/meta/pkg#[A-Za-z]+", value))):
                    continue
                check(value in names, _SHAPE, 422)
                if value not in retained:
                    parent = element.getparent()
                    check(parent is not None, _SHAPE, 422)
                    parent.remove(element)
                    if (parent.tag == share_form.RDF + "Description" and not len(parent)
                            and parent.getparent() is not None):
                        parent.getparent().remove(parent)
                    break
    return declared


def _prune_unused_brushes(header, section):
    # Keep the style IDs and all borders. Drop only an image fill that no
    # surviving cell, page, paragraph or character definition references.
    brushes = header.findall(".//{*}borderFill/{*}fillBrush/{*}imgBrush")
    if not brushes:
        return
    used = {v.strip().lstrip("0") for root in (header, section)
            for v in root.xpath("//@borderFillIDRef", smart_strings=False)}
    for brush in brushes:
        fill = brush.getparent()
        key = fill.getparent().get("id", "")
        if (re.fullmatch(r"[0-9]+", key) and key.lstrip("0") not in used and len(brush) == 1
                and etree.QName(brush[0]).localname == "img" and not len(brush[0])):
            fill.remove(brush)
            if not len(fill):
                fill.getparent().remove(fill)


def _used(root):
    used = set()
    for el in root.iter():
        tag = etree.QName(el).localname
        check(tag.lower() not in _ACTIVE, _SHAPE, 422)
        if tag == "img":
            key = el.get("binaryItemIDRef")
            parent = el.getparent()
            empty = (key == "" and parent is not None and etree.QName(parent).localname == "bullet"
                     and not len(el) and not el.text)
            if not empty:
                check(key and re.fullmatch(r"[\w.-]+", key), _SHAPE, 422)
                used.add(key)
        if tag in ("pic", "container") and el.find(".//{*}img") is not None:
            el.attrib.pop("href", None)
        for attr in el.attrib:
            key = etree.QName(attr).localname.lower()
            check(not el.get(attr) or key not in ("src", "target", "href", "link", "url", "uri", "filepath", "path"), _SHAPE, 422)
            if key == "binaryitemidref" and el.get(attr):
                check(tag == "img" and attr == "binaryItemIDRef", _SHAPE, 422)
            if key in ("external", "isexternal"):
                check(el.get(attr).lower() in ("false", "0"), _SHAPE, 422)
    return used


def _remove_empty_masters(src, section):
    # A populated background must never silently disappear.
    verified = set()
    for ref in list(section.iter("{*}masterPage")):
        key = ref.get("idRef", "")
        check(re.fullmatch(r"masterpage[0-9]+", key) and set(ref.attrib) == {"idRef"} and not len(ref)
              and not (ref.text or "").strip() and not (ref.tail or "").strip()
              and etree.QName(ref.getparent()).localname == "secPr", _SHAPE, 422)
        if key not in verified:
            path = "Contents/" + key + ".xml"
            check(path in src.namelist(), _SHAPE, 422)
            master = share_form._xml(src.read(path))
            check(etree.QName(master).localname == "masterPage" and all(
                etree.QName(t).localname in {"masterPage", "subList", "p", "run", "t", "linesegarray", "lineseg"}
                and not (t.text or "").strip() and not (t.tail or "").strip() for t in master.iter()), _SHAPE, 422)
            verified.add(key)
        ref.getparent().remove(ref)


def _discard_history(header):
    # Only unused change definitions and author metadata. The section
    # validation separately rejects change markers, including open ranges.
    for refs in header.findall("{*}refList"):
        for child in list(refs):
            if etree.QName(child).localname in ("trackChanges", "trackChangeAuthors"):
                refs.remove(child)
    for child in list(header):
        if etree.QName(child).localname in ("trackChangeConfig", "trackchageConfig"):
            header.remove(child)


def _raster_copies(src, entries, retained, roots):
    """Normalize only retained, incompatible images in the derived copy. Keep the original IDs."""
    pixels = 0
    replacements = {}
    names = {name.casefold() for name in retained}
    total = 0
    for entry in entries:
        name = entry.filename
        if name not in retained or not share_form.IMAGE.fullmatch(name):
            continue
        with src.open(entry) as stream, Image.open(stream, formats=("PNG", "JPEG", "BMP", "GIF")) as image:
            template_fill.check_image_size(image)
            check(image.width * image.height <= 24_000_000 and not getattr(image, "is_animated", False),
                  _SHAPE, 422)
            pixels += image.width * image.height
            check(pixels <= share_form.MAX_PIXELS, "editor_template_image_budget", 413)
            # Onedit rejects embedded PNG profiles and BMP sides over 4096.
            # Use the existing lossless shared-copy path without resampling.
            convert = ((image.format == "PNG" and "icc_profile" in image.info)
                       or (image.format == "BMP" and max(image.size) > 4096))
        if convert:
            target = name
            if not name.lower().endswith(".png"):
                serial = len(replacements)
                while f"bindata/raster{serial}.png" in names:
                    serial += 1
                target = f"BinData/raster{serial}.png"
                names.add(target.casefold())
            clean = share_form._image(src.read(entry), [], for_copy=True)
            total += len(clean)
            check(total <= template_fill.LIMIT, "editor_size", 413)
            replacements[name] = (target, clean)
    if replacements:
        for path, root in roots.items():
            if path != _PACKAGE and not path.startswith("META-INF/"):
                continue
            for node in root.iter():
                for key, link in list(node.attrib.items()):
                    if link in replacements and etree.QName(key).localname in ("href", "full-path", "about", "resource"):
                        node.set(key, replacements[link][0])
                        media = next((a for a in node.attrib if etree.QName(a).localname == "media-type"), None)
                        if media or etree.QName(node).localname == "item":
                            node.set(media or "media-type", "image/png")
    return replacements


def _derive(src, entries, section):
    names = {i.filename for i in entries if not i.is_dir()}
    retained = {name for name in names if share_form.FILES.fullmatch(name)
                and (not name.startswith("Contents/section") or name == _SECTION)}
    roots = {_SECTION: section}
    static_fields.flatten(section)
    _remove_empty_masters(src, section)
    used = _used(section)
    for name in retained:
        if name not in ("mimetype", _SECTION):
            roots[name] = share_form._xml(src.read(name))
    if _HEADER in roots:
        header = roots[_HEADER]
        _discard_history(header)
        header.set("secCnt", "1")
        _prune_unused_brushes(header, section)
        used.update(_used(header))
    if "settings.xml" in roots:
        for caret in roots["settings.xml"].iter("{*}CaretPosition"):
            for attr in ("listIDRef", "paraIDRef", "pos"):
                caret.set(attr, "0")
    if _PACKAGE in roots:
        for item in roots[_PACKAGE].iter("{*}item"):
            if item.get("id") in used:
                link = item.get("href", "")
                check(share_form.IMAGE.fullmatch(link) and all(item.get(k, "1") in ("1", "true")
                      for k in ("isEmbeded", "isEmbedded")), _SHAPE, 422)
                retained.add(link)
    declared = _prune_package(roots, names, retained)
    check(used <= declared.keys() and len(used) <= share_form.MAX_IMAGES, _SHAPE, 422)
    copies = _raster_copies(src, entries, retained, roots)
    out = BytesIO()
    with ZipFile(out, "w") as dst:
        for entry in entries:
            name = entry.filename
            if name not in retained:
                continue
            if name in roots:
                data = etree.tostring(roots[name], encoding="UTF-8", xml_declaration=True)
                if name not in (_SECTION, _HEADER):
                    data = share_form._clean_xml(name, data, {}, [], set())
            elif name in copies:
                name, data = copies.pop(name)
            else:
                data = src.read(entry)
                if name == "mimetype":
                    check(data == b"application/hwp+zip", _SHAPE, 422)
            dst.writestr(share_form._entry(name), data, compresslevel=1 if name != "mimetype" else None)
            check(out.tell() <= template_fill.LIMIT, "editor_size", 413)
    check(out.tell() <= template_fill.LIMIT, "editor_size", 413)
    return out.getvalue()


def _open(raw, through, *, field_cuts=False):
    check(len(raw) <= template_fill.LIMIT, "editor_size", 413)
    try:
        with ZipFile(BytesIO(raw)) as src:
            entries = _entries(src)
            root, rows = _read(src, None if field_cuts else through, samples=through is None)
            cuts = _field_cuts(root) if field_cuts else {}
            if through is not None:
                if field_cuts:
                    check(through in cuts, _SHAPE, 422)
                    ctrl, _ = cuts[through]
                    ctrl.getparent().remove(ctrl)
                    del root[through:]
                return _derive(src, entries, root)
            available = _closed_rows(root, rows)
            if cuts:
                available.extend(dict(rows[n - 1], flattenField=True, fieldEnd=stop)
                                 for n, (_, stop) in cuts.items())
                available.sort(key=lambda row: row["through"])
            check(available, _SHAPE, 422)
            return available
    except (BadZipFile, etree.XMLSyntaxError, ValueError, OSError, RuntimeError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, _SHAPE) from exc


def choices(raw, *, include_field_cuts=False):
    return _open(raw, None, field_cuts=include_field_cuts)


def prefix(raw, through, *, flatten_field=False):
    check(type(through) is int and 1 <= through <= _MAX_BLOCKS, "editor_input", 422)
    check(type(flatten_field) is bool, "editor_input", 422)
    result = _open(raw, through, field_cuts=flatten_field)
    if not isinstance(result, bytes):
        raise HTTPException(422, _SHAPE)
    return result
