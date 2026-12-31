"""Portable form definitions. Both writing and reading happen inside the local worker."""
import base64
from hashlib import sha256
from io import BytesIO
import json
import re
from zipfile import ZipFile

from galpi.onedit import layout_map, share_form, template_fill
from galpi.onedit.policy import check

FLAGS = ("labArt","labTrim","labFlow","labAppendPage")
FORMAT = "galpi-form-v1"


def prepare(raw, mapping, title, press, selected=None):
    check(isinstance(title,str) and 0<len(title.strip())<=70 and title.isprintable()
          and type(press) is bool, "editor_input",422)
    share_form._check_text(title)
    fields = dict(mapping)
    options = {k:True for k in FLAGS if fields.pop(k,False) is True}
    scoped = layout_map.validate_source(fields,lambda *_:(raw,sha256(raw).hexdigest()))
    if selected and fields.get("through"):
        from scripts.form_lab.pictures import include_selected
        scoped = include_selected(raw,scoped,selected,new_page=bool(options.get("labAppendPage")))
    clean, layout, details = share_form.prepare(scoped,fields)
    check(not details.get("overLimitPixels"),"editor_size",413)
    layout.pop("fit_placement",None)
    if fields.get("fitPlacement"):
        layout["fitPlacement"] = True
    # Bind positions to the cleaned document, never the author's source.
    layout_map.validate_source(dict(layout, handle="check",sha256=details["meta"]["sha256"]),
                               lambda *_:(clean,details["meta"]["sha256"]))
    check(any(v!="비우기" and v not in ("__proto__","constructor","prototype") for v in layout["slots"].values())
          and not set(layout["slots"].values()).intersection(("__proto__","constructor","prototype")), "editor_input",422)
    package = dict(format=FORMAT,title=title.strip(),press=press,layout={**layout,**options},
                   document=base64.b64encode(clean).decode())
    encoded = json.dumps(package,ensure_ascii=False,separators=(",",":"))
    return clean, package, dict(file=encoded, fixed=details["fixed"], images=details["images"],
                                settings=details["properties"],fields=details["fields"])


def unpack(data):
    check(len(data)<=44*1024**2,"editor_size",413)
    obj=json.loads(data)
    check(set(obj)=={"format","title","press","layout","document"} and obj["format"]==FORMAT
          and isinstance(obj["layout"],dict) and obj["layout"].keys()<=
          {"slots","properties","fitPlacement",*FLAGS},"editor_input",422)
    raw=base64.b64decode(obj["document"],validate=True)
    check(len(raw)<=template_fill.LIMIT,"editor_size",413)
    # Never trust a file's manifest or bytes just because it bears our extension.
    return prepare(raw, dict(obj["layout"],handle="import",sha256=sha256(raw).hexdigest()),obj["title"],obj["press"])


def reference(data):
    check(0<len(data)<=10*1024**2,"editor_size",413)
    lines=[]
    with ZipFile(BytesIO(data)) as src:
        entries=list(template_fill.checked_entries(src))
        sections=sorted((int(m[1]),item) for item in entries
                        if (m:=re.fullmatch(r"Contents/section([0-9]+)\.xml",item.filename)))
        count=0
        for _,item in sections:
            root=share_form._xml(src.read(item))
            for run in root.iter("{*}run"):
                text="".join("".join(t.itertext()) for t in run.findall("{*}t")).strip()
                if text:
                    count+=len(text)+1
                    if count>120000:
                        return dict(text="\n".join(lines),truncated=True)
                    lines.append(text)
    return dict(text="\n".join(lines))
