"""Private HWPX positions. Only structural hints may leave the mapping screen."""
from io import BytesIO
import re
from zipfile import ZipFile, BadZipFile

from fastapi import HTTPException
import lxml.etree as etree

from ..backend.store import digest
from .policy import check, ident, record
from .templates import LIST
from . import repeat_rows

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


def _pair(text):
    text = text.strip()
    if len(text) >= 3 and text[0]+text[-1] in ("()", "[]", "【】", "「」", "〈〉", "《》", "“”"):
        if text.count(text[0]) == text.count(text[-1]) == 1:
            return text[0], text[-1]


def paragraph_text(p):
    return "".join((t.text or "") + "".join(" " + (c.tail or "") for c in t)
                   for t in p.findall("{*}run/{*}t"))


def targets(root, section):
    positions = []
    for pair in _positions(root, section):
        check(len(positions) < LIMIT, "editor_size", 413)
        positions.append(pair)
    repeat_rows.describe(root, positions)
    yield from positions


def _positions(root, section):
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
                return all(etree.QName(child).localname in ("fwSpace", "nbSpace") and not len(child) for child in x)
            if etree.QName(x).localname != "ctrl" or len(x) != 1:
                return False
            c = x[0]
            return (etree.QName(c).localname == "fieldEnd" or
                    (etree.QName(c).localname == "fieldBegin" and c.get("type") == "CLICK_HERE"
                     and c.get("editable") == "1"))
        if not all(safe(x) for run in runs for x in run):
            continue
        text = paragraph_text(p)
        if cell is None and not text.strip():
            continue
        anchor = p
        loc = f"구역 {section+1} · 문단 {index+1}"
        if cell is not None:
            addr = cell.find("{*}cellAddr")
            table = next(cell.iterancestors("{*}tbl"), None)
            if addr is None or table is None:
                continue
            loc = f"구역 {section+1} · 표 {tables[table]} · {int(addr.get('rowAddr'))+1}행 {int(addr.get('colAddr'))+1}열"
            anchor = next(table.iterancestors("{*}p"), None)
        key = f"P{section}_{index}"
        following = anchor.getnext() if anchor is not None else None
        shape = []
        if following is not None and following.find(".//{*}pic") is not None:
            shape.append("다음 영역 그림")
        if pair := _pair(text):
            shape.append("괄호" if pair == ("(", ")") else "기호 " + "".join(pair))
        yield p, dict(id=key, shape=", ".join(shape), location=loc, sample=text[:100], length=len(text),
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
    check(isinstance(mapping, dict) and set(mapping) - {"properties"} == {"handle","sha256","slots"}, "editor_input",422)
    scan = inspect(store, db, owner, mapping["handle"])
    slots = mapping["slots"]
    check(scan["sha256"] == mapping["sha256"], "editor_changed",409)
    check(isinstance(slots, dict) and bool(slots) and slots.keys() <= {x["id"] for x in scan["items"]}
          and any(v != "비우기" for v in slots.values())
          and all(isinstance(v, str) and re.fullmatch(r"[^{}\x00-\x1f]{1,64}", v) and v.strip()==v
                  for v in slots.values()), "editor_template_slots", 422)

    properties = mapping.get("properties", {})
    check(isinstance(properties, dict) and properties.keys() <= slots.keys(), "editor_input", 422)
    for rule in properties.values():
        check(isinstance(rule, dict), "editor_input", 422)
        for key, value in rule.items():
            check(isinstance(value, str) and (
                value in OPTIONS.get(key, ()) or
                (key in ("prefix", "suffix", "headings", "listLabel", "endMark") and len(value) <= (80 if key=="headings" else 32)
                 and value.isprintable())), "editor_input", 422)
    repeat_rows.validate(scan["items"], slots, properties)


OPTIONS = dict(tableRows=("repeat",), rowNumber=("circled",), repeated=("original","join"), indent=("original","outline"), label=("auto","hide","show"), duplicate=("exclude","keep"),
               missing=("blank","remove","original"), size=("auto","fixed"),
               next=("auto","link","split"))


def _compact(label):
    return "".join(label.split())


_TAG = re.compile(r"^\(([^()\n]{1,24})\)\s*[:：]?\s*(\S.*)$")
_STRUCTURAL_FIELDS = {"비우기", "전체", "본문", "제목", "부제"}


def named_values(values, slots, groups=None):
    """Resolve one-to-one labels from the approved map, without guessing from prose."""
    names = {_compact(k) for k in slots.values()} - _STRUCTURAL_FIELDS
    exact = {}
    for label, value in values.items():
        key = _compact(label)
        if key in exact and exact[key] != value:
            exact[key] = None
        else:
            exact[key] = value
    result = {k: v for k, v in exact.items() if v}
    aliases = {}
    # A qualified key can supply the short field only when its qualifier is
    # itself mapped and the full key has no dedicated destination.
    candidates = {}
    for key, value in exact.items():
        if key in names or not value:
            continue
        matches = [key[i:] for i in range(1, len(key)) if key[:i] in names and key[i:] in names]
        if len(matches) == 1:
            candidates.setdefault(matches[0], []).append(key)
    for target, keys in candidates.items():
        if len(keys) == 1 and target not in exact:
            result[target] = exact[keys[0]]
            aliases[keys[0]] = target

    # Only standalone markers before the document title. Parse these before
    # interpreting punctuation inside values such as 12:00 as a separator.
    markers = {}
    for key, nodes in (groups or {}).items():
        for _, info in nodes:
            if sample := _TAG.fullmatch(info["sample"].strip()):
                markers.setdefault(_compact(sample[1]), set()).add(_compact(key))
    tagged = {}
    lines = values.get("전체", "").splitlines()
    title = next((i for i, line in enumerate(lines) if re.match(r"^#{1,2}\s+", line)), 0)
    for line in lines[:title]:
        if match := _TAG.fullmatch(line.strip()):
            tag = _compact(match[1])
            if not tag:
                continue
            # A shared prefix by itself is insufficient (e.g. 접수 and 접수자).
            targets = [tag] if tag in names else sorted(markers.get(tag, set()) & names)
            if len(targets) == 1:
                tagged.setdefault(targets[0], set()).add(match[2])
    for key, choices in tagged.items():
        if len(choices) == 1 and key not in exact and key not in candidates:
            result[key] = next(iter(choices))
    # Compatibility with existing explicit labels in saved editions.
    for mode in ("온라인", "지면"):
        for key in (f"보도시점({mode})",f"{mode}보도시점",mode):
            if key in result:
                result.setdefault(f"{mode}시점", result[key])
                break
    return result, aliases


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


def _trim_body(lines, slots, fields, properties, aliases):
    # Match only a contiguous, mapped label/value block at the very end.
    exclusions = {}
    for pos, key in slots.items():
        name = re.sub(r"\s+", "", key)
        rule = properties.get(pos, {})
        titles = exclusions.setdefault(name, set())
        # A field read only above the title cannot be a duplicate of a body line.
        if rule.get("duplicate") == "keep" or rule.get("repeated") == "join":
            exclusions[name] = None
        elif titles is not None:
            titles.update(h.strip() for h in rule.get("headings", "").split(",") if h.strip())
    titles = set()
    retained = []
    while lines:
        label, sep, text = lines[-1].replace("：", ":", 1).partition(":")
        field = aliases.get(_compact(label), _compact(label))
        if not sep or field not in exclusions or fields.get(field) != text.strip():
            break
        if exclusions[field] is None:
            retained.append(lines.pop())
        else:
            titles.update(exclusions[field])
            lines.pop()
    if retained:
        lines.extend(reversed(retained))
        return
    if titles and lines and re.sub(r"^#{1,6}\s+", "", lines[-1].strip()) in titles:
        lines.pop()


def _decorate(key, info, rule, text):
    if not text:
        if not rule and info["hint"] in ("온라인시점", "지면시점") and key == info["hint"]:
            return info["sample"].split(")")[0]+") ", ""
        return "", ""
    label = rule.get("label")
    if label in ("show", "hide"):
        text = re.sub(r"^\s*" + re.escape(key) + r"\s*[:：]\s*(?=\S)", "", text, count=1)
        if label == "show":
            text = key + ": " + text
    prefix = ""
    suffix = ""
    if info["hint"] in ("온라인시점","지면시점") and key == info["hint"]:
        prefix = info["sample"].split(")")[0]+") "
    elif (key == "부제" or rule) and info["hint"] == "불릿형":
        prefix = "- "
    elif rule and info["length"] == len(info["sample"]) and (pair := _pair(info["sample"])):
        prefix, suffix = pair
    elif _value_with_wrapper(info, text) != text:
        prefix, suffix = "(", ")"
    prefix, suffix = rule.get("prefix", prefix), rule.get("suffix", suffix)
    if not rule:
        return prefix, text + suffix
    return ("" if text.startswith(prefix) else prefix), text + ("" if text.endswith(suffix) else suffix)


def apply(root, section, slots, values, used, pending, remaining, properties=None, links=None, retained=None, body=None):
    properties = properties or {}
    groups = {}
    positions = list(targets(root, section))
    repeated = repeat_rows.apply(positions, section, slots, properties, values, remaining, used)
    for p, info in positions:
        if properties.get(info["id"], {}).get("tableRows"):
            continue
        key = slots.get(info["id"])
        if key:
            groups.setdefault(key, []).append((p,info))
    fields, aliases = named_values(values, slots, groups)
    # An opt-in header list may span several labelled lines. Only combine
    # values above the title, never conflicting labels in a document body.
    header = re.split(r"(?m)^#{1,2}\s+", values.get("전체", ""), maxsplit=1)
    header_lines = header[0].splitlines() if len(header) == 2 else []
    for key, nodes in groups.items():
        name = _compact(key)
        value = fields.get(name, "")
        if name == "본문" and repeated:
            value = repeat_rows.exclude_bound_tables(value, repeated)
        if name not in _STRUCTURAL_FIELDS and all(
            properties.get(info["id"], {}).get("repeated") == "join" for _, info in nodes
        ):
            entries = []
            for line in header_lines:
                parts = re.split("[:：]", line, maxsplit=1)
                if len(parts) == 2 and _compact(parts[0]) == name and parts[1].strip():
                    entries.append(parts[1].strip())
            # Never fall back to a similarly named item in the body or a table.
            value = ", ".join(dict.fromkeys(entries))
        if key == "비우기":
            value = ""
        elif value:
            used[key] = value
        else:
            pending.add(key)
        lines = [s for s in value.splitlines() if s.strip()]
        check(len(lines) <= 500, "editor_size", 413)
        grids = {}
        if body and all(properties.get(info["id"], {}).get("size") != "fixed" for _,info in nodes):
            lines, grids = body.blocks(value, [p for p,_ in nodes], skip_empty=True)
        # Do not repeat a separate labelled footer in the body.
        if key == "본문":
            _trim_body(lines, slots, fields, properties, aliases)
        if body and len(nodes) == 1 and nodes[0][0].getparent() is root:
            body.align_ending(lines, grids, properties.get(nodes[0][1]["id"], {}))
        remaining[0] -= len(value)
        check(remaining[0] >= 0, "editor_size", 413)
        first = nodes[0][0]
        body_styles = {info["hint"]: runs[0].get("charPrIDRef")
                       for p, info in nodes if (runs := p.findall("{*}run")) and info["hint"] in ("소제목형", "문자")}
        for i,(p,info) in enumerate(nodes):
            rule = properties.get(info["id"], {})
            fixed = rule.get("size") == "fixed"
            if links is not None and rule.get("next") in ("link", "split"):
                # A cell's page relationship belongs to its enclosing block.
                anchor = list(p.iterancestors("{*}p"))
                links[anchor[-1] if anchor else p] = rule["next"]
            runs = p.findall("{*}run")
            if i >= len(lines) and key != "비우기":
                missing = rule.get("missing")
                if missing == "original":
                    if retained is not None:
                        retained.add(key)
                    continue
                if missing == "remove" or (i and not fixed and (lines or missing is None)):
                    last = nodes[max(0, len(lines)-1)][0]
                    if _remove_unused(p, first, last):
                        continue
            for cached in p.findall("{*}linesegarray"):
                p.remove(cached)
            parts = (lines[i:] if i == len(nodes)-1 else lines[i:i+1]) or [""]
            if fixed and len(parts) > 1:
                parts = [" ".join(parts)]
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
                t[:] = []
                t.text = ""
            prefix, content = _decorate(key, info, rule, parts[0])
            texts[0].text = prefix
            index = 1 if info["hint"] in ("온라인시점","지면시점") and len(texts)>1 else 0
            texts[index].text += content
            expanded = [p]
            if len(parts) > 1:
                # Preserve the outer field delimiters once around the whole replacement.
                tail = p.findall("{*}run/{*}ctrl/{*}fieldEnd")
                prev = p
                for line in parts[1:]:
                    new = etree.Element(p.tag, dict(p.attrib, id="2147483648", pageBreak="0", columnBreak="0"))
                    run = etree.SubElement(new, runs[0].tag, runs[0].attrib)
                    etree.SubElement(run, texts[0].tag).text = ("".join(_decorate(key, info, rule, line))
                                                               if rule else line)
                    expanded.append(new)
                    prev.addnext(new)
                    prev = new
                if links is not None and p in links:
                    links[prev] = links.pop(p)
                for end in tail:
                    run.append(end.getparent())
            if body and not fixed:
                for j, paragraph in enumerate(expanded, i):
                    body.place(paragraph, grids.get(j), rule)
    return {p for nodes in groups.values() for p, _ in nodes}
