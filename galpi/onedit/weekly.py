"""Combine the owner's submitted HWPX editions locally, without a model or a new store."""
from base64 import b64encode
from dataclasses import dataclass
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from fastapi import HTTPException
from PIL import Image

from galpi.backend.extraction import MAX_ARCHIVE, MAX_UPLOAD, _XmlBudget, _tag, _xml
from galpi.backend.store import digest
from ..workspace import label, linked
from .policy import check, exact, ident, record, sha
from .review import EDITOR_BYTES
from .tools import installed

_SLOTS = BoundedSemaphore(2)


def excerpted_submissions(items, editions):
    """Return one-based positions only. Inspect the current turn's trusted attachment
    envelope, never earlier turns, tool responses or content inside the user's text.
    """
    from galpi.core.context import BOUNDARY
    parts = next((item.get("content") for item in reversed(items) if item.get("role") == "user"), None)
    whole = set()
    if isinstance(parts, list) and len(parts) >= 3:
        # DocumentExchange has the host guide and the actual request at the end.
        header = parts[0].get("text", "")
        if header.startswith(BOUNDARY):
            for row in json.loads(header[len(BOUNDARY):]):
                count = row.get("blocks")
                if count and len(row.get("passages", ())) == count:
                    whole.add((row.get("source"), row.get("version")))
    return [i for i, e in enumerate(editions, 1) if (e["id"], e["version"]) not in whole]


def _editions(store, owner, files, workspace, session, cover=None):
    with store.db() as db:
        db.execute("BEGIN")
        if session:
            from ..web_access import identify
            check(identify(db, session) == owner.partition("-")[2], "editor_access_changed")
        user = db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()
        check(user, "editor_access_changed")
        entries = files
        if cover is not None:
            # A saved cover is a separate edition. It must originate from
            # this exact ordered submission set, not another report or branch.
            exact(cover, "turn id version")
            linked_turn = db.execute(
                """SELECT t.attachments, t.receipts FROM turns t JOIN galpi_file_links l ON l.turn=t.id
                   WHERE t.id=? AND t.owner=? AND t.status='completed' AND l.source=?""",
                (ident(cover["turn"]), owner, ident(cover["id"]))).fetchone()
            check(linked_turn, "editor_weekly_cover", 409)
            matches = [(r.get("writingSkill") or {}) for r in json.loads(linked_turn["receipts"])]
            check(any(w.get("key") == "weekly-compilation" and w.get("submissions") == files for w in matches),
                  "editor_weekly_cover", 409)
            entries = [dict(id=cover["id"], version=cover["version"]), *files]
        editions = []
        for entry in entries:
            exact(entry, "id version")
            sid = ident(entry["id"])
            row = record(db, owner, sid)
            space = linked(db, sid)
            check(space in ("", workspace), "different_work_scope")
            check(type(entry["version"]) is int and row["version"] == entry["version"],
                  "editor_weekly_changed", 409)
            # A personal HWPX may contain only layout or pictures. Merging
            # checks original bytes and rendering, not searchable passages.
            eligible = row["status"] in ("extracted", "partial") or (
                row["status"] == "empty" and cover is None)
            check(eligible and row["name"].lower().endswith(".hwpx"),
                  "editor_weekly_file", 422)
            editions.append((sid, sha(row["hash"]), space, row["version"]))
        check(len({e[1] for e in editions}) == len(editions), "editor_weekly_duplicate", 422)
        if cover is not None:
            check(json.loads(linked_turn["attachments"]) == [e[0] for e in editions[1:]],
                  "editor_weekly_cover", 409)
        return user["epoch"], editions


class UnsupportedPart(ValueError):
    """A concrete element the compiler cannot preserve."""


@dataclass(frozen=True)
class _Picture:
    sha256: str


def _pictures(archive, names, budget):
    """Resolve local picture IDs to byte fingerprints, never to external resources."""
    media = {name for name in names if name.casefold().startswith("bindata/") and not name.endswith("/")}
    if not media:
        return {}
    pictures = {}
    seen = set()
    formats = {"png": ("PNG", "image/png"), "jpg": ("JPEG", "image/jpeg"), "jpeg": ("JPEG", "image/jpeg")}
    try:
        manifest = _xml(archive, "Contents/content.hpf", budget)
        for item in manifest.findall(".//{*}item"):
            key, path = item.get("id"), item.get("href", "")
            if not key or key in seen:
                raise UnsupportedPart("media")
            seen.add(key)
            if path not in media:
                continue
            if not re.fullmatch(r"BinData/[^/\\]+\.(?:png|jpe?g)", path, re.I):
                raise UnsupportedPart("media")
            fmt, mime = formats[path.rsplit(".", 1)[1].lower()]
            if item.get("media-type", "").lower() != mime or item.get("isEmbeded", "1") not in ("1", "true"):
                raise UnsupportedPart("media")
            check(archive.getinfo(path).file_size <= EDITOR_BYTES, "editor_weekly_size", 413)
            data = archive.read(path)
            with Image.open(BytesIO(data), formats=[fmt]) as image:
                check(max(image.size) <= 12288 and image.width * image.height <= 16777216,
                      "editor_weekly_size", 413)
                image.verify()
            pictures[key] = digest(data)
            media.remove(path)
    except (OSError, SyntaxError, Image.DecompressionBombError, KeyError, BadZipFile) as exc:
        raise UnsupportedPart("media") from exc
    if media:
        raise UnsupportedPart("media")
    return pictures


def _content(raw, sections=1, *, preserve_sections=False):
    """Independent read-only signature of paragraphs (including cells), text and spans.

    No HWPX parts are patched. Run boundaries and local style IDs can be remapped
    by the native importer. Each rendered page is compared separately in the worker.
    """
    check(len(raw) <= MAX_UPLOAD and 0 < sections <= 8000, "editor_weekly_size", 413)
    deadline = time.monotonic() + 50
    with ZipFile(BytesIO(raw)) as archive:
        check(len(archive.infolist()) <= 8000, "editor_weekly_size", 413)
        size = sum(f.file_size for f in archive.infolist())
        check(size <= MAX_ARCHIVE, "editor_weekly_size", 413)
        names = archive.namelist()
        if ({s for s in names if re.fullmatch(r"Contents/section\d+\.xml", s)}
                != {f"Contents/section{i}.xml" for i in range(sections)}
                or len(set(names)) != len(names) or any(s.casefold().startswith("scripts/")
                                                       and not s.endswith("/") for s in names)):
            raise ValueError
        budget = _XmlBudget()
        pictures = _pictures(archive, names, budget)
        referenced = set()
        sections_xml = (_xml(archive, f"Contents/section{i}.xml", budget) for i in range(sections))
        parts = []
        for index, item in enumerate(node for part in sections_xml for node in part.iter()):
            if index % 1024 == 0:
                check(time.monotonic() <= deadline, "editor_weekly_timeout", 413)
            tag = _tag(item)
            if tag in {"p", "tbl", "tr", "tc", "lineBreak", "tab", "nbSpace", "fwSpace", "hyphen"}:
                parts.append(tag)
            elif tag == "t" and (item.text or len(item)):
                parts.append((item.text or "", tuple((_tag(x), x.text, x.tail) for x in item)))
            elif tag in {"cellAddr", "cellSpan"}:
                parts.append((tag, tuple(sorted(item.attrib.items()))))
            elif tag == "pic":
                images = item.findall("{*}img")
                if len(images) != 1:
                    raise UnsupportedPart("media")
                ref = images[0].get("binaryItemIDRef")
                if ref not in pictures:
                    raise UnsupportedPart("media")
                referenced.add(ref)
                parts.append(_Picture(pictures[ref]))
            elif tag == "pageNum":
                raise UnsupportedPart("page_number")
            elif preserve_sections and tag in {"header","footer"}:
                parts.append(tag)
            elif tag in {"ole", "fieldBegin", "fieldEnd", "formObject", "trackChange",
                         "header", "footer", "footNote", "endNote", "script", "bookmark", "textart"}:
                raise ValueError
        if referenced != pictures.keys():
            raise UnsupportedPart("media")
        return size, parts


def _engine(assets, root):
    # Reuse exactly the two resources verified at startup. No downloads,
    # untrusted module paths or independently installed converter.
    for suffix, dest in (("rhwp.js", "engine.mjs"), ("rhwp_bg.wasm", "engine.wasm")):
        matches = [(name, data) for name, data in assets.items() if name.endswith("-"+suffix)]
        check(len(matches) == 1, "editor_weekly_runtime", 503)
        name, data = matches[0]
        check(name.endswith("/"+digest(data)+"-"+suffix), "editor_weekly_runtime", 503)
        (root/dest).write_bytes(data)
    (root/"weekly.mjs").write_bytes(Path(__file__).with_suffix(".mjs").read_bytes())


def _section_input(root, count):
    """Give the native exporter separate sections when one flow repaginates.

    Only an identical resource dictionary can share IDs. Copy section bytes
    verbatim into a temporary input. Never publish this intermediate package.
    """
    if count < 2:
        return False
    try:
        with ZipFile(root/"0.hwpx") as first, ZipFile(root/"sections.hwpx", "w") as package:
            header = first.read("Contents/header.xml")
            manifest = first.read("Contents/content.hpf")
            if (header.count(b'secCnt="1"') != 1 or manifest.count(b"</opf:manifest>") != 1
                    or manifest.count(b"</opf:spine>") != 1 or b'id="section0"' not in manifest):
                return False
            for name in first.namelist():
                if name not in ("Contents/header.xml", "Contents/content.hpf"):
                    package.writestr(name, first.read(name), first.getinfo(name).compress_type)
            items, refs = [], []
            for i in range(1, count):
                with ZipFile(root/f"{i}.hwpx") as source:
                    if source.read("Contents/header.xml") != header:
                        return False
                    path = f"Contents/section{i}.xml"
                    package.writestr(path, source.read("Contents/section0.xml"), ZIP_DEFLATED)
                    items.append(f'<opf:item id="section{i}" href="{path}" media-type="application/xml"/>')
                    refs.append(f'<opf:itemref idref="section{i}" linear="yes"/>')
            package.writestr("Contents/header.xml", header.replace(b'secCnt="1"', f'secCnt="{count}"'.encode()), ZIP_DEFLATED)
            manifest = manifest.replace(b"</opf:manifest>", "".join(items).encode()+b"</opf:manifest>")
            manifest = manifest.replace(b"</opf:spine>", "".join(refs).encode()+b"</opf:spine>")
            package.writestr("Contents/content.hpf", manifest, ZIP_DEFLATED)
        return True
    except (KeyError, BadZipFile, NotImplementedError):
        return False


def _run(root, count, with_cover, *, collection=False, sections=False, guide=False, preview=False, picture_mode=None):
    mode = "collection-cover" if collection and with_cover else "collection" if collection else "cover" if with_cover else "originals"
    if sections:
        mode = "collection-sections"
    if guide:
        mode = "guide"
    if preview:
        mode = "collection-cover-preview"
    return _worker(root, "weekly.mjs", str(count), mode, *([picture_mode] if picture_mode else []))


def _worker(root, script, *args):
    limit, node = shutil.which("prlimit", path=os.defpath), installed("node")
    check(limit and node, "editor_weekly_runtime", 503)
    command = [limit, "--cpu=40", "--fsize="+str(EDITOR_BYTES), "--core=0", "--nofile=96", "--", node,
               "--permission", "--allow-fs-read="+str(root), "--allow-fs-write="+str(root),
               "--disable-wasm-trap-handler", "--wasm-max-mem-pages=8192", "--max-old-space-size=320",
               "--no-experimental-fetch", script, *args]
    try:
        subprocess.run(command, cwd=root, check=True, timeout=50, env={"LANG": "C.UTF-8"},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return json.loads((root/"result.json").read_bytes())
    except (OSError, ValueError, subprocess.SubprocessError):
        raise HTTPException(422, "editor_weekly_worker") from None


def compile_weekly(bridge, owner, data, session=""):
    cover = data.get("cover") if type(data) is dict else None
    separate = type(data) is dict and data.get("mode") == "sections"
    exact(data, "files workspace mode" if separate else
          "files workspace cover" if cover is not None else "files workspace")
    files, scope = data["files"], data["workspace"]
    check(type(files) is list and len(files) >= 2 and type(scope) is str and len(scope) <= 200,
          "editor_weekly_file", 422)
    scope = label(scope)
    check(_SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        snapshot = _editions(bridge.store, owner, files, scope, session, cover)
        report = combine_sources(bridge, [fp for _,fp,_,_ in snapshot[1]], cover=cover is not None, preserve_sections=separate)
        check(snapshot == _editions(bridge.store, owner, files, scope, session, cover), "editor_weekly_changed", 409)
        return report
    except (ValueError, ParseError, KeyError, BadZipFile):
        raise HTTPException(409, "editor_weekly_integrity") from None
    except OSError:
        raise HTTPException(409, "editor_weekly_changed") from None
    finally:
        _SLOTS.release()


def cover_overflows(bridge, raw, first):
    """Only measured overflow warrants shortening an otherwise valid brief."""
    if not re.fullmatch(r"[0-9a-f]{64}", first) or not _SLOTS.acquire(blocking=False):
        return False
    try:
        with TemporaryDirectory(prefix="galpi-cover-") as temp:
            root = Path(temp)
            path = bridge.store.file_dir / first
            if len(raw) + path.stat().st_size > MAX_UPLOAD:
                return False
            original = path.read_bytes()
            if digest(original) != first or _content(raw)[0] + _content(original)[0] > MAX_ARCHIVE:
                return False
            _engine(bridge.assets, root)
            (root/"0.hwpx").write_bytes(raw)
            (root/"1.hwpx").write_bytes(original)
            return _run(root, 2, True, collection=True, preview=True).get("coverPages", 0) > 1
    except (OSError, ValueError, ParseError, BadZipFile, KeyError, HTTPException, UnsupportedPart):
        # The independent compilation reports unsupported documents. They
        # don't invalidate the original one-page report.
        return False
    finally:
        _SLOTS.release()


def _with_guide(root, guide, parts, size, expanded, pictures):
    mode, names = guide
    check(mode in ("index", "divider") and len(names) == len(parts), "editor_weekly_file", 422)
    (root/"guide.json").write_text(json.dumps(dict(mode=mode, names=names, pictures=pictures, remaining=MAX_UPLOAD-size)))
    plan = _run(root, len(parts), False, guide=True)
    check(not plan.get("error"), "editor_weekly_integrity", 422)
    counts = plan["counts"]
    index = mode == "index"
    ordered, pages = [], []
    for i, content in enumerate(parts):
        if not index or i == 0:
            lines = [names[i]]
            if index:
                start = plan["pages"] + 1
                lines = ["제출기관별 목차"]
                for name, count in zip(names, counts, strict=True):
                    lines.append(f"{start}쪽부터    {name}")
                    start += count
            expected = [item for line in lines for item in ("p", (line, ()))]
            path = root / f"guide{i}.hwpx"
            used, actual = _content(path.read_bytes())
            expanded += used
            check(expanded <= MAX_ARCHIVE, "editor_weekly_size", 413)
            check(actual == expected, "editor_weekly_integrity", 422)
            ordered.append((path, expected))
            pages.append(plan["pages"])
        ordered.append((root / f"{i}.hwpx", content))
        pages.append(counts[i])
    for i in reversed(range(len(ordered))):
        ordered[i][0].replace(root / f"{i}.hwpx")
    return [part for _, part in ordered], pages



def _grouped_collection(root, count, with_cover, parts, deadline):
    """Bound repeated whole-document layout. Only the final verified export may be published."""
    files, offset, total, expanded = [], 0, 0, 0
    step = 100
    groups = range(0, count, step)

    def stage(name):
        folder = root / name
        folder.mkdir()
        for asset in ("weekly.mjs", "engine.mjs", "engine.wasm"):
            os.link(root / asset, folder / asset)
        return folder

    final = stage("final")
    for index, start in enumerate(groups):
        check(time.monotonic() < deadline, "editor_weekly_worker", 422)
        folder = stage(f"part{index}")
        size = min(step, count - start)
        for i in range(size):
            os.link(root / f"{start+i}.hwpx", folder / f"{i}.hwpx")
        result = _run(folder, size, with_cover and start == 0, collection=True)
        if result.get("error"):
            if isinstance(result.get("failed"), int):
                result["failed"] += start
            if result.get("difference"):
                result["difference"]["mergedPage"] += offset
            return result
        data = (folder / "result.hwpx").read_bytes()
        used, content = _content(data)
        total += len(data)
        expanded += used
        check(total <= MAX_UPLOAD and expanded <= MAX_ARCHIVE, "editor_weekly_size", 413)
        check(len(result["files"]) == size and result["sha256"] == digest(data)
              and content == [x for part in parts[start:start+size] for x in part],
              "editor_weekly_integrity", 409)
        for row in result["files"]:
            files.append(dict(row, start=offset + row["start"]))
        offset += result["pages"]
        os.link(folder / "result.hwpx", final / f"{index}.hwpx")

    check(time.monotonic() < deadline, "editor_weekly_worker", 422)
    result = _run(final, len(groups), False, collection=True)
    if result.get("error"):
        # A batch number is not an institution. Name a source only when
        # the worker identifies its exact page in the final rendering.
        result["failed"] = None
        if detail := result.get("difference"):
            page = detail["mergedPage"]
            for i, row in enumerate(files):
                if row["start"] <= page < row["start"] + row["pages"]:
                    result["failed"] = i
                    detail["page"] = page - row["start"] + 1
                    break
        return result
    check(result["pages"] == offset and len(result["files"]) == len(groups),
          "editor_weekly_integrity", 409)
    os.link(final / "result.hwpx", root / "result.hwpx")
    return dict(result, files=files)


def combine_sources(bridge, fingerprints, *, cover=False, collection=False, guide=None, preserve_sections=False):
    """Caller owns the worker slot, authorization and immutable ordered snapshot."""
    # A collection lease lasts 150 seconds. Reserve a full 50-second worker
    # timeout plus time for integrity checks before starting another pass.
    deadline = time.monotonic() + 90
    with TemporaryDirectory(prefix="galpi-compile-") as temp:
        root = Path(temp)
        _engine(bridge.assets, root)
        size = expanded = 0
        section_count = 0
        parts = []
        for i, fp in enumerate(fingerprints):
            path = bridge.store.file_dir/fp
            size += path.stat().st_size
            try:
                check(size <= MAX_UPLOAD, "editor_weekly_size", 413)
                raw = path.read_bytes()
                check(digest(raw) == fp, "editor_weekly_changed", 409)
                if preserve_sections:
                    with ZipFile(BytesIO(raw)) as archive:
                        n=sum(bool(re.fullmatch(r"Contents/section[0-9]+\.xml", k)) for k in archive.namelist())
                    used, content = _content(raw, n, preserve_sections=True)
                    section_count += n
                else:
                    used, content = _content(raw)
                expanded += used
                check(expanded <= MAX_ARCHIVE, "editor_weekly_size", 413)
            except HTTPException as exc:
                if collection:
                    return {"failed": i, "error": exc.detail, "files": []}
                raise
            except UnsupportedPart as exc:
                return {"failed": i, "error": str(exc), "files": []}
            except (ValueError, ParseError, KeyError, BadZipFile):
                return {"failed": i, "error": "structure", "files": []}
            parts.append(content)
            (root/f"{i}.hwpx").write_bytes(raw)
        pictures = any(isinstance(part, _Picture) for content in parts for part in content)
        pages = None
        if guide:
            parts, pages = _with_guide(root, guide, parts, size, expanded, pictures)
        expected = [item for part in parts for item in part]
        count = len(parts)
        sections = 1
        if preserve_sections or pictures:
            module=Path(__file__).with_name("append-checked-hwpx.mjs")
            (root/module.name).write_bytes(module.read_bytes())
        if preserve_sections:
            sections = section_count
            report=_worker(root,"weekly.mjs",str(count),"checked-sections")
        elif pictures:
            # 2.2.27 can reopen up to 128 HWPX sections. Pack only larger sets of guides.
            divider = guide and guide[0] == "divider" and count > 128
            sections = count // 2 + 1 if divider else count
            report = _run(root, count, cover, collection=collection,
                          picture_mode="picture-dividers" if divider else "pictures")
        elif collection and 100 < count <= 501:
            report = _grouped_collection(root, count, cover, parts, deadline)
        else:
            report = (_run(root,count,cover,collection=True) if collection
                      else _run(root,count,cover))
        if (collection and not pictures and not cover and report.get("error") in ("pagination", "render", "spacing")
                and time.monotonic() < deadline and _section_input(root, count)):
            retry = _run(root, count, False, collection=True, sections=True)
            if not retry.get("error"):
                report, sections = retry, count
        if not report.get("error"):
            out = (root/"result.hwpx").read_bytes()
            check(len(report["files"]) == count and digest(out) == report["sha256"]
                  and (pages is None or pages == [row["pages"] for row in report["files"]])
                  and (not cover or report["files"][0]["pages"] == 1)
                  and _content(out, sections, preserve_sections=preserve_sections)[1] == expected, "editor_weekly_integrity", 409)
            report["hwpx"] = out if collection else b64encode(out).decode("ascii")
    return report
