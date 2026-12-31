"""A single local document for one dedicated worker, with no network or account APIs."""
import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fastapi import HTTPException
from PIL import Image

from galpi.onedit import raster, share_form
from galpi.onedit.policy import check

from . import document, pictures
from galpi import form_portable as portable


_source = None
_gallery = None
_job = None
_pixels = {}


def decoded(data, size):
    image = _pixels.get(sha256(data).digest())
    return image if image is not None and image.size == size else None


def upright(image):
    # A second orientation tag or a rotated image could expose the wrong edge
    # of a crop. Leave these to the original, orientation-neutral decoder.
    tags = [payload for marker, payload in image.applist
            if marker == "APP1" and payload.startswith(b"Exif")]
    return not tags or (len(tags) == 1 and tags[0].startswith(b"Exif\0\0")
                        and image.getexif().get(274, 1) == 1)


async def prime(decode):
    """Bounded cache of static JPEGs for the current worker only."""
    if not _source:
        return
    from pyodide.ffi import to_js
    # Keep headroom for print artwork even after photographs exhaust the RGB cache.
    large = {}
    budgets = {"RGB": 12_000_000, "CMYK": 4_000_000}
    with ZipFile(BytesIO(_source[1])) as src:
        for info in sorted(src.infolist(), key=lambda entry: entry.file_size):
            if not share_form.IMAGE.fullmatch(info.filename) or info.file_size > 12*1024**2:
                continue
            if len(_pixels) >= share_form.MAX_IMAGES:
                break
            try:
                data = src.read(info)
                if not data.startswith((b"\xff\xd8", b"\x89PNG")):
                    continue
                with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as image:
                    w, h = image.size
                    if (max(w,h)>4096 and 4_000_000 < w*h <= 64_000_000
                            and not getattr(image, "is_animated", False)):
                        if image.getexif().get(274,1)==1 and (image.format=="PNG" or upright(image)):
                            large[info.filename] = (image.format.lower(), w, h)
                        continue
                    if image.format != "JPEG" or len(data)>4*1024**2 or sha256(data).digest() in _pixels:
                        continue
                    if (image.mode not in budgets or w*h > min(budgets[image.mode], 4_000_000)
                            or max(w,h) > 4096 or not upright(image)):
                        continue
                    budgets[image.mode] -= w*h
                    rgba = await decode(to_js(data), w, h, image.mode == "CMYK")
                    if rgba is not None:
                        _pixels[sha256(data).digest()] = Image.frombytes("RGB", (w,h), bytes(rgba.to_py()), "raw", "RGBX")
            except Exception:
                # The normal decoder still validates the file when requested.
                continue
    return large


def clear_job():
    """Drop the in-memory files as soon as the renderer has read them."""
    global _job
    if _job is not None:
        _job.cleanup()
        _job = None


def _response(fn, *args):
    clear_job()
    try:
        return json.dumps(fn(*args), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    except HTTPException as exc:
        error = dict(status=exc.status_code, detail=exc.detail)
    except Exception:
        # Never expose filenames, original text, library diagnostics or stack traces.
        error = dict(status=422, detail="editor_template")
    clear_job()
    return json.dumps(error)


_example_handles = set()


def _open(raw, keep_json):
    global _source, _gallery
    if keep_json is None:
        _source = _gallery = None
        _pixels.clear()
    if hasattr(raw, "to_py"):
        raw = raw.to_py()
    check(0 < len(raw) <= document.MAX, "editor_size", 413)
    option = json.loads(keep_json or "null")
    raw = bytes(raw)
    packet = None
    if isinstance(option,dict):
        from galpi.form_packet import split
        try:
            try:
                raw,packet=split(raw,option.get("bounds"))
            except HTTPException as exc:
                # A vector in an example can block the package derivation.
                # Retry after the ordinary local artwork/privacy filter only.
                if exc.detail!=share_form.SHAPE:
                    raise
                filtered,_=document.prepare_source(raw,vectors=False,selection={"keep":None})
                check(filtered!=raw,"editor_template_positions",422)
                raw,packet=split(filtered,option.get("bounds"))
        except Exception:
            check(not option.get("bounds"),"editor_template_positions",422)
            packet={"failed":True}
        option=None
    selection = {"keep":option}
    data, details = document.prepare_source(raw, vectors=False, selection=selection)
    if selection.get("items") and not details.get("frontOnly"):
        details["pictures"] = selection["items"]
        details["applied"] = selection["keep"] is not None
        _gallery = (raw, selection["gallery"], selection["selected"])
    else:
        _gallery = None
    _pixels.clear()
    _options(data, details)
    handle = "local-" + secrets.token_hex(24)
    _source = (handle, data, sha256(data).hexdigest())
    if packet:
        details["packet"]=packet
        if packet.get("removedFigures"):
            _example_handles.clear()
            _example_handles.add(handle)
        if not packet.get("whole") and not packet.get("failed") and len(data)<=8*1024**2:
            details["preview"]=base64.b64encode(data).decode()
    return dict(handle=handle, **details)


async def preview_picture(index, large, decode, jpeg):
    """Return only clean, visible pixels from this worker's original file."""
    from pyodide.ffi import to_js
    try:
        if not _gallery or not 0 <= index < len(_gallery[1]):
            return ""
        raw, entries, _ = _gallery
        name, frame = entries[index]
        if frame is False:
            return ""
        limit = 1600 if large else 480
        with ZipFile(BytesIO(raw)) as src:
            entry = src.getinfo(name)
            if pictures.BMP.fullmatch(name) and entry.file_size > 12*pictures.MB:
                if frame:
                    return ""
                data = pictures.bitmap(src, entry)
            elif entry.file_size <= 36*pictures.MB:
                data = src.read(name)
            else:
                return ""
        if share_form.VECTOR.fullmatch(name):
            png = await decode(to_js(data), name.rsplit(".", 1)[1].lower())
            if png is None or png.byteLength > 16*pictures.MB:
                return ""
            data = bytes(png.to_py())
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "BMP", "GIF"]) as image:
            w, h = image.size
            if w*h > 64_000_000 or getattr(image, "is_animated", False):
                return ""
            if image.format == "JPEG" and not upright(image):
                return ""
            if not frame and image.format in ("JPEG", "PNG") and (image.format == "JPEG" or w*h > 4_000_000):
                png = await decode(to_js(data), image.format.lower(), w, h, limit)
                if png is None:
                    return ""
                with Image.open(BytesIO(bytes(png.to_py())), formats=["PNG"]) as scaled:
                    result = raster.clean(scaled)
            else:
                if w*h > 12_000_000:
                    return ""
                box = frame.pixels(image.size) if frame else None
                if image.format == "JPEG":
                    pixels = await jpeg(to_js(data), w, h, image.mode == "CMYK")
                    if pixels is None:
                        return ""
                    image = Image.frombytes("RGBA", (w,h), bytes(pixels.to_py()))
                result = raster.clean(image, box)
            result.thumbnail((limit, limit))
            return "data:image/png;base64," + base64.b64encode(raster.png(result)).decode("ascii")
    except Exception:
        # Unknown crop, unsupported codec or resource limit. Never show uncut bytes.
        return ""


def _options(data, details):
    if details.get("unconvertedVectors") and not details.get("frontOnly"):
        try:
            details["choices"] = pictures.replaceable(data)
        except Exception:
            # Complex packages can still use the existing front-only workflow.
            details["choices"] = []


def _png(raw, *, automatic=False):
    with Image.open(BytesIO(raw), formats=["PNG"]) as image:
        check(not image.is_animated and image.width*image.height <= 4_000_000 and max(image.size)<=4096,
              "editor_template_pixels", 413)
        cleaned = raster.clean(image)
        if automatic and "A" in cleaned.getbands():
            check(cleaned.getchannel("A").getbbox(), "editor_template", 422)
        return raster.png(cleaned)


async def convert_artwork(opened_json, decode, large=None):
    """Convert eligible pictures serially. Commit one checked package or keep the original."""
    global _source
    from pyodide.ffi import to_js
    opened = json.loads(opened_json)
    large = large or {}
    if opened.get("frontOnly") or not (large or opened.get("unconvertedVectors")):
        return opened_json
    handle, raw, _ = _source
    replacements = {}
    remaining = 16*1024**2
    try:
        with ZipFile(BytesIO(raw)) as src:
            pixel_budget = 120_000_000
            for name in pictures.replaceable(raw, crops=True, extra=large)[:share_form.MAX_IMAGES]:
                if src.getinfo(name).file_size > 36*1024**2:
                    continue
                try:
                    if name in large:
                        fmt, w, h = large[name]
                        if w*h > pixel_budget:
                            continue
                        pixel_budget -= w*h
                        png = await decode(to_js(src.read(name)), fmt, w, h)
                    else:
                        png = await decode(to_js(src.read(name)), name.rsplit(".",1)[1].lower())
                    if png is None or png.byteLength > remaining:
                        continue
                    data = _png(bytes(png.to_py()), automatic=True)
                    if len(data) <= remaining:
                        replacements[name] = data
                        remaining -= len(data)
                except Exception:
                    continue
        if not replacements:
            return opened_json
        changed, info = pictures.normalize(raw, vectors=False, replacements=replacements, crops=True)
        data, details = document.prepare_source(changed, vectors=False)
        _options(data, details)
        reply = {**opened, "choices": [], "unconvertedVectors": 0, **details,
                 "converted":info["converted"], "reduced":opened.get("reduced",0)+info["reduced"]}
        result = json.dumps(reply)
        _source = (handle, data, sha256(data).hexdigest())
        return result
    except Exception:
        return opened_json


def _artwork(args):
    global _source
    handle, raw, _ = _source
    name = args["name"]
    check(args["handle"] == handle and name in pictures.replaceable(raw), "editor_input", 422)
    png = _png(base64.b64decode(args["png"], validate=True))
    changed, info = pictures.normalize(raw, vectors=False, replacements={name: png})
    check(info.get("converted") == 1, "editor_template", 422)
    data, details = document.prepare_source(changed, vectors=False)
    _options(data, details)
    handle = "local-" + secrets.token_hex(24)
    _source = (handle, data, sha256(data).hexdigest())
    return dict(handle=handle, **details)


def packet_copy(original, filled, start, stop):
    from galpi.form_packet import whole_copy
    def build():
        raw=bytes(original.to_py())
        answer=bytes(filled.to_py())
        check(0<len(raw)<=document.MAX and 0<len(answer)<=document.MAX,"editor_size",413)
        return {"file":base64.b64encode(whole_copy(raw,answer,start,stop)).decode()}
    return _response(build)


def open_source(raw, keep_json=None):
    return _response(_open, raw, keep_json)


measure_appendix = None  # Installed only by the dedicated browser worker.


def _run(op, body):
    global _source, _job, _gallery
    if op == "release":
        _source = _gallery = None
        _pixels.clear()
        return {}
    check(_source is not None, "editor_template_gone", 409)
    limit = 24 if op == "replace" else 2
    check(isinstance(body, str) and 0 < len(body.encode("utf-8")) <= limit*1024**2, "editor_size", 413)
    args = json.loads(body)
    if op == "replace":
        return _artwork(args)
    key, raw, stamp = _source
    selected = _gallery[2] if _gallery and any(view is not False for _, view in _gallery[1]) else None
    if op=="recipient":
        from . import recipient
        check(args.get("handle")==key,"editor_template_gone",409)
        plan=recipient.suggest(raw,key,stamp,args,selected=selected)
        if key in _example_handles:
            plan["mapping"]["labTrim"]=True
            plan["review"].append("제외된 예시 사진의 빈 그림 표를 정리했습니다. 원본의 그림과 설명은 제출 사본에 넣지 않습니다.")
        return {k:plan[k] for k in ("mapping","press","review") if k in plan}
    if op=="export":
        check(args["mapping"].get("handle")==key,"editor_template_gone",409)
        return portable.prepare(raw,args["mapping"],args["title"],args["press"],selected)[2]
    if op not in document.RENDER:
        return document.apply(op, key, args, raw, stamp, selected=selected, measure=measure_appendix)
    _job = TemporaryDirectory()
    root = Path(_job.name)
    info = document.apply(op, key, args, raw, stamp, root, selected=selected, measure=measure_appendix)
    return dict(root=str(root), **info)


def _import(form):
    global _source, _gallery
    data=bytes(form.to_py()) if hasattr(form,"to_py") else form
    clean, obj, review=portable.unpack(data)
    handle="local-"+secrets.token_hex(24)
    stamp=sha256(clean).hexdigest()
    _source=(handle,clean,stamp)
    _gallery=None
    _pixels.clear()
    return dict(handle=handle,name=obj["title"],press=obj["press"],
                mapping=dict(obj["layout"],handle=handle,sha256=stamp),file=review["file"])


def import_form(form):
    return _response(_import,form)


def extract(form):
    return _response(portable.reference,bytes(form.to_py()) if hasattr(form,"to_py") else form)


def dispatch(op, body):
    token = share_form.jpeg_decoder.set(decoded)
    try:
        return _response(_run, op, body)
    finally:
        share_form.jpeg_decoder.reset(token)


def example_source(source, name):
    """Generate only from the bundled fictional plan before opening the practice copy."""
    from lxml import etree
    result = BytesIO()
    replacements = {"사업 추진 계획": name, "도서관 시민 강좌": name.split("] ")[-1],
                    "협조기관": "담당자", "가람도서관": "예시 담당자"}
    raw = source.to_py() if hasattr(source, "to_py") else source
    with ZipFile(BytesIO(bytes(raw))) as template, ZipFile(result, "w") as output:
        for item in template.infolist():
            content = template.read(item)
            if item.filename == "Contents/section0.xml":
                tree = etree.fromstring(content)
                for node in tree.iter("{*}t"):
                    if node.text in replacements:
                        node.text = replacements[node.text]
                content = etree.tostring(tree, encoding="utf-8", xml_declaration=True)
            output.writestr(item, content)
    return base64.b64encode(result.getvalue()).decode()
