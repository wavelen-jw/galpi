"""Build a separate, reviewed output form. Never grant the author's source or notebook."""
from base64 import b64encode
from contextvars import ContextVar
from functools import cache
from io import BytesIO
from itertools import islice
import re
from unicodedata import normalize
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED, ZIP_STORED

from fastapi import HTTPException
import lxml.etree as etree
from PIL import Image

from ..backend.store import digest, dump
from ..plugin_privacy import CONTACT
from . import layout_map, raster, repeat_rows, static_fields, template_fill
from .policy import check, fingerprint

SHAPE = "editor_shared_form_shape"
MAX_TEXT = 40_000
MAX_IMAGES = 48
MAX_PIXELS = 64_000_000
# Onedit 2.1.18 SDK, HWPX PNG limits. The review may need a larger
# working set so the owner can see which pictures to leave out.
EDITOR_IMAGE_PIXELS = 5_000_000
EDITOR_TOTAL_PIXELS = 8_000_000
VECTOR = re.compile(r"BinData/[\w.-]+\.(?:wmf|emf)", re.I)
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
FILES = re.compile(r"mimetype|version\.xml|settings\.xml|Contents/(?:header\.xml|section\d+\.xml|content\.hpf)"
                   r"|META-INF/(?:container\.rdf|container\.xml|manifest\.xml)")
IMAGE = re.compile(r"BinData/[\w.-]+\.(?:png|jpg|jpeg|bmp|gif)", re.I)
_MOBILE = re.compile(r"(?<!\d)\(?01[016789](?:\)[.·-]?|[.·-]?)\d{3,4}[.·-]?\d{4}(?!\d)")
_DASHES = str.maketrans(dict.fromkeys("‐‑‒–—−", "-"))
_INPUT_KEYS = {"prop", "command", "direction", "help", "name", "prompt", "type", "format", "id"}


def _encode(clean, previews, preview_only=False):
    data = b"" if preview_only else raster.png(clean)
    clean.thumbnail((180, 120))
    small = BytesIO()
    clean.save(small, format="PNG")
    previews.append("data:image/png;base64," + b64encode(small.getvalue()).decode())
    return data


def _check_image(image, previews, for_copy, remaining=None):
    check(image.format in ("PNG", "JPEG", "BMP", "GIF") and not getattr(image, "is_animated", False)
          and image.width * image.height <= 24_000_000 and len(previews) < MAX_IMAGES, SHAPE, 422)
    if remaining is not None:
        check(image.width * image.height <= remaining[0], "editor_template_image_budget", 413)
        remaining[0] -= image.width * image.height
    if for_copy:
        template_fill.check_image_size(image)


def _image(data, previews, *, for_copy=False, preview_only=False):
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "BMP", "GIF"]) as image:
        _check_image(image, previews, for_copy)
        return _encode(raster.clean(image), previews, preview_only)


def _xml(data):
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True,
                                                remove_comments=True, remove_pis=True))
    check(not root.getroottree().docinfo.doctype, SHAPE, 422)
    return root


@cache
def _builtin_style_names():
    """Use the editor's packaged blank as the only trusted list of display names."""
    from .reading import BLANK
    with ZipFile(BLANK) as blank:
        header = _xml(blank.read("Contents/header.xml"))
    return {key.lower(): frozenset(item.get(key) for item in header.iter("{*}style"))
            for key in ("name", "engName")}


def _frame(image):
    parent = image.getparent()
    return raster.clip(parent, review=True) if etree.QName(parent).localname == "pic" else None


def _artwork(src, entries, *, blank_vectors=False):
    """Only reviewed internal images linked from the body or page decorations."""
    names = {info.filename for info in entries}
    declared = {}
    if "Contents/content.hpf" in names:
        for item in _xml(src.read("Contents/content.hpf")).iter("{*}item"):
            path = item.get("href", "")
            if not IMAGE.fullmatch(path) and not (blank_vectors and VECTOR.fullmatch(path)):
                continue
            key = item.get("id")
            check(key and key not in declared and all(item.get(flag, "1") in ("1", "true")
                  for flag in ("isEmbeded", "isEmbedded")), SHAPE, 422)
            declared[key] = path
    used = set()
    frames = {}
    ambiguous = set()
    automatic = set()
    for name in sorted(names):
        if name == "Contents/header.xml" or re.fullmatch(r"Contents/section\d+\.xml", name):
            for image in _xml(src.read(name)).iter("{*}img"):
                key = image.get("binaryItemIDRef")
                parent = image.getparent()
                # A bullet style can carry an empty picture placeholder.
                if (name == "Contents/header.xml" and key == "" and not len(image) and not image.text
                        and parent is not None and etree.QName(parent).localname == "bullet"):
                    continue
                check(key and declared.get(key) in names, SHAPE, 422)
                used.add(key)
                # Split distinct visible regions, never share their bounding box.
                path = declared[key]
                try:
                    frame = _frame(image)
                except ValueError:
                    ambiguous.add(path)
                    continue
                views = frames.setdefault(path, {})
                # Never infer a whole picture from one of several uses of
                # the same binary, including references in headers.
                if (not views and name != "Contents/header.xml" and isinstance(frame, raster.LegacyClip)
                        and frame.matches_placement(parent)):
                    automatic.add(path)
                else:
                    automatic.discard(path)
                views[frame] = None
                check(len(views) <= MAX_IMAGES, SHAPE, 422)
                if VECTOR.fullmatch(path) or (None in views and len(views) > 1):
                    # Another reference would bring the whole original back.
                    ambiguous.add(path)
    # Stable order for review, exclusion indices, manifest and archive.
    paths = {}
    files = {declared[key] for key in used}
    count = 0
    for info in entries:
        path = info.filename
        if path not in files:
            continue
        views = {None: None} if path in ambiguous else frames[path]
        paths[path] = {frame: f"image{count+i}" for i, frame in enumerate(views, 1)}
        count += len(views)
    check(len(paths) == len(used) and count <= MAX_IMAGES, SHAPE, 422)
    return ({key: paths[declared[key]] for key in used}, paths), ambiguous, automatic - ambiguous


def _rebind(image, views):
    if None in views:
        return views[None]
    frame = _frame(image)
    if frame is None or frame not in views:
        raise HTTPException(422, SHAPE)
    pic = image.getparent()
    # The PNG is already cropped. Give readers an explicit full rectangle.
    width, height = str(frame.width), str(frame.height)
    pic.find("{*}imgClip").attrib.update(dict(left="0", top="0", right=width, bottom=height))
    if isinstance(frame, raster.LegacyClip):
        dim = etree.Element(pic.tag[:-3] + "imgDim", dimwidth=width, dimheight=height)
        image.addprevious(dim)
    return views[frame]


def _references(name, element, tag, ids, paths):
    """Rebind embedded pictures and prune stale package references."""
    for key, value in element.attrib.items():
        label = etree.QName(key).localname.lower()
        if label == "binaryitemidref" and value:
            check(tag == "img" and value in ids, SHAPE, 422)
            element.set(key, _rebind(element, ids[value]))
        if label == "href" and tag in ("pic", "container") and any(
                i.get("binaryItemIDRef") in ids for i in element.findall(".//{*}img")):
            # A web link attached to an embedded picture is optional.
            # Never follow it or hand it to the recipient.
            del element.attrib[key]
        if label not in ("href", "full-path", "about", "resource"):
            continue
        if name != "Contents/content.hpf" and not name.startswith("META-INF/"):
            continue
        if value.startswith("Preview/") or ((IMAGE.fullmatch(value) or VECTOR.fullmatch(value)) and (
                value not in paths or (tag == "item" and element.get("id") not in ids))):
            parent = element.getparent()
            check(parent is not None, SHAPE, 422)
            parent.remove(element)
            return
        if value in paths:
            first, *extra = paths[value].values()
            element.set(key, f"BinData/{first}.png")
            if tag == "item":
                element.set("id", first)
                element.set("media-type", "image/png")
                # Only generated attributes; no original metadata on new items.
                for ident in reversed(extra):
                    element.addnext(etree.Element(element.tag, id=ident, href=f"BinData/{ident}.png",
                                                  isEmbeded="1", **{"media-type": "image/png"}))


def _marker(info):
    # Keep only a structural hint for the same paragraph. A plain empty
    # paragraph could disappear from the target iterator on the next fill.
    hint = info["hint"]
    if hint in ("온라인시점", "지면시점"):
        return "(" + hint[:-2] + ")"
    if hint == "전화형" and info["sample"].strip().startswith("("):
        return "(00000000)"
    pair = layout_map._pair(info["sample"])
    if pair:
        return pair[0] + "·" + pair[1]
    return {"불릿형": "- ·", "소제목형": "▶ ·"}.get(hint, "·")


def _check_text(text):
    # Formatting runs, tabs and full-width characters may split an address.
    normalized = normalize("NFKC", text)
    compact = re.sub(r"[\s\u00ad\u200b-\u200f\u2060\ufeff]+", "", normalized).translate(_DASHES)
    check(not (CONTACT.search(normalized) or CONTACT.search(compact) or _MOBILE.search(compact)),
          "editor_shared_form_private", 422)


def _numbering_text(root, fixed):
    # Even an unused numbering definition travels in the shared file. Show
    # custom labels once, without listing levels made of counters and dots.
    seen = set()
    for node in root.iter("{*}language"):
        if node.text:
            _check_text(node.text)
    for node in root.iter("{*}paraHead", "{*}numbering", "{*}format"):
        value = (node.text or "").strip()
        if not value or value in seen:
            continue
        check(len(value) <= MAX_TEXT, "editor_size", 413)
        seen.add(value)
        _check_text(value)
        if any(char.isalnum() for char in re.sub(r"\^[0-9:N]", "", value)):
            fixed.append("번호 서식 · " + value)


def _fixed_text(root, fixed):
    # A contact in a narrow cell can wrap at a paragraph boundary. Never
    # combine separate cells, unrelated body paragraphs or replaced positions.
    previous = None
    group = []
    for p in root.iter("{*}p"):
        text = layout_map.paragraph_text(p).strip()
        visible = text and text not in ("·", "▶ ·", "- ·", "(00000000)")
        if not visible or previous is None or previous.getnext() is not p:
            if len(group) > 1:
                _check_text("\n".join(group))
            group.clear()
        if not visible:
            previous = None
            continue
        _check_text(text)
        fixed.append(text)
        parent = p.getparent()
        cell = parent.getparent() if parent is not None else None
        if cell is not None and etree.QName(cell).localname == "tc":
            group.append(text)
            previous = p
        else:
            previous = None
    if len(group) > 1:
        _check_text("\n".join(group))


def _input_metadata(root, *, existing=False):
    # Prompt values are cleared below, but custom parameter keys can also
    # contain private text that is invisible in the fixed-text review.
    for control in root.iter("{*}fieldBegin"):
        if control.get("type") != "CLICK_HERE":
            continue
        for node in control.iterdescendants():
            tag = etree.QName(node).localname
            if tag != "parameters" and not tag.endswith(("Param", "Parameter")):
                continue
            for key, value in list(node.attrib.items()):
                if not value or (key == "name" and value.lower() in _INPUT_KEYS):
                    continue
                if key == "cnt" and tag == "parameters" and re.fullmatch(r"[0-9]{1,4}", value):
                    continue
                if key == "{http://www.w3.org/XML/1998/namespace}space" and value in ("default", "preserve"):
                    continue
                check(not existing, "editor_shared_form_private", 422)
                if key == "name":
                    node.set(key, "")
                else:
                    del node.attrib[key]


def _clean_xml(name, data, slots, fixed, mapped, *, artwork=None, clear_other=False, budget=None, flow=None, properties=None):
    root = _xml(data)
    if match := re.fullmatch(r"Contents/section(\d+)\.xml", name):
        static_fields.flatten(root)
        _input_metadata(root)
        limit = budget[0] if budget is not None else layout_map.LIMIT
        positions = list(islice(layout_map.targets(root, int(match[1])), limit + 1))
        check(len(positions) <= limit, "editor_template_positions", 413)
        if budget is not None:
            budget[0] -= len(positions)
        if clear_other:
            layout_map.clear_other_text(root, positions)
        data_rows = repeat_rows.data_paragraphs(positions, properties or {})
        for p, info in positions:
            if info["id"] not in slots and p not in data_rows:
                continue
            if info["id"] == flow:
                check(layout_map._table_anchor(p, root) is not None, "editor_input", 422)
            if info["id"] in slots:
                mapped.add(info["id"])
            markers = p.findall("{*}run/{*}t")
            prefix = (properties or {}).get(info["id"],{}).get("prefix")
            marker = layout_map.bullet_prefix(info["sample"]) if slots.get(info["id"]) not in (None,"비우기") else ""
            parts = layout_map.prefix_runs(markers,marker if prefix is None else prefix) if p not in data_rows else []
            value = layout_map.value_text_index(p,slots.get(info["id"]),info,len(parts))
            if info["hint"] in ("온라인시점","지면시점"):
                value = 0  # structural prefix stays in the original label run
            for index, t in enumerate(markers):
                # Inline controls carry the rest of a paragraph in their tails.
                t.clear()
                if index<len(parts):
                    t.text = parts[index]
                else:
                    t.text = "" if index != value or p in data_rows else _marker(info)
                    if t.text and marker and prefix is None:
                        t.text = "·" if parts else marker + "·"
                    if t.text and parts:
                        t.text = (marker if prefix is None else prefix)[len("".join(parts)):] + t.text
            for line_segments in p.findall("{*}linesegarray"):
                p.remove(line_segments)
    for element in list(root.iter()):
        tag = etree.QName(element).localname
        check(tag.lower() not in ("ole", "script", "memo", "memolist", "trackchange", "trackchanges",
              "insertbegin", "deletebegin", "video", "hiddencomment", "formobject", "hyperlink",
              "comment", "hidden", "memoitem", "trackchangeauthor", "trackchangeauthors", "scriptcode")
              and (tag != "fieldBegin" or element.get("type") == "CLICK_HERE"), SHAPE, 422)
        if tag.lower() in ("meta", "title", "creator", "subject", "description", "lastsavedby",
                           "shapecomment", "metatag", "author", "createdby", "lastmodifiedby",
                           "contributor", "keywords", "publisher", "company", "organization"):
            element.clear()
        if name == "settings.xml" and tag in ("config-item-set", "config-item"):
            # Print, zoom and local device preferences are not page layout.
            element.clear()
            continue
        if (element.tail or "").strip():
            parent = element.getparent()
            check(name.startswith("Contents/section") and tag in layout_map.TEXT_CONTROLS
                  and parent is not None and etree.QName(parent).localname == "t", SHAPE, 422)
        if not name.startswith("Contents/section"):
            check(not (element.text or "").strip() or tag in ("paraHead", "language", "numbering", "format"),
                  SHAPE, 422)
        if name.startswith("Contents/section"):
            value = (element.text or "").strip()
            check(not value or tag in ("t", "stringParam", "stringParameter")
                  or (tag in ("integerParam", "integerParameter", "booleanParam", "booleanParameter")
                      and re.fullmatch(r"-?\d{1,10}|true|false", value)), SHAPE, 422)
            if tag == "t" and ((element.text or "").strip() or len(element)):
                run = element.getparent()
                check(run is not None and etree.QName(run).localname == "run" and run.getparent() is not None
                      and etree.QName(run.getparent()).localname == "p", SHAPE, 422)
                check(all(etree.QName(c).localname in layout_map.TEXT_CONTROLS and not len(c)
                          and not c.text for c in element), SHAPE, 422)
        if tag in ("stringParam", "stringParameter"):
            element.text = ""
        if artwork is not None:
            _references(name, element, tag, *artwork)
        for key, value in element.attrib.items():
            label = etree.QName(key).localname.lower()
            check(not (label in ("hide", "hidden", "ishidden", "hidecontent") and value.lower() in ("true", "1")),
                  SHAPE, 422)
            # An RDF class identifier describes the package part and is not a file reference.
            if (name == "META-INF/container.rdf" and element.tag == RDF + "type" and key == RDF + "resource"
                    and re.fullmatch(r"https?://www\.hancom\.co\.kr/hwpml/\d+/meta/pkg#[A-Za-z]+", value)):
                continue
            if label in ("href", "src", "target", "path", "link", "url", "uri", "resource", "about", "full-path",
                         "binaryitemidref", "filename", "filepath"):
                check(not re.match(r"(?i)(?:[a-z]+:|[/\\]|.*\.\.[/\\])", value.strip()), SHAPE, 422)
            if label in ("external", "isexternal"):
                check(value.lower() in ("false", "0"), SHAPE, 422)
            if tag == "style" and name == "Contents/header.xml" and label in ("name", "engname"):
                # The references to styles use numeric IDs. Only replace custom
                # display names, which may contain personal or project names.
                if value and value not in _builtin_style_names()[label]:
                    number = element.get("id", "")
                    check(re.fullmatch(r"[0-9]{1,10}", number), SHAPE, 422)
                    element.set(key, ("스타일 " if label == "name" else "Style ") + number)
            if label in ("author", "creator", "lastsavedby", "comment", "description", "alt", "tooltip",
                         "filename", "filepath", "title", "metatag", "createdby", "lastmodifiedby",
                         "company", "organization", "username", "userid", "email", "owner") or (
                    tag == "package" and label in ("id", "unique-identifier")) or (
                    label == "name" and tag in ("pic", "img", "tc", "tbl", "fieldBegin", "rect",
                                                "container", "subList", "item")):
                element.set(key, "")
    if name.startswith("Contents/section"):
        _fixed_text(root, fixed)
    else:
        _numbering_text(root, fixed)
    if name == "Contents/header.xml":
        template_fill.normalize_empty_bullets(root)
    clean = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    check(not CONTACT.search(clean.decode()), "editor_shared_form_private", 422)
    return clean


# A pinned preview or save must reproduce the exact hash already reviewed.
_PINNED = object()

# A private browser job can supply decoded pixels for the exact same JPEG.
# Never bypass the source checks, visibility decision or inward rounding below.
jpeg_decoder = ContextVar("jpeg_decoder", default=None)


def _views(src, info, views, start, omit, limits, previews):
    """Read one raster at most once, and charge every distinct output."""
    if all(i in omit for i in range(start, start + len(views))):
        for frame, ident in views.items():
            yield frame, ident, None
        return
    data = src.read(info)
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "BMP", "GIF"]) as image:
        _check_image(image, previews, True, limits)
        decode = jpeg_decoder.get()
        pixels = decode(data, image.size) if decode and image.format == "JPEG" else None
        for index, (frame, ident) in enumerate(views.items(), start):
            if index in omit:
                yield frame, ident, None
                continue
            try:
                box = frame.pixels(image.size) if frame else (0, 0, *image.size)
            except ValueError:
                yield frame, ident, None
                continue
            limits[1] -= (box[2] - box[0]) * (box[3] - box[1])
            check(limits[1] >= 0, "editor_template_image_budget", 413)
            yield frame, ident, raster.clean(pixels or image, box if frame else None)


def _selection(paths, exclude, review, automatic):
    frames = [(path, frame) for path, views in paths.items() for frame in views]
    manual = [i for i, (path, frame) in enumerate(frames)
              if isinstance(frame, raster.LegacyClip) and frame.alternate_order and path not in automatic]
    for indices in (exclude, () if review is _PINNED else review):
        check(isinstance(indices, (list, tuple)) and len(indices) <= len(frames)
              and all(type(i) is int and 0 <= i < len(frames) for i in indices)
              and len(set(indices)) == len(indices), "editor_input", 422)
    omit = set(exclude)
    if review is not _PINNED:
        check(set(review) <= set(manual) - omit, "editor_input", 422)
        omit.update(set(manual) - set(review))
    return manual, omit


def prepare(raw, layout, *, exclude=(), review=()) -> tuple[bytes, dict, dict]:
    """Only static HWPX documents with explicitly confirmed input positions."""
    return _package(raw, layout, exclude, review)


def protect_pictures(raw):
    """Sanitize a personal template *before* filling. Keep its own text and fields."""
    with ZipFile(BytesIO(raw)) as src:
        if not any(i.filename.startswith(("BinData/", "Preview/")) or i.filename == "META-INF/rhwp-hwp5-origin"
                   for i in template_fill.checked_entries(src)):
            return raw, {}
    data, _, info = _package(raw, None, (), ())
    return data, info


def _picture_xml(name, data, artwork):
    # No field flattening or text redaction here. An author's private document
    # may contain real contact details and is never a grant to share a skill.
    root = _xml(data)
    for element in list(root.iter()):
        tag = etree.QName(element).localname
        _references(name, element, tag, *artwork)
        if tag in ("shapeComment", "metaTag") or (name == "Contents/content.hpf" and
                tag.lower() in ("creator", "author", "lastmodifiedby", "meta", "description", "title")):
            element.clear()
        elif tag in ("pic", "img"):
            for key in ("name", "alt", "description", "title", "filename", "filepath"):
                element.attrib.pop(key, None)
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True)


def _package(raw, layout, exclude, review):
    pictures_only = layout is None
    if pictures_only:
        layout = {"slots": {}, "blankVectors": True}
    slots = layout["slots"]
    mapping: dict = dict(slots=slots, properties={key: {k: v for k, v in rule.items()
        if (k, v) != ("missing", "original")} for key, rule in layout.get("properties", {}).items()})
    flow = next((key for key, rule in mapping["properties"].items() if rule.get("overflow")), None)
    output = BytesIO()
    fixed, images, mapped = [], [], set()
    budget, pixels = [layout_map.LIMIT], [MAX_PIXELS, MAX_PIXELS]
    blank_vectors = layout.get("blankVectors") is True
    if layout.get("fitPlacement") is True:
        mapping["fit_placement"] = True
    skipped, hidden, cropped, image_pixels = [], [], [], []
    restored = []
    try:
        with ZipFile(BytesIO(raw)) as src, ZipFile(output, "w") as dst:
            entries = list(template_fill.checked_entries(src))
            layout_map.checked_sections(entries)
            artwork, ambiguous, automatic = _artwork(src, entries, blank_vectors=blank_vectors)
            paths = artwork[1]
            manual, omit = _selection(paths, exclude, review, automatic)
            for info in entries:
                name = info.filename
                if name.startswith("Preview/") or name == "META-INF/rhwp-hwp5-origin" or info.is_dir():
                    continue
                vector = blank_vectors and VECTOR.fullmatch(name)
                check(FILES.fullmatch(name) or IMAGE.fullmatch(name) or vector, SHAPE, 422)
                if IMAGE.fullmatch(name) or vector:
                    if name not in paths:
                        continue
                    if vector or name in ambiguous:
                        omit.add(len(images))
                        (skipped if vector else hidden).append(len(images))
                    for frame, ident, clean in _views(src, info, paths[name], len(images), omit, pixels, images):
                        if clean is None:
                            if len(images) not in omit:
                                hidden.append(len(images))
                            clean = Image.new("RGBA", (1, 1))
                        elif name in automatic:
                            restored.append(len(images))
                        elif frame:
                            cropped.append(len(images))
                        image_pixels.append(clean.width * clean.height)
                        if pictures_only:
                            encoded = raster.png(clean)
                            images.append("")  # count towards the same image limits, without a preview
                        else:
                            encoded = _encode(clean, images)
                        dst.writestr(_entry(f"BinData/{ident}.png"), encoded, compresslevel=1)
                        check(output.tell() <= template_fill.LIMIT, "editor_size", 413)
                    continue
                elif pictures_only and name != "mimetype":
                    data = _picture_xml(name, src.read(info), artwork)
                elif name != "mimetype":
                    data = _clean_xml(name, src.read(info), slots, fixed, mapped, artwork=artwork,
                                      clear_other=layout.get("clearOtherText") is True, budget=budget, flow=flow,
                                      properties=mapping["properties"])
                else:
                    data = src.read(info)
                    check(data == b"application/hwp+zip", SHAPE, 422)
                # Replace archive comments, entry attributes and timestamps.
                dst.writestr(_entry(name), data, compresslevel=1 if name != "mimetype" else None)
                check(output.tell() <= template_fill.LIMIT, "editor_size", 413)
    except (BadZipFile, etree.XMLSyntaxError, OSError, ValueError, RuntimeError, Image.DecompressionBombError) as e:
        raise HTTPException(422, SHAPE) from e
    check(mapped == slots.keys(), SHAPE, 422)
    review_text = "\n".join(fixed)
    check(len(review_text) <= MAX_TEXT, "editor_size", 413)
    _check_text(dump(mapping))
    content = output.getvalue()
    check(len(content) <= template_fill.LIMIT, "editor_size", 413)
    # Image re-encoding may grow the expanded archive above the reader's
    # separate limit even if the final download still fits the wire budget.
    with ZipFile(output) as completed:
        list(template_fill.checked_entries(completed))
    if pictures_only:
        return content, {}, {"protectedPictures": len(images), "omittedPictures": len(set(hidden + skipped) | omit),
                             "croppedPictures": len(cropped) + len(restored)}
    checksum = digest(content)
    meta = dict(id=fingerprint([checksum, mapping]), sha256=checksum, fields=len(slots), bytes=len(content))
    details: dict = dict(meta=meta, **_details(mapping, review_text, images))
    if sum(image_pixels) > EDITOR_TOTAL_PIXELS or any(n > EDITOR_IMAGE_PIXELS for n in image_pixels):
        details["overLimitPixels"] = image_pixels
    if restored:
        details["restoredPictures"] = restored
    if manual:
        details["reviewPictures"] = manual
    if hidden:
        details["blankCrops"] = hidden
    if cropped:
        details["croppedPictures"] = cropped
    if skipped:
        details["blankVectors"] = skipped
    return content, mapping, details


def _details(mapping, fixed, images) -> dict:
    settings = [{k: v for k, v in rule.items() if k in ("prefix", "suffix", "headings", "listLabel", "endMark")}
                for rule in mapping["properties"].values()]
    return dict(fixed=fixed, images=images, fields=list(dict.fromkeys(mapping["slots"].values())),
                properties=[rule for rule in settings if rule],
                **({"includeLead": True} if any(r.get("lead") in ("unmapped", "marked", "hanging")
                                               for r in mapping["properties"].values()) else {}),
                **({"fitPlacement": True} if mapping.get("fit_placement") else {}))


def _entry(name):
    info = ZipInfo(name)
    info.compress_type = ZIP_STORED if name == "mimetype" else ZIP_DEFLATED
    return info
