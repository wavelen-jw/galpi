"""Private HWPX positions. Only structural hints may leave the mapping screen."""
from io import BytesIO
import re
from zipfile import ZipFile, BadZipFile

from fastapi import HTTPException
import lxml.etree as etree

from ..backend.store import digest
from .policy import check, ident, record
from .templates import LIST

LIMIT = 256
LABELS = set("보도자료 보도시점 배포일 배포일시 담당부서 담당자 연락처 책임자 기관명 부서명 성명 직위 직급 제목 부제 기간 장소 일시 사업명 대상 내용 비고 주소 전화 신청기간".split())


def hint(text):
    compact = re.sub(r"\s+", "", text)
    if compact in LABELS:
        return compact
    if compact.startswith(("(온라인)", "(지면)")):
        return compact.split(")")[0][1:] + "시점"
    if re.fullmatch(r"\(?[\d()-]{8,19}\)?", compact):
        return "전화형"
    if compact.startswith((">>", "▶")):
        return "소제목형"
    if compact.startswith("-"):
        return "불릿형"
    return "문자" if compact else "빈칸"


def targets(root, section):
    tables = {t: n for n, t in enumerate(root.iter("{*}tbl"), 1)}
    for index, p in enumerate(root.iter("{*}p")):
        runs = p.findall("{*}run")
        cell = next(p.iterancestors("{*}tc"), None)
        if not runs or any(t.get("protect", "0") != "0" for t in p.iterancestors("{*}tc")):
            continue
        if any(etree.QName(x).localname not in ("run", "linesegarray") for x in p):
            continue
        def safe(x):
            if etree.QName(x).localname == "t":
                return not len(x)
            if etree.QName(x).localname != "ctrl" or len(x) != 1:
                return False
            c = x[0]
            return (etree.QName(c).localname == "fieldEnd" or
                    (etree.QName(c).localname == "fieldBegin" and c.get("type") == "CLICK_HERE"
                     and c.get("editable") == "1"))
        if not all(safe(x) for run in runs for x in run):
            continue
        text = "".join(t.text or "" for t in p.findall("{*}run/{*}t"))
        if cell is None and not text.strip():
            continue
        loc = f"구역 {section+1} · 문단 {index+1}"
        if cell is not None:
            addr = cell.find("{*}cellAddr")
            table = next(cell.iterancestors("{*}tbl"), None)
            if addr is None or table is None:
                continue
            loc = f"구역 {section+1} · 표 {tables[table]} · {int(addr.get('rowAddr'))+1}행 {int(addr.get('colAddr'))+1}열"
        key = f"P{section}_{index}"
        yield p, dict(id=key, location=loc, sample=text[:100], length=len(text),
                      hint=hint(text), style=runs[0].get("charPrIDRef", "0")[:10])


def read_source(store, db, owner, handle):
    row = db.execute(LIST+" AND t.handle=?", (owner, ident(handle))).fetchone()
    check(row and row["method"]=="document", "editor_template_gone", 409)
    source = record(db, owner, row["id"])
    path = store.file_dir/source["hash"]
    check(path.stat().st_size <= 30*1024**2, "editor_size", 413)
    data = path.read_bytes()
    check(digest(data) == source["hash"], "editor_changed", 409)
    return data, source["hash"]


def inspect(store, db, owner, handle):
    data, hash_value = read_source(store, db, owner, handle)
    items = []
    try:
        with ZipFile(BytesIO(data)) as z:
            check(len(z.infolist()) <= 2048 and sum(i.file_size for i in z.infolist()) <= 64*1024**2,
                  "editor_size", 413)
            for name in sorted(z.namelist()):
                if m := re.fullmatch(r"Contents/section(\d+)\.xml", name):
                    root = etree.fromstring(z.read(name), etree.XMLParser(resolve_entities=False, no_network=True))
                    check(not root.getroottree().docinfo.doctype, "editor_template", 422)
                    for _, item in targets(root, int(m[1])):
                        items.append(item)
                        check(len(items) <= LIMIT, "editor_size", 413)
    except (BadZipFile, ValueError, TypeError, RuntimeError, etree.XMLSyntaxError) as exc:
        raise HTTPException(422, "editor_template") from exc
    check(items, "editor_template_slots", 422)
    return dict(handle=handle, sha256=hash_value, items=items)


def validate(store, db, owner, mapping):
    check(isinstance(mapping, dict) and set(mapping) == {"handle","sha256","slots"}, "editor_input",422)
    scan = inspect(store, db, owner, mapping["handle"])
    slots = mapping["slots"]
    check(scan["sha256"] == mapping["sha256"], "editor_changed",409)
    check(isinstance(slots, dict) and bool(slots) and slots.keys() <= {x["id"] for x in scan["items"]}
          and any(v != "비우기" for v in slots.values())
          and all(isinstance(v, str) and re.fullmatch(r"[^{}\x00-\x1f]{1,64}", v) and v.strip()==v
                  for v in slots.values()), "editor_template_slots", 422)


def named_values(values):
    result = {re.sub(r"\s+", "", k): v for k,v in values.items()}
    for mode in ("온라인", "지면"):
        for key in (f"보도시점({mode})",f"{mode}보도시점",mode):
            if key in result:
                result[f"{mode}시점"] = result[key]
                break
    return result


def _release_row_space(p):
    """Release only the removed paragraph's measured space in a full-width row."""
    cell = next(p.iterancestors("{*}tc"), None)
    if cell is None or cell.get("protect", "0") != "0":
        return
    table = next(cell.iterancestors("{*}tbl"), None)
    if table is None or table.get("lock", "0") != "0" or table.get("colCnt") != "1":
        return
    size = table.find("{*}sz")
    row = cell.find("{*}cellSz")
    if size is None or row is None or size.get("heightRelTo") != "ABSOLUTE" or size.get("protect") != "0":
        return
    if any(span.get("rowSpan") != "1" for span in table.iter("{*}cellSpan")):
        return
    segments = p.findall("{*}linesegarray/{*}lineseg")
    amount = sum(int(s.get("vertsize", "0")) + int(s.get("spacing", "0")) for s in segments)
    heights = [int(n.get("height", "0")) for n in (row, size)]
    if 0 < amount < min(heights):
        for node, height in zip((row, size), heights):
            node.set("height", str(height - amount))
        anchor = next(table.iterancestors("{*}p"), None)
        if anchor is not None:
            for cache in anchor.findall("{*}linesegarray"):
                anchor.remove(cache)


def _remove_unused(p, first, last):
    parent = p.getparent()
    if (parent is not first.getparent() or p.get("pageBreak") == "1" or
            p.get("columnBreak") == "1" or len(parent.findall("{*}p")) <= 1):
        return False
    controls = p.findall("{*}run/{*}ctrl")
    if controls:
        # A closing marker can share the last populated paragraph only if it
        # closes this group's editable field and we cross no other content.
        if len(controls) != 1 or p.getprevious() is not last:
            return False
        end = controls[0].find("{*}fieldEnd")
        begin = first.findall("{*}run/{*}ctrl/{*}fieldBegin")
        if (end is None or len(begin) != 1 or not begin[0].get("id") or
                end.get("beginIDRef") != begin[0].get("id")):
            return False
        last.findall("{*}run")[-1].append(controls[0])
    _release_row_space(p)
    parent.remove(p)
    return True


def _value_with_wrapper(info, text):
    # Parentheses are often the only separator between adjacent borderless cells.
    sample = info["sample"].strip()
    if (info["hint"] == "전화형" and sample.startswith("(") and sample.endswith(")")
            and sample.count("(") == sample.count(")") == 1 and re.fullmatch(r"[0-9-]{8,19}", text.strip())):
        return "(" + text.strip() + ")"
    return text


def apply(root, section, slots, values, used, pending, remaining):
    groups = {}
    for p, info in targets(root, section):
        key = slots.get(info["id"])
        if key:
            groups.setdefault(key, []).append((p,info))
    fields = named_values(values)
    for key, nodes in groups.items():
        value = fields.get(re.sub(r"\s+", "", key), "")
        if key == "비우기":
            value = ""
        elif value:
            used[key] = value
        else:
            pending.add(key)
        lines = [s for s in value.splitlines() if s.strip()]
        # Do not repeat a separate labelled footer in the body.
        if key == "본문":
            mapped = {re.sub(r"\s+", "", v) for v in slots.values()}
            while lines:
                label, sep, text = lines[-1].replace("：",":",1).partition(":")
                field = re.sub(r"\s+", "", label)
                if not sep or field not in mapped or fields.get(field) != text.strip():
                    break
                lines.pop()
        remaining[0] -= len(value)
        check(remaining[0] >= 0 and len(lines) <= 500, "editor_size", 413)
        first = nodes[0][0]
        body_styles = {info["hint"]: runs[0].get("charPrIDRef")
                       for p, info in nodes if (runs := p.findall("{*}run")) and info["hint"] in ("소제목형", "문자")}
        for i,(p,info) in enumerate(nodes):
            # Repeated destinations are successive paragraphs. A missing value
            # never falls back to the template's old name, date or phone number.
            runs = p.findall("{*}run")
            if i >= len(lines) and i and key != "비우기":
                if _remove_unused(p, first, nodes[max(0, len(lines)-1)][0]):
                    continue
            for cached in p.findall("{*}linesegarray"):
                p.remove(cached)
            parts = (lines[i:] if i == len(nodes)-1 else lines[i:i+1]) or [""]
            if key == "본문" and len(body_styles) == 2:
                heading = re.match(r"^(?:#{2,6}\s+|>>|▶)", parts[0])
                style = body_styles.get("소제목형" if heading else "문자")
                if style:
                    runs[0].set("charPrIDRef", style)
                if heading:
                    parts[0] = re.sub(r"^#{2,6}\s+", "", parts[0])
            texts = p.findall("{*}run/{*}t")
            if not texts:
                texts = [etree.SubElement(runs[0], runs[0].tag[:-3]+"t")]
            for t in texts:
                t.text = ""
            if info["hint"] in ("온라인시점","지면시점") and key == info["hint"]:
                prefix = info["sample"].split(")")[0]+") "
                texts[0].text = prefix
                texts[min(1,len(texts)-1)].text += parts[0]
            else:
                texts[0].text = ("- " if key == "부제" and info["hint"] == "불릿형" and parts[0] else "") + _value_with_wrapper(info, parts[0])
            if len(parts) > 1:
                # Preserve the outer field delimiters once around the whole replacement.
                tail = p.findall("{*}run/{*}ctrl/{*}fieldEnd")
                prev = p
                for line in parts[1:]:
                    new = etree.Element(p.tag, dict(p.attrib, id="2147483648", pageBreak="0", columnBreak="0"))
                    run = etree.SubElement(new, runs[0].tag, runs[0].attrib)
                    etree.SubElement(run, texts[0].tag).text = line
                    prev.addnext(new)
                    prev = new
                for end in tail:
                    run.append(end.getparent())
    return {p for nodes in groups.values() for p, _ in nodes}
