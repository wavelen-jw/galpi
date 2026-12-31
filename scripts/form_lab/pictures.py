"""Bounded adaptation of embedded artwork for the private, temporary lab copy."""
import re
import struct
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from lxml import etree
from PIL import Image

from galpi.onedit import layout_map, raster, share_form
from galpi.onedit.policy import check

MB = 1024**2
BMP = re.compile(r"BinData/[\w.-]+\.bmp", re.I)
WMF = re.compile(r"BinData/[\w.-]+\.wmf", re.I)


def bitmap(src, entry):
    # Stream aligned bands. Don't allocate the uncompressed 80+ MB image or
    # combine a clipped picture with any neighbouring hidden pixels.
    with src.open(entry) as stream:
        h = stream.read(54)
        if len(h) != 54:
            raise ValueError
        magic, length, reserved, offset, dib, w, height, planes, bits, compression = struct.unpack_from(
            "<2sIIIIiiHHI", h)
        stride = (w*3+3) & ~3
        if not (magic == b"BM" and not reserved and offset == 54 and dib == 40 and planes == 1
                and bits == 24 and not compression and 0 < w <= 12000 and 0 < height <= 12000
                and offset + stride*height == length == entry.file_size):
            raise ValueError
        step = max(1, (max(w,height)+2047)//2048)
        width = (w+step-1)//step
        rows = (height+step-1)//step
        result = Image.new("RGB", (width,rows))
        for row in range(0,height,step*32):
            count = min(height-row,step*32)
            band = Image.frombytes("RGB",(w,count),stream.read(stride*count),"raw","BGR",stride,-1)
            strip = band.reduce(step)
            result.paste(strip,(0,rows-row//step-strip.height))
        return raster.png(result)


def vector(data):
    # Conversion requires the pinned editor runtime in the dedicated browser worker.
    raise ValueError("browser_vector_required")


def picture_views(src, manifest, *, crops=False, extra=()):
    items = {}
    for item in manifest.iter("{*}item"):
        path = item.get("href","")
        if BMP.fullmatch(path) or share_form.VECTOR.fullmatch(path) or path in extra:
            ident=item.get("id")
            if ident and all(item.get(k,"1") in ("1","true") for k in ("isEmbeded","isEmbedded")):
                items[ident]=path
    # Only the local renderer can retire a single explicit crop before repacking.
    # Different views of the same resource must never be combined.
    valid, reject = {}, set()
    for name in src.namelist():
        if name!="Contents/header.xml" and not re.fullmatch(r"Contents/section\d+\.xml",name):
            continue
        root = share_form._xml(src.read(name))
        for img in root.iter("{*}img"):
            path=items.get(img.get("binaryItemIDRef"))
            if not path:
                continue
            pic=img.getparent()
            try:
                frame = raster.clip(pic)
                if (etree.QName(pic).localname!="pic" or pic.get("groupLevel","0")!="0"
                        or pic.find("{*}imgDim") is None or pic.find("{*}imgClip") is None
                        or (frame and (not crops or not share_form.VECTOR.fullmatch(path)))
                        or valid.get(path, frame) != frame or img.get("alpha","0")!="0"
                        or pic.find("{*}effects/*") is not None
                        or any(m.get(k,"0")!="0" for m in pic.findall("{*}inMargin")
                               for k in ("left","top","bottom","right"))):
                    reject.add(path)
                else:
                    valid[path] = frame
            except ValueError:
                reject.add(path)
    return {path: view for path, view in valid.items() if path not in reject}


def replaceable(raw, *, crops=False, extra=()):
    with ZipFile(BytesIO(raw)) as src:
        layout_map.checked_sections(src.infolist())
        check(src.getinfo("Contents/content.hpf").file_size <= 2*MB, "editor_template", 422)
        manifest = share_form._xml(src.read("Contents/content.hpf"))
        eligible = picture_views(src, manifest, crops=crops, extra=extra)
        return [name for name in src.namelist() if name in eligible and (name in extra or share_form.VECTOR.fullmatch(name))]


def picture_plan(src, manifest, selection):
    """Inspect placement only. Never decode artwork to decide whether to keep it."""
    paths = {item.get("id"): item.get("href") for item in manifest.iter("{*}item")
             if item.get("id") and (share_form.IMAGE.fullmatch(item.get("href", ""))
                                    or share_form.VECTOR.fullmatch(item.get("href", "")))
             and all(item.get(k, "1") in ("1", "true") for k in ("isEmbeded", "isEmbedded"))}
    if not paths:
        return set()
    protected, candidates, views, refs = set(), {}, {}, {}
    conflicting = set()
    paragraph = 0
    attachment = False
    for name in src.namelist():
        section = re.fullmatch(r"Contents/section\d+\.xml", name)
        if not section and name != "Contents/header.xml":
            continue
        if not section and src.getinfo(name).file_size > 4*MB:
            return set()
        root = share_form._xml(src.read(name))
        for p in root:
            if section:
                paragraph += 1
                prefix = ""
                for t in p.iter("{*}t"):
                    prefix += (t.text or "")[:30]
                    if len(prefix) >= 30:
                        break
                if re.match(r"^\s*[【\[(]?\s*(붙\s*임|별\s*첨|첨\s*부|참\s*고)(?:\s|\d|[】\]):])", prefix):
                    attachment = True
            # A compound masthead can place a wider agency mark beside a
            # smaller emblem. A standalone screenshot must not qualify.
            multi = section and paragraph <= 3 and sum(1 for _ in p.iter("{*}pic")) >= 2
            for img in p.iter("{*}img"):
                path = paths.get(img.get("binaryItemIDRef"))
                if not path:
                    continue
                pic = img.getparent()
                size = pic.find("{*}sz")
                if size is None:
                    size = pic.find("{*}curSz")
                if (not section or size is None or etree.QName(pic).localname != "pic"
                        or any(etree.QName(a).localname in ("header", "footer", "masterPage") for a in pic.iterancestors())):
                    protected.add(path)
                    continue
                w, h = (round(layout_map._units(size.get(k))*25.4/7200) for k in ("width", "height"))
                if not w or not h:
                    protected.add(path)
                    continue
                # Only suggest the small marks and shallow mastheads at the top.
                # Never infer that a later signature, stamp or photograph is public.
                masthead = min(w,h) < 20 or w*h < 900 or (w >= 4*h and h <= 25)
                paired = multi and 3*h <= w <= 110 and h <= 35 and next(pic.iterancestors("{*}tbl"), None) is not None
                recommended = paragraph <= 3 and not attachment and (masthead or paired)
                region = "붙임" if attachment else "본문"
                item = candidates.setdefault(path, dict(label=f"{region} {paragraph}문단 · {w} × {h} mm",
                                                        count=0, recommended=recommended))
                refs.setdefault(path, img.get("binaryItemIDRef"))
                item["count"] += 1
                try:
                    frame = raster.clip(pic, review=True)
                    if isinstance(frame, raster.LegacyClip) and not (recommended and frame.matches_placement(pic)):
                        raise ValueError
                    prior = views.get(path, frame)
                    if prior is not False and prior != frame:
                        # A cropped masthead can recur as a full image in an annex.
                        # The existing scoped renderer keeps only the opening crop.
                        # Distinct clipped excerpts may instead be private page scans.
                        if frame is not None or paragraph <= 3:
                            conflicting.add(path)
                    views[path] = frame if prior == frame else False
                except ValueError:
                    views[path] = False
    check(all(type(i) is int for i in selection["keep"] or []), "editor_template", 422)
    keep = set(selection["keep"] or [])
    selected = selection["selected"] = []
    items = selection["items"] = []
    selection["gallery"] = []
    excluded = set()
    for path, item in candidates.items():
        if path in protected or (views[path] is False and item["recommended"] and path not in conflicting):
            continue
        # Conflicting crops can be unrelated excerpts of a scanned page.
        # Never retain the source pixels when the gallery cannot show one safe view.
        if views[path] is False:
            item["recommended"] = False
        index = len(items)
        if selection["keep"] is None and item["recommended"]:
            keep.add(index)
        if index in keep:
            check(views[path] is not False, "editor_template", 422)
            selected.append(refs[path])
        items.append(dict(**item, kept=index in keep, safe=views[path] is not False))
        selection["gallery"].append((path, views[path]))
        if index not in keep:
            excluded.add(path)
    check(keep <= set(range(len(items))), "editor_template", 422)
    return excluded


def include_selected(raw, scoped, selected, *, new_page=False, appended=None):
    """Append missing pictures as new inline objects, never their source paragraphs."""
    from types import SimpleNamespace
    from galpi.onedit import agent_body, body_tables, form_scope

    with ZipFile(BytesIO(scoped)) as partial:
        root = share_form._xml(partial.read("Contents/section0.xml"))
    present = {i.get("binaryItemIDRef") for i in root.iter("{*}img")}
    missing = set(selected) - present
    if not missing:
        return scoped

    with ZipFile(BytesIO(raw)) as src:
        entries = form_scope._entries(src)
        sections = layout_map.checked_sections(entries)
        ids = {x.get("id") for x in root.iter()}
        serial = 1000000000
        width = body_tables._width(root)
        check(width > 0, "editor_template", 422)
        hp = body_tables._HP
        for entry, _ in sorted(sections, key=lambda pair: int(pair[1][1])):
            section = share_form._xml(src.read(entry))
            for image in section.iter("{*}img"):
                key = image.get("binaryItemIDRef")
                if key not in missing:
                    continue
                pic = image.getparent()
                size = pic.find("{*}sz")
                if size is None:
                    size = pic.find("{*}curSz")
                check(size is not None and etree.QName(pic).localname == "pic", "editor_template", 422)
                w,h = (layout_map._units(size.get(k)) for k in ("width", "height"))
                check(w and h and image.get("alpha","0")=="0", "editor_template", 422)
                frame = raster.clip(pic)
                check(not isinstance(frame, raster.LegacyClip), "editor_template", 422)
                while str(serial) in ids or str(serial+1) in ids:
                    serial += 2
                p = etree.SubElement(root, hp+"p", id=str(serial), paraPrIDRef="0", styleIDRef="0",
                                     pageBreak="1" if new_page else "0", columnBreak="0", merged="0")
                if appended is not None:
                    appended.add(str(serial))
                new_page = False
                run = etree.SubElement(p, hp+"run", charPrIDRef="0")
                agent_body._insert_picture(run, SimpleNamespace(width=w,height=h), width, key, str(serial+1))
                serial += 2
                if frame:
                    # The existing copy protection will trim pixels inward before export.
                    run.find("{*}pic/{*}imgClip").attrib.update(
                        {k:str(getattr(frame,k)) for k in ("left","right","top","bottom")})
                    run.find("{*}pic/{*}imgDim").attrib.update(
                        dict(dimwidth=str(frame.width), dimheight=str(frame.height)))
                etree.SubElement(run, hp+"t")
                missing.remove(key)
            if not missing:
                break
        check(not missing, "editor_template", 422)
        return form_scope._derive(src, entries, root)


def normalize(raw, *, vectors=True, replacements=None, crops=False, selection=None):
    with ZipFile(BytesIO(raw)) as src:
        entries=src.infolist()
        total=sum(e.file_size for e in entries)
        big=[e.filename for e in entries if BMP.fullmatch(e.filename) and e.file_size>12*MB]
        vector_names=[e.filename for e in entries if WMF.fullmatch(e.filename)] if vectors else []
        if replacements:
            vector_names = list(replacements)
        # Export history is not a form component. Do not forward it to the
        # editor or widen the allowed template members for unknown metadata.
        history="META-INF/onai-hancom-export.json"
        discard=history in src.namelist()
        # Only simple uncompressed BMP members qualify for streamed reduction.
        check(total<=128*MB and len(big)<=4 and len(entries)<=2048
              and len(set(src.namelist()))==len(entries)
              and sum(e.file_size for e in entries if e.filename not in big)<=64*MB,"lab_expanded",413)
        layout_map.checked_sections(entries)
        check(all(not e.filename.startswith("/") and ".." not in e.filename.split("/") and
                  chr(92) not in e.filename for e in entries),"editor_template",422)
        check(all(e.compress_type in (ZIP_STORED,ZIP_DEFLATED) and not e.flag_bits&1 for e in entries),
              "editor_template",422)
        header=None
        if "Contents/header.xml" in src.namelist() and src.getinfo("Contents/header.xml").file_size<=4*MB:
            data=src.read("Contents/header.xml")
            if b"face=" in data:
                xml=share_form._xml(data)
                # Older font lists can encode fallback families in one face.
                # The editor accepts a single family per id. Preserve the id.
                for font in xml.iter("{*}font"):
                    value=font.get("face","")
                    if "," in value or value != value.strip():
                        primary=value.split(",",1)[0].rstrip("\\ ").strip()
                        if primary:
                            font.set("face",primary)
                            header=xml
        if selection is None and not big and not vector_names and not discard and header is None:
            return raw,{}
        check(src.getinfo("Contents/content.hpf").file_size<=2*MB,"editor_template",422)
        manifest=share_form._xml(src.read("Contents/content.hpf"))
        excluded = picture_plan(src, manifest, selection) if selection is not None else set()
        eligible=picture_views(src,manifest,crops=crops and bool(replacements),extra=replacements or ()) if big or vector_names else {}
        assets={}
        names=set(src.namelist())
        if excluded:
            # Keep anchors, table geometry and object order, but omit source pixels.
            blank = raster.png(Image.new("RGBA", (1, 1)))
            names.update(item.get("href") for item in manifest.iter("{*}item"))
            for i, path in enumerate(sorted(excluded)):
                check(path in src.namelist(), "editor_template", 422)
                dest = f"BinData/lab-empty-{i}.png"
                while dest in names:
                    dest = dest[:-4]+"-.png"
                names.add(dest)
                assets[path] = (dest, blank)
        for name in big+(vector_names if replacements else vector_names[:2]):
            if name in excluded or name not in eligible or name in vector_names and src.getinfo(name).file_size>36*MB:
                continue
            dest=name.rsplit(".",1)[0]+"-lab.png"
            if dest in names or any(item.get("href")==dest for item in manifest.iter("{*}item")):
                continue
            try:
                if name in big:
                    data = bitmap(src, src.getinfo(name))
                elif replacements:
                    data = replacements[name]
                    frame = eligible[name]
                    if frame:
                        with Image.open(BytesIO(data), formats=["PNG"]) as image:
                            data = raster.png(raster.clean(image, frame.pixels(image.size)))
                else:
                    data = vector(src.read(name))
            except (OSError,ValueError):
                continue
            names.add(dest)
            assets[name]=(dest,data)
        if not assets and not discard and header is None:
            check(total<=64*MB,"lab_expanded",413)
            return raw,{}
        check(sum(e.file_size for e in entries if e.filename not in assets)+sum(len(data) for _,data in assets.values())<=64*MB,
              "lab_expanded",413)
        cropped = {item.get("id"): eligible[item.get("href")] for item in manifest.iter("{*}item")
                   if item.get("href") in assets and eligible.get(item.get("href"))}
        blanks = {item.get("id") for item in manifest.iter("{*}item") if item.get("href") in excluded}
        result=BytesIO()
        with ZipFile(result,"w",compression=ZIP_DEFLATED,compresslevel=1) as dst:
            for entry in entries:
                name=entry.filename
                if name==history:
                    continue
                if name in assets:
                    dst.writestr(*assets[name])
                    continue
                check(entry.file_size<=64*MB,"lab_expanded",413)
                data=src.read(entry)
                if name=="Contents/header.xml" and header is not None:
                    data=etree.tostring(header,encoding="UTF-8",xml_declaration=True)
                if (cropped or (blanks and b"imgClip" in data)) and (name=="Contents/header.xml" or re.fullmatch(r"Contents/section\d+\.xml",name)):
                    xml=share_form._xml(data)
                    for image in xml.iter("{*}img"):
                        ident=image.get("binaryItemIDRef")
                        if ident in blanks:
                            # An empty pixel has no source crop. Keep its layout
                            # anchor but never crop the old rectangle a second time.
                            pic = image.getparent()
                            for clip in pic.findall("{*}imgClip"):
                                pic.remove(clip)
                        elif ident in cropped:
                            share_form._rebind(image, {cropped[ident]: ident})
                    data=etree.tostring(xml,encoding="UTF-8",xml_declaration=True)
                if assets and name in ("Contents/content.hpf","META-INF/manifest.xml","META-INF/container.rdf"):
                    xml=share_form._xml(data)
                    for element in xml.iter():
                        for attr,path in list(element.attrib.items()):
                            if path in assets:
                                element.set(attr,assets[path][0])
                                if element.get("media-type") is not None:
                                    element.set("media-type","image/png")
                    data=etree.tostring(xml,encoding="UTF-8",xml_declaration=True)
                dst.writestr(name,data,compress_type=entry.compress_type)
        converted=sum(bool(share_form.VECTOR.fullmatch(n)) for n in assets if n not in excluded)
        details=dict(converted=converted,reduced=len(assets)-len(excluded)-converted)
        if header is not None:
            details["singleFace"]=True
        return result.getvalue(),details
