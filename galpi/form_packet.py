"""Identify the submission in a packet on the recipient's device."""
from copy import deepcopy
from io import BytesIO
import re
from zipfile import ZipFile

import lxml.etree as etree
from galpi.form_reply import _heading
from galpi.onedit import form_scope as scope, share_form
from galpi.onedit.policy import check

_GUIDE = re.compile(r"^(?:서식|자료|보고서|제출자료)?(?:작성(?:시)?(?:방법|요령|지침|방향|기준|안내|유의사항|가이드)|제출(?:요령|안내|기준)|유의사항)")
_SAMPLE = re.compile(r"^(?:작성|기재|제출|입력|서식)?(?:예시|예제|견본|샘플)|^.{0,16}서식\(예시\)")
_REF = re.compile(r"^(?:참고(?:자료|사항|문헌|\d)|관련법령|참조자료|증빙자료)")
_FORM = re.compile(r"^(?:(?:붙임|별첨|첨부)\d*)?(?:제출용?|작성|응답|회신|신청|보고)?(?:서식|양식)|^(?:붙임|별첨|첨부)\d*.*(?:서식|양식)")
_ANNEX = re.compile(r"^[\s(<【\[]*(?:붙\s*임|별\s*첨|별\s*지|첨\s*부)(?=\s|\d|[>】\]):.]|$)")
_TASK = re.compile(r"^\[[^\]]{1,18}작성\].{0,100}(?:제출|작성|송부)")
_PREFIX = re.compile(r"^[\s※*○□■▷◆◇<\[【(①-⑳\d.)-]+")


def role(text):
    # A cross-reference in a footnote is not a section heading.
    if re.match(r"^[※*]\s*(?:참\s*고|별첨|붙임|예시)",text):
        return ""
    if _TASK.match(text):
        return "작성방법"
    s = _PREFIX.sub("", re.sub(r"\s+", "", text))
    bare = re.sub(r"^(?:붙임|별첨|첨부)\d*[>\]】.)-]*", "", s)
    if _SAMPLE.match(bare) or re.match(r"^(?:참고\d*)?(?:원고)?작성서식\(예시\)",bare):
        return "예시"
    if _GUIDE.match(bare):
        return "작성방법"
    if _REF.match(bare) or bare == "참고":
        return "참고자료"
    if re.match(r"^(?:서식|양식)(?:변경|수정|에|을|의|은|과|대로|준수)",bare):
        return ""
    if _FORM.match(s) or _FORM.match(bare) or re.match(r"^(?:제출용|회신용|작성용|제출대상)(?:문서|$)",bare):
        return "제출서식"
    return ""


def analyze(root):
    blocks, instructions, references = [], [], []
    active = "원문"
    for i,p in enumerate(root):
        text = " ".join("".join(t.itertext()).strip() for t in p.iter("{*}t")).strip()
        mark = role(text)
        # A numbered enclosure can be an index entry in the body. Require
        # a physical boundary or an independent title block before cutting.
        if (not mark and i and _ANNEX.match(text) and
                (p.get("pageBreak")=="1" or p.find(".//{*}tbl") is not None
                 or re.match(r"^[(【<\[]",text) or re.fullmatch(r"붙\s*임\s*\d*",text))
                and not text.endswith(("끝.","참조","참고"))):
            mark = "붙임"
        if mark:
            active = mark
        elif active=="작성방법" and (
                (i and _TASK.match(blocks[i-1]["label"])) or
                (p.get("pageBreak")=="1" and not text.startswith(("*","※")))
                or (re.match(r"^[□■]",text) and len(text)<36)
                or (p.find(".//{*}tbl") is not None
                    and len(p.findall(".//{*}tc"))>=3)):
            active = "제출서식"
        hint = re.search(r"(?:※|\*)\s*[^※*]{0,75}(?:기입|기재|작성|변경 금지|이내)[^※*]{0,60}",text)
        # Preserve the field's own reporting period, never a free-form
        # neighbouring example, as a visible and editable drafting constraint.
        if (active not in ("예시","참고자료","붙임","작성방법") and
                len(text)<=64 and "년" in text and _heading({"sample":text,"location":""})):
            instructions.append((i,text))
        if active=="참고자료" and text:
            references.append(text)
        if active=="작성방법" and text:
            instructions.append((i,text))
        elif hint and active not in ("예시","참고자료","붙임") and not re.search(r"(?:초안|문서)\s*작성[)）]",hint[0]):
            instructions.append((i,hint[0]))
        blocks.append(dict(label=text[:48] or "빈 문단",kind=active,mark=mark))
    starts = [i for i,b in enumerate(blocks) if b["kind"]=="제출서식" and
              (not i or blocks[i-1]["kind"]!="제출서식" or b["mark"])]
    if not starts:
        if not instructions and not any(b["mark"] for b in blocks):
            return
        start=0
    else:
        # Prefer an explicit form after the directions over an initial cover title.
        last_guide=next((i for i,b in enumerate(blocks) if b["mark"]=="작성방법"),-1)
        candidates=[i for i in starts if i>last_guide] or starts
        start=next((i for i in candidates if blocks[i]["mark"] and
                    any(b["kind"] in ("작성방법","예시","참고자료") for b in blocks[:i])),candidates[0])
    stop=next((i for i in range(start+1,len(blocks)) if blocks[i]["mark"] in ("참고자료","예시","제출서식","붙임")),len(blocks))
    if not starts and (blocks[0]["kind"]!="원문" or not any(b["mark"] for b in blocks)):
        stop=len(blocks)
    # Omit a standalone cover separated by an extended blank run.
    if start==0 and stop<len(blocks):
        filled=[j for j,b in enumerate(blocks[:stop]) if b["label"]!="빈 문단"]
        if len(filled)>2 and filled[1]-filled[0]>8 and len(blocks[filled[0]]["label"])<20:
            start=filled[1]
    if not instructions and start==0 and stop==len(blocks) and not any(b["kind"] in ("예시","참고자료") for b in blocks):
        return
    instructions=[line for i,line in instructions if i<stop and (i>=start or blocks[i]["kind"]=="작성방법")]
    return dict(blocks=blocks,start=start,stop=stop,reference="\n".join(references)[:12000],guide="\n".join(dict.fromkeys(instructions)))


def _empty_figures(src, root):
    """An illustration caption and its discarded pixels are one example block."""
    manifest=share_form._xml(src.read(scope._PACKAGE))
    blank={item.get("id") for item in manifest.iter("{*}item")
           if re.fullmatch(r"BinData/lab-empty-[0-9]+-*[.]png",item.get("href",""))}
    if not blank:
        return 0
    count=0
    for p in list(root)[1:]:
        pics=p.findall(".//{*}img")
        if not pics or not all(img.get("binaryItemIDRef") in blank for img in pics):
            continue
        if (p.find(".//{*}ctrl") is not None or p.find(".//{*}secPr") is not None or
                len(p.findall(".//{*}tbl"))!=1):
            continue
        words=["".join(t.itertext()).strip() for t in p.iter("{*}t")]
        caption="".join(words)
        if (not re.match(r"^[<【\[]\s*(?:그림|사진|도해)\s*[0-9.-]+[>】\]]",caption) or
                any("".join(t.itertext()).strip() for cell in p.findall(".//{*}tc")[1:]
                    for t in cell.iter("{*}t"))):
            continue
        root.remove(p)
        count+=1
    return count


def isolate(src, entries, root, start, stop, *, info=None):
    check(0<=start<stop<=len(root),"editor_input",422)
    safe={0,*scope._closed_rows(root,list(range(1,len(root)+1)))}
    check(start in safe and stop in safe,"editor_template_positions",422)
    controls=[]
    if start:
        for run in root[0].findall("{*}run"):
            fresh=etree.Element(run.tag,dict(run.attrib))
            for child in run:
                if etree.QName(child).localname=="secPr" or child.find("{*}colPr") is not None:
                    fresh.append(deepcopy(child))
            if len(fresh):
                controls.append(fresh)
    del root[stop:]
    del root[:start]
    if start:
        root[0].set("pageBreak","0")
        root[0].set("columnBreak","0")
        for run in reversed(controls):
            root[0].insert(0,run)
        for cache in root[0].findall("{*}linesegarray"):
            root[0].remove(cache)
    if info and any(b["kind"]=="예시" for b in info["blocks"][:start]):
        info["removedFigures"]=_empty_figures(src,root)
    return scope._derive(src,entries,root)


def split(raw, bounds=None):
    """Keep the original File in the browser. Reject unsafe cuts, including open fields."""
    with ZipFile(BytesIO(raw)) as src:
        entries=scope._entries(src)
        if "Contents/section1.xml" in src.namelist() or src.getinfo(scope._SECTION).file_size>scope._XML_BYTES:
            return raw, {"failed":True}
        root=share_form._xml(src.read(scope._SECTION))
        if not len(root) or len(root)>500 or any(etree.QName(p).localname!="p" for p in root):
            return raw,{"failed":True}
        info=analyze(root)
        if not info:
            return raw,None
        if bounds:
            check(len(bounds)==2 and all(type(n) is int for n in bounds),"editor_input",422)
            info["start"], info["stop"]=bounds
        start,stop=info["start"],info["stop"]
        if start==0 and stop==len(root):
            info["whole"]=True
            return raw,info
        return isolate(src,entries,root,start,stop,info=info),info


def whole_copy(original, answer, start, stop):
    """Restore fixed outside blocks only on explicit local download. Never send them to drafting."""
    with ZipFile(BytesIO(original)) as src, ZipFile(BytesIO(answer)) as filled:
        entries=scope._entries(src)
        scope._entries(filled)
        check("Contents/section1.xml" not in src.namelist() and
              "Contents/section1.xml" not in filled.namelist(),scope._SHAPE,422)
        root=share_form._xml(src.read(scope._SECTION))
        result=share_form._xml(filled.read(scope._SECTION))
        check(0<=start<stop<=len(root) and len(result)>0 and not scope._used(result),scope._SHAPE,422)
        if start:
            # Isolation copied page and column definitions into the new first paragraph.
            for run in list(result[0].findall("{*}run")):
                if run.find("{*}secPr") is not None:
                    result[0].remove(run)
            for attr in ("pageBreak","columnBreak"):
                result[0].set(attr,root[start].get(attr,"0"))
        root[start:stop]=list(result)
        # Rebuild using the original resource catalogue. Only new text styles
        # are portable between the two documents, never new picture identifiers.
        clean=scope._derive(src,entries,root)
        styles=share_form._xml(filled.read(scope._HEADER))
    out=BytesIO()
    with ZipFile(BytesIO(clean)) as src, ZipFile(out,"w") as dst:
        for item in src.infolist():
            data=src.read(item)
            if item.filename==scope._HEADER:
                header=share_form._xml(data)
                for tag in ("charProperties","paraProperties","borderFills"):
                    base=header.find(".//{*}"+tag)
                    updated=styles.find(".//{*}"+tag)
                    if base is None or updated is None:
                        continue
                    ids={x.get("id") for x in base}
                    for child in list(updated):
                        if child.get("id") not in ids:
                            base.append(child)
                    base.set("itemCnt",str(len(base)))
                data=etree.tostring(header,encoding="UTF-8",xml_declaration=True)
            dst.writestr(share_form._entry(item.filename),data)
    check(out.tell()<=scope.template_fill.LIMIT,"editor_size",413)
    return out.getvalue()
