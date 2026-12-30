"""Display-only details, after the turn and exact file have been authorized."""
import base64
import io
import posixpath
import re
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from PIL import Image

from .extraction import _xml, _XmlBudget
from .objects import open_verified

REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def article_heading(text):
    """The empty string is a section boundary. Never promote a bare cross-reference."""
    text = text.strip()
    if text.startswith(("별표", "별지", "붙임", "부록")):
        return ""
    appendix = re.fullmatch(r"(부칙(?:\s*제\s*\d+\s*항)?)(?:\s+[^.。]{1,48})?", text)
    if appendix:
        return appendix[1]
    match = re.match(r"^(제\s*\d+\s*조(?:의\d+)?)\s*(?:$|\([^)\n]{1,64}\))", text)
    if match:
        return match[1]
    plain = re.fullmatch(r"(제\s*\d+\s*조(?:의\d+)?)\s+[^.。\n]{1,48}", text)
    if plain:
        return plain[1]
    # A mention in prose, e.g. “제8조에 따라 …”, is not a heading.
    return None


def article(db, source, n):
    for row in db.execute(
        "SELECT body FROM blocks WHERE source=? AND n<=? ORDER BY n DESC LIMIT 40", (source, n)
    ):
        label = article_heading(row[0])
        if label is not None:
            return label or None
    return None


def article_labels(passages):
    """Label only contiguous, full body blocks already in the authorized excerpt."""
    current = previous = None
    for part in passages:
        n = part.get("n")
        if previous is None or n != previous + 1:
            current = None
        previous = n if isinstance(n, int) else None
        if part.get("cell") or part.get("span") or "body" not in part:
            current = None
        else:
            label = article_heading(part["body"])
            if label is not None:
                current = (label, n) if label else None
        if current and previous is not None and previous - current[1] >= 40:
            current = None
        yield current[0] if current else None


def _targets(z, part, budget):
    folder, name = posixpath.split(part)
    rels = _xml(z, f"{folder}/_rels/{name}.rels", budget)
    return {
        link.get("Id"): posixpath.normpath(posixpath.join(folder, link.get("Target", ""))).lstrip("/")
        for link in rels if link.get("Id") and link.get("TargetMode", "Internal") == "Internal"
    }


def slide_details(path, location, expected):
    """Use actual presentation order. Show bounded raster evidence, never fetch external URLs."""
    images = []
    details: dict[str, object] = {"slides": images}
    try:
        with open_verified(path, expected) as original, ZipFile(original) as z:
            budget = _XmlBudget()
            part = "ppt/presentation.xml"
            slides = _targets(z, part, budget)
            listing = _xml(z, part, budget).find("{*}sldIdLst")
            if listing is None:
                return details
            for page, entry in enumerate(listing, 1):
                slide = slides.get(entry.get(REL+"id"), "")
                if not re.fullmatch(r"ppt/slides/slide\d+\.xml", slide):
                    continue
                if location != "file":
                    if not location.startswith(slide+"/"):
                        continue
                    details["slideNumber"] = page
                elif page > 16:
                    break
                if "ppt/slides/_rels/"+posixpath.basename(slide)+".rels" not in z.NameToInfo:
                    continue
                targets = _targets(z, slide, budget)
                seen = set()
                for blip in _xml(z, slide, budget).iterfind(".//{*}blip"):
                    item = targets.get(blip.get(REL+"embed"), "")
                    if item in seen or not re.fullmatch(r"ppt/media/[^/]+\.(png|jpe?g)", item, re.I):
                        continue
                    seen.add(item)
                    if item not in z.NameToInfo or z.getinfo(item).file_size > 500000:
                        continue
                    raw = z.read(item)
                    with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG"]) as im:
                        if im.width * im.height > 16000000:
                            continue
                        im.verify()
                        images.append(dict(page=page, mime="image/png" if im.format=="PNG" else "image/jpeg", data=base64.b64encode(raw).decode()))
                    if len(images) == 4:
                        return details
    except (KeyError, ValueError, OSError, BadZipFile, ParseError, Image.DecompressionBombError, SyntaxError, RuntimeError):
        pass  # Preview is optional. Preserve access to the cited text.
    return details
