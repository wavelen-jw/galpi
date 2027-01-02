"""Shared workbench operations. The host owns the source and any render workspace."""
import base64
from io import BytesIO
import re
from zipfile import ZipFile

from fastapi import HTTPException

from galpi.onedit import form_check, form_guide, form_scope, layout_map, layout_preview, share_form, template_fill
from galpi.onedit.policy import check

from galpi.form_analysis import annotate, suggest, finish, private_copy_plan
from .flow import reflow, group_artwork, trim_cleared_breaks, fit_heading, fit_empty_rows, _reflow
from .pictures import normalize, include_selected

MAX = 30 * 1024**2
RENDER = {"template-preview", "template-check"}


def prepare_source(body, *, vectors=True, selection=None):
    check(0 < len(body) <= MAX, "editor_size", 413)
    check(not body.startswith(bytes.fromhex("d0cf11e0")), "lab_hwp", 422)
    try:
        raw, details = normalize(body, vectors=vectors, selection=selection)
    except HTTPException as exc:
        if exc.detail != "editor_template_positions":
            raise
        # Keep the full XML limit. Only admit large sources with a safe,
        # bounded prefix, using the same selector as existing forms.
        form_scope.choices(body)
        raw, details = body, {"frontOnly": True}
    check(len(raw) <= MAX, "editor_size", 413)
    with ZipFile(BytesIO(raw)) as z:
        if not details.get("frontOnly"):
            layout_map.checked_sections(list(template_fill.checked_entries(z)))
        if not vectors:
            count = sum(bool(share_form.VECTOR.fullmatch(n)) for n in z.namelist())
            if count:
                details["unconvertedVectors"] = count
    return raw, details


def apply(op, key, args, raw, stamp, root=None, *, selected=None, measure=None):
    """Return JSON data and, for rendering only, write the engine inputs under root."""
    check(isinstance(args, dict), "editor_input", 422)
    if op in ("template-scan", "template-suggest", "template-preview", "template-front"):
        check(args.get("handle")==key, "editor_template_gone", 409)
        if op == "template-front":
            return dict(sha256=stamp, choices=form_scope.choices(raw, include_field_cuts=True))
        if op == "template-suggest":
            if selected is not None and not args.get("through") and not args.get("whole"):
                # Do not let a long attachment trigger the whole-document fallback.
                press = args.get("press") is True
                try:
                    plan = form_guide.analyze(raw, key, stamp, press, full=False)
                except HTTPException as exc:
                    if exc.detail != "editor_template_positions":
                        raise
                    # A cover and body in different sections cannot share a prefix.
                    # Offer only the first two non-empty cover blocks for review.
                    rows = [r for r in form_scope.choices(raw) if r.get("sample")]
                    if len(rows) < 2:
                        raise
                    stop = rows[1]["through"]
                    data = layout_map.scoped(raw, stop)
                    scan = layout_map.describe(data, key, stamp, stop)
                    fields = [x for x in scan["items"] if x["length"]]
                    if len(fields) != 2 or any(" · 표 " in x["location"] for x in fields):
                        raise
                    plan = form_guide._plan(scan, {fields[0]["id"]:"제목", fields[1]["id"]:"본문"},
                                            "제목과 본문", press)
                    plan["review"].append("표지의 두 문단만 연결했습니다. 제목과 본문 위치를 확인하세요.")
                return finish(plan, press)
            plan = suggest(raw,key,stamp,args)
            if key.startswith("local-") and not args.get("whole") and not args.get("through"):
                return private_copy_plan(plan)
            return plan
        through, flatten = args.get("through"), args.get("flattenField", False)
        source = layout_map.scoped(raw, through, flatten)
        if op == "template-scan":
            scan=layout_map.describe(source, key, stamp, through, flatten)
            annotate(scan)
            with ZipFile(BytesIO(source)) as z:
                pages=sum(len(re.findall(rb'<(?:\w+:)?p\s[^>]*pageBreak="1"',z.read(n))) for n in z.namelist() if re.match(r"Contents/section[0-9]+.xml$",n))
                scan["large"]=pages>=4
                scan["hasPictures"]=any(n.startswith("BinData/") for n in z.namelist())
            return scan
        check(args.get("sha256")==stamp, "editor_changed", 409)
        page = args.get("page")
        check(type(page) is int and page >= 0, "editor_input", 422)
        return dict(resized=layout_preview.prepare(root=root, raw=source, omit_thumbnail=True))
    mapping = args.get("mapping")
    check(isinstance(mapping,dict) and mapping.get("handle")==key, "editor_template_gone", 409)
    artwork = mapping.pop("labArt", False) is True
    trim = mapping.pop("labTrim", False) is True

    separate = mapping.pop("labAppendPage", False) is True
    fit = mapping.get("fitPlacement") is True and key.startswith("local-")

    notes = set()
    changes = set()

    def adjust(root, header, mapped, emptied, links):
        if fit:
            heading = fit_heading(root, header, mapped, mapping["slots"])
            if heading == "flow":
                changes.add("제목이 잘리지 않도록 고정 글상자 안의 표와 본문을 이어 배치했습니다.")
            elif heading == "fixed":
                notes.add("고정 글상자에서 긴 제목이 잘릴 수 있습니다. 온편집에서 끝 글자를 확인하고, 제목을 줄이거나 위치를 바꿔 주세요.")
            if emptied:
                cleared = set(emptied)
                _reflow(root, cleared)
                fit_empty_rows(root, cleared)
        if trim:
            trim_cleared_breaks(root, emptied)
        if artwork:
            return group_artwork(root, header, mapped, emptied, links)

    arrange = adjust if trim or artwork or fit else None
    flow=mapping.pop("labFlow",False)
    source = layout_map.validate_source(mapping, lambda *_: (raw,stamp))
    appended = set()
    if selected and mapping.get("through") and op in ("template-check","fill"):
        source = include_selected(raw, source, selected, new_page=separate, appended=appended)
    press = args.get("press") is True
    count=0
    if flow is True and op in ("template-check","fill"):
        source,count=reflow(source)
    if op == "template-check":
        review = form_check._inputs(root, source, mapping, press, arrange=arrange, compact_blanks=trim)
        if appended:
            review["appendedPictures"] = True
            moved = []
            for i in range(3):
                path = root / f"{i}.hwpx"
                if path.exists() and measure and not separate:
                    data = path.read_bytes()
                    fitted = fit_appendix(data, appended, measure)
                    if fitted is not data:
                        path.write_bytes(fitted)
                        moved.append(i)
            review["movedPictures"] = moved
        if flow is True:
            review["reflowed"] = count
        return dict(review=review)
    if op == "texts":
        headers = {}
        if layout_map.uses_repeats(mapping.get("properties", {})):
            form_guide.risks(source, mapping, table_headers=headers)
        return [[name,text] for name,text,_ in form_check._examples(mapping,press,headers.values())]
    check(op=="fill","unknown",404)
    text = args.get("text")
    check(isinstance(text,str) and 0<len(text.strip())<=60000, "editor_input",422)
    inputs=args.get("inputs")
    names=set(mapping["slots"].values())-{"비우기"}
    if inputs is not None:
        check(isinstance(inputs,dict) and inputs.keys()<=names and all(isinstance(v,str) for v in inputs.values())
              and sum(map(len,inputs.values()))<=60000, "editor_input",422)
        inputs={k:v.strip(" \r\n") for k,v in inputs.items() if v.strip()}
        check(inputs,"editor_input",422)
    source, protection = share_form.protect_pictures(source)
    result, info = template_fill.render(source,text,form_styles=True,inputs=inputs,arrange=arrange,compact_blanks=trim,slots=mapping["slots"],properties=mapping.get("properties"),
                                       clear_other=mapping.get("clearOtherText",False),fit_placement=mapping.get("fitPlacement",False))
    if inputs is None:
        head=re.split(r"(?m)^#{1,2}\s+",text,maxsplit=1)[0]
        mapped=set(info["filled"])|set(info.get("included",[]))
        excluded=[]
        for line in (head if "본문" in info["filled"] else text).splitlines():
            if line.startswith(("#","-"," ")) or not (m:=template_fill.FIELD.match(line)):
                continue
            label=m[1].strip()
            channels=layout_map.release_headers([line])
            if channels and ("보도시점" in mapped or channels.keys() <= mapped):
                continue
            if label not in mapped and "전체" not in mapped and label not in excluded:
                excluded.append(label)
        info["excluded"]=excluded
    if appended and measure and not separate:
        fitted = fit_appendix(result, appended, measure)
        if fitted is not result:
            result = fitted
            changes.add("쪽 아래에서 잘리는 추가 그림을 다음 쪽으로 옮겼습니다.")
    if changes:
        info["layoutChanges"] = sorted(changes)
    if notes:
        info["layoutNotes"] = sorted(notes)
    return dict(file=base64.b64encode(result).decode(), info={**info,**protection})


def fit_appendix(data, appended, measure):
    """Paginate only a newly inserted inline image, verifying the result before use."""
    from lxml import etree

    try:
        index = measure(data, -1)
        if index < 1:
            return data
        with ZipFile(BytesIO(data)) as src:
            entries = list(template_fill.checked_entries(src))
            name = "Contents/section0.xml"
            root = share_form._xml(src.read(name))
            paragraph = root.findall("{*}p")[index]
            if (paragraph.get("id") not in appended or paragraph.get("pageBreak") != "0"
                    or paragraph.find("{*}run/{*}pic/{*}pos[@treatAsChar='1']") is None):
                return data
            paragraph.set("pageBreak", "1")
            out = BytesIO()
            with ZipFile(out, "w") as dst:
                for entry in entries:
                    payload = (etree.tostring(root, encoding="UTF-8", xml_declaration=True)
                               if entry.filename == name else src.read(entry))
                    dst.writestr(entry.filename, payload, compress_type=entry.compress_type)
        candidate = out.getvalue()
        if measure(candidate, index) == index:
            return candidate
    except Exception:
        # A failed layout probe must not discard an otherwise usable copy.
        pass
    return data
