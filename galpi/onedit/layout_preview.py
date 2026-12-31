"""Map editable HWPX positions to lines from the pinned Onedit renderer."""
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
import lxml.etree as etree
from PIL import Image

from . import layout_map, weekly
from .policy import check, exact, sha
from .template_fill import checked_entries, compatible_asset


def address(root, paragraph, index):
    """Follow only direct section paragraphs and table cell sublists.

    A drawing or a header can have its own list. Never guess its address
    from similar text elsewhere in the document.
    """
    path = []
    while paragraph.getparent() is not root:
        ancestors = list(paragraph.iterancestors())[:6]
        if [etree.QName(x).localname for x in ancestors] != ["subList", "tc", "tr", "tbl", "run", "p"]:
            return None
        sub, cell, _, table, _, parent = ancestors
        if parent not in index:
            # The renderer counts section properties as a control before the first table.
            controls = (x for run in parent.findall("{*}run") for x in run
                        if etree.QName(x).localname != "t")
            index[parent] = {node: i for i, node in enumerate(controls)}
        if table not in index:
            index[table] = {tc: i for i, tc in enumerate(table.findall("{*}tr/{*}tc"))}
        if sub not in index:
            index[sub] = {p: i for i, p in enumerate(sub.findall("{*}p"))}
        if table not in index[parent] or cell not in index[table] or paragraph not in index[sub]:
            return None
        path.append([index[parent][table], index[table][cell], index[sub][paragraph]])
        paragraph = parent
    return [index[root][paragraph], *reversed(path)]


def prepare(raw, root, *, omit_thumbnail=False):
    positions, resized = [], []
    total = 0
    with ZipFile(BytesIO(raw)) as src, ZipFile(root/"input.hwpx", "w") as dst:
        entries = list(checked_entries(src))
        layout_map.checked_sections(entries)
        for info in entries:
            name = info.filename
            if omit_thumbnail and name == "Preview/PrvImage.png":
                continue  # Render from the actual sections, not the stale shell preview.
            data = compatible_asset(name, src.read(info), resized)
            if m := re.fullmatch(r"Contents/section(\d+)\.xml", name):
                section = int(m[1])
                xml = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
                check(not xml.getroottree().docinfo.doctype, "editor_template", 422)
                # A large table used to rescan all sibling cells once per paragraph.
                index = {xml: {p: i for i, p in enumerate(xml.findall("{*}p"))}}
                for p, item in layout_map.targets(xml, section, details=False):
                    total += 1
                    check(total <= layout_map.LIMIT, "editor_template_positions", 413)
                    addr = address(xml, p, index)
                    if addr is not None:
                        text = layout_map.paragraph_text(p)
                        positions.append([[section, *addr], item["id"], text])
                index.clear()
            dst.writestr(info, data)
    (root/"positions.json").write_text(json.dumps(positions, ensure_ascii=False), encoding="utf8")
    return len(resized)


def preview(bridge, owner, data):
    exact(data, "handle sha256 page" + "".join(" " + k for k in ("through", "flattenField", "pictureBounds") if k in data))
    compare = data.get("pictureBounds", False)
    check(type(compare) is bool, "editor_input", 422)
    page = data["page"]
    check(type(page) is int and page >= 0, "editor_input", 422)
    fingerprint = sha(data["sha256"])

    def original():
        with bridge.store.db() as db:
            raw, current = layout_map.read_source(bridge.store, db, owner, data["handle"], data.get("through") is not None)
            check(current == fingerprint, "editor_changed", 409)
            return raw

    check(weekly._SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        raw = original()
        with TemporaryDirectory(prefix="galpi-layout-") as temp:
            root = Path(temp)
            resized = prepare(layout_map.scoped(raw, data.get("through"), data.get("flattenField", False)), root)
            weekly._engine(bridge.assets, root)
            (root/"preview.mjs").write_bytes(Path(__file__).with_suffix(".mjs").read_bytes())
            result = weekly._worker(root, "preview.mjs", str(page), *(["pictures"] if compare else []))
        original()  # Recheck ownership and version after rendering.
        return dict(result, resized=resized)
    except (BadZipFile, OSError, ValueError, RuntimeError, TypeError, etree.XMLSyntaxError,
            Image.DecompressionBombError):
        raise HTTPException(422, "editor_template") from None
    finally:
        weekly._SLOTS.release()
