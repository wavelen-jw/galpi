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
from .template_fill import checked_entries, compatible_image


def address(root, paragraph):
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
        controls = [x for run in parent.findall("{*}run") for x in run
                    if etree.QName(x).localname not in ("t", "secPr")]
        cells = table.findall("{*}tr/{*}tc")
        if table not in controls or cell not in cells:
            return None
        path.append([controls.index(table), cells.index(cell), sub.findall("{*}p").index(paragraph)])
        paragraph = parent
    return [root.findall("{*}p").index(paragraph), *reversed(path)]


def prepare(raw, root):
    positions, resized = [], []
    total = 0
    with ZipFile(BytesIO(raw)) as src, ZipFile(root/"input.hwpx", "w") as dst:
        for info in checked_entries(src):
            name = info.filename
            data = compatible_image(name, src.read(info), resized)
            if m := re.fullmatch(r"Contents/section(\d+)\.xml", name):
                section = int(m[1])
                xml = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
                check(not xml.getroottree().docinfo.doctype, "editor_template", 422)
                for p, item in layout_map.targets(xml, section):
                    total += 1
                    check(total <= layout_map.LIMIT, "editor_size", 413)
                    addr = address(xml, p)
                    if addr is not None:
                        text = "".join(t.text or "" for t in p.findall("{*}run/{*}t"))
                        positions.append([[section, *addr], item["id"], text])
            dst.writestr(info, data)
    (root/"positions.json").write_text(json.dumps(positions, ensure_ascii=False), encoding="utf8")
    return len(resized)


def preview(bridge, owner, data):
    exact(data, "handle sha256 page")
    page = data["page"]
    check(type(page) is int and page >= 0, "editor_input", 422)
    fingerprint = sha(data["sha256"])

    def original():
        with bridge.store.db() as db:
            raw, current = layout_map.read_source(bridge.store, db, owner, data["handle"])
            check(current == fingerprint, "editor_changed", 409)
            return raw

    check(weekly._SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        raw = original()
        with TemporaryDirectory(prefix="galpi-layout-") as temp:
            root = Path(temp)
            resized = prepare(raw, root)
            weekly._engine(bridge.assets, root)
            (root/"preview.mjs").write_bytes(Path(__file__).with_suffix(".mjs").read_bytes())
            result = weekly._worker(root, "preview.mjs", str(page))
        original()  # Recheck ownership and version after rendering.
        return dict(result, resized=resized)
    except (BadZipFile, OSError, ValueError, RuntimeError, TypeError, etree.XMLSyntaxError,
            Image.DecompressionBombError):
        raise HTTPException(422, "editor_template") from None
    finally:
        weekly._SLOTS.release()
