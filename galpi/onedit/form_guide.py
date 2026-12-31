"""Owner-only first draft of a mapping. Never persist it or send source text to a model."""
from collections import Counter
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException
import lxml.etree as ET

from ..plugin_privacy import CONTACT
from . import form_scope, layout_map as layout, repeat_rows, template_fill
from .policy import check

_BANNER = {"보도자료", "보도참고자료", "보도설명자료", "설명자료", "참고자료", "보도해명자료", "공동보도자료"}
_TIMES = {"보도", "보도일시", "보도시점", "보도일자", "배포", "배포일", "배포일시", "배포시점", "배포일자"}
_LABELS = layout.LABELS | _BANNER | _TIMES | {"인터넷", "온라인", "지면", "문의", "팩스", "이메일", "담당", "소속"}
_DATE = re.compile(r"^[\[(〈<‘’']*(?:[12]\d{3}[.년/-]\d{1,2}[.월/-]?(?:\d{1,2}일?)?|[0-9]{1,2}[./]\d{1,2})(?:[.\s(월화수목금토일)0-9:시분~,/-]|오전|오후|조간|석간|이후|부터|까지)*[\])〉>]*$")
_SERIAL = re.compile(r"^[가-힣]*(?:공고|고시|훈령|예규)제?\d{3,}")
_PHONE = re.compile(r"0\d{1,3}[-) ]\s*\d{3,4}[- ]\d{4}")
_CELL = re.compile(r"(구역 \d+ · 표 \d+) · (\d+)행 (\d+)열")


def _compact(x):
    return "".join(x.split()).rstrip(":：")


def _pairs(items):
    """One label, one adjacent position, no repeats or merged-cell guesses."""
    rows = {}
    for x in items:
        m = _CELL.fullmatch(x["location"])
        if m:
            rows.setdefault((m[1], m[2]), {}).setdefault(int(m[3]), []).append(x)
    candidates = {}
    for cols in rows.values():
        if set(cols) != {1, 2} or len(cols[1]) != 1 or len(cols[2]) != 1:
            continue
        label, value = cols[1][0], cols[2][0]
        if label.get("merged") or value.get("merged"):
            continue
        key = _compact(label["sample"])
        if key in _BANNER | _TIMES or not re.fullmatch(r"[가-힣]{2,16}", key):
            continue
        if key in _LABELS or not value["length"]:
            candidates[value["id"]] = key
    counts = Counter(candidates.values())
    return {k: v for k, v in candidates.items() if counts[v] == 1}


def _metadata(x):
    text = _compact(x["sample"])
    return (x.get("_pageEntry") or text in _LABELS or text in ("목차", "차례") or _DATE.fullmatch(text) or _SERIAL.match(text)
            or re.match(r"^[\[(〈<][‘’']?(?:\d{2,4}[.년/-])?\d{1,2}[./월]\d{1,2}", text)
            or text.startswith(("보도시점", "보도일시", "배포일시"))
            or _PHONE.search(text) or CONTACT.search(x["sample"]))


def _top(items, guides):
    # Wide cells and flowing paragraphs first. A short, centered heading
    # can also fit in a narrower cell (e.g. a speech cover).
    options = set(guides.get("title", []))
    ranks = []
    for i, x in enumerate(items[:32]):
        if x["hint"] not in ("문자", "불릿형", "소제목형") or _metadata(x):
            continue
        if len(_compact(x["sample"])) < 3 or x["length"] > 100:
            continue
        font = x.get("fontPt", 0)
        if x["id"] not in options and " · 표 " in x["location"]:
            size = x.get("_size")
            if not (x.get("centered") and font >= 18 and size and size[0] >= 900*font and size[1] >= font*100):
                continue
        ranks.append((-font, not x.get("centered"), i, x))
    return min(ranks)[3] if ranks else None


def _body(items, title, guides):
    after = items[items.index(title)+1:]
    table = title["location"].split(" · ")[1]
    outside = [x for x in after if x["location"].split(" · ")[1] != table]
    nearby = [x for x in outside[:12] if " · 표 " not in x["location"] and not _metadata(x)]
    prose = [x for x in nearby if x["length"] >= 12 and not x.get("centered")
             and 11 <= x.get("fontPt", 12) <= 20 and not x["sample"].lstrip().startswith(("※", "*"))]
    if prose:
        # An explicit page break can strand an emptied cover on its own
        # page. Offer an existing writing line below the heading instead.
        if prose[0].get("_page",0) > title.get("_page",0):
            cover = [x for x in nearby if not x["length"] and not x.get("_tight")
                     and x.get("_page") == title.get("_page") and 10 <= x.get("fontPt",0) <= 20]
            if cover:
                return min(cover, key=lambda x: abs(x["fontPt"] - 14))
        return prose[0]
    spaces = [x for x in nearby[:6] if not x["length"] and x.get("fontPt", 12) <= 18 and not x.get("_tight")]
    if spaces:
        best = min(spaces, key=lambda x: abs(x.get("fontPt", 14) - 14))
        if best.get("fontPt", 12) >= 9 or len(outside) > 12 and len(nearby) <= 2:
            return best
    # A cover grid may end in a full-width writing row. A table of
    # contacts or an annex several tables later is a poor substitute.
    if after and after[0].get("_emptyRow") and after[0]["location"].split(" · ")[1] == table:
        return after[0]
    options = {x["id"]: x for x in outside if not _metadata(x) and not (x.get("centered")
               and x.get("fontPt", 0) > 18 and x["length"] < 30)}
    return next((options[k] for k in guides.get("body", []) if k in options),
                next((x for x in nearby if x["id"] in options), None))


def _pick(items, guides, press):
    explicit = {x["id"]: m[1] for x in items if x["length"] <= 100
                and (m := template_fill.SLOT.fullmatch(x["sample"].strip()))
                and re.fullmatch(r"[^{}\x00-\x1f]{1,64}", m[1])}
    if explicit:
        return explicit, "표시한 항목", False
    pairs = _pairs(items)
    labels = {_compact(x["sample"]) for x in items[:32]}
    headline = _top(items, guides)
    body = _body(items, headline, guides) if headline else None
    if pairs and (not body or len(pairs) >= 2 and not (labels & (_BANNER | _TIMES))):
        return pairs, "표의 항목과 오른쪽 값", False
    if headline and body:
        return {headline["id"]: "제목", body["id"]: "본문"}, "제목과 본문", press
    return {}, "직접 위치 선택 필요", False


def _writing_row(root, p, cell, size):
    if not size or size[0] < 32000 or size[1] < 2300:
        return False
    table = next(cell.iterancestors("{*}tbl"), None)
    address, span = cell.find("{*}cellAddr"), cell.find("{*}cellSpan")
    if table is None or address is None or span is None or not table.get("colCnt"):
        return False
    return (address.get("colAddr") == "0" and span.get("rowSpan") == "1"
            and span.get("colSpan") == table.get("colCnt")
            and layout._units(address.get("rowAddr"))+1 == layout._units(table.get("rowCnt"))
            and list(cell.iter("{*}p")) == [p]
            and all(e.find("{*}pageHiding") is not None for e in p.findall("{*}run/{*}ctrl"))
            and layout._table_anchor(p, root) is not None)


def _propose(raw, press):
    """Use the same bounded section parser and valid cut points as the range picker."""
    with ZipFile(BytesIO(raw)) as z:
        form_scope._entries(z)
        root, rows = form_scope._read(z, None, samples=False)
    styles = layout._styles(raw)
    # A short gap can use a normal font with 50% line spacing. Prefer
    # another original paragraph that can actually hold several lines.
    tight = set()
    if styles:
        header = next(iter(styles.values())).getroottree().getroot()
        tight = {p.get("id") for p in header.iter("{*}paraPr")
                 if any(s.get("type") == "PERCENT" and 0 < layout._units(s.get("value")) < 100
                        for s in p.iter("{*}lineSpacing"))}
    pages = {}
    page = 0
    for block in root:
        page += block.get("pageBreak") == "1"
        pages[block] = page
    items = []
    for p, item in layout.targets(root, 0, repeats=False):
        x: dict = dict(item)
        block = p
        while block.getparent() is not root:
            block = block.getparent()
        x["_page"] = pages[block]
        x["_para"] = p.get("paraPrIDRef")
        x["_tight"] = x["_para"] in tight
        if p.find("{*}run/{*}t/{*}tab") is not None and re.search(r"[0-9]+\s*$", layout.paragraph_text(p)):
            x["_pageEntry"] = True
        if p.getparent() is not root:
            cell = next(p.iterancestors("{*}tc"), None)
            size = cell.find("{*}cellSz") if cell is not None else None
            x["_size"] = ((layout._units(size.get("width")), layout._units(size.get("height")))
                          if size is not None else False)
            if cell is not None and not x["length"] and len(items) < 128:
                x["_emptyRow"] = _writing_row(root, p, cell, x["_size"])
        items.append(x)
    slots, mode, is_press = _pick(items, layout.guides(raw, items, styles), press)
    if not slots:
        return None
    last = max(int(k.split("_")[1]) for k in slots)
    used = next(r["through"] for r in rows if r["lastIndex"] >= last)
    safe = form_scope._closed_rows(root, rows)
    if any(row["through"] == used for row in safe):
        return slots, mode, is_press, used, False
    if used in form_scope._field_cuts(root):
        return slots, mode, is_press, used, True
    end = next((r["through"] for r in safe if r["through"] > used), None)
    if end:
        return slots, mode, is_press, end, False


def analyze(raw, handle, stamp, press, *, full=True):
    try:
        draft = _propose(raw, press)
        if draft:
            slots, mode, is_press, through, flatten = draft
            # A form with named fields or a ledger may have fixed instructions
            # after the last value, and other fields in subsequent sections.
            if full and mode != "제목과 본문":
                try:
                    whole = layout.describe(raw, handle, stamp)
                except HTTPException:
                    pass
                else:
                    return _plan(whole, *_pick(whole["items"], whole["guides"], press))
            data = layout.scoped(raw, through, flatten)
            scan = layout.describe(data, handle, stamp, through, flatten)
            check(slots.keys() <= {x["id"] for x in scan["items"]}, "editor_template_slots", 422)
            return _plan(scan, slots, mode, is_press)
    except (HTTPException, BadZipFile, KeyError, RuntimeError, ValueError, TypeError, OSError, ET.XMLSyntaxError):
        # A blocked prefix cannot be derived. Only allow the same full-document
        # scan available to this owner in the manual selector.
        pass
    check(full, "editor_template_positions", 413)
    scan = layout.describe(raw, handle, stamp)
    return _plan(scan, *_pick(scan["items"], scan.get("guides", {}), press))


def _plan(scan, slots, mode, is_press) -> dict:
    props = {}
    if "본문" in slots.values():
        body = next(x for x in scan["items"] if slots.get(x["id"]) == "본문")
        if body.get("canFlow"):
            props[body["id"]] = dict(overflow="afterTable")
        if body.get("fontPt", 12) < 9 or (not body["length"] and body.get("fontPt", 12) > 18):
            styles = [s for s in scan["textStyles"] if 12 <= s["pt"] <= 15]
            if styles:
                props.setdefault(body["id"], {})["textStyle"] = min(styles, key=lambda s: abs(s["pt"] - 14))["id"]
    if mode == "제목과 본문":
        # A proposal only. Never treat a previous date, contact or paragraph
        # as a permanent instruction or silently approve any image for sharing.
        for x in scan["items"]:
            if x["length"] and _compact(x["sample"]) not in _LABELS:
                slots.setdefault(x["id"], "비우기")
    review = []
    for item in scan["items"]:
        if slots.get(item["id"]) == "제목" and (item.get("fontPt", 14) < 12 or item["length"] > 72):
            review.append("제목의 크기와 줄바꿈을 확인하세요.")
        if slots.get(item["id"]) == "본문":
            if item["sample"].lstrip().startswith(("※", "*")) or item.get("centered") or item.get("fontPt", 14) < 10:
                review.append("가운데 정렬·주석·여백용 위치는 본문 글자 모양과 정렬을 확인하세요.")
            if " · 표 " in item["location"]:
                review.append("표 안에 본문이 있습니다. 첫 문단이 길면 칸을 벗어날 수 있습니다.")
    return dict(scan=scan, slots=slots, properties=props, mode=mode, press=is_press, review=review,
                clearOtherText=bool(mode == "제목과 본문" and scan.get("unmappedText", {}).get("clearable")))


def _emptied_boxes(root, positions, slots):
    """Report only plain, single-cell boxes emptied entirely by the mapping."""
    ids = {p: item["id"] for p, item in positions}
    for table in root.findall("{*}p/{*}run/{*}tbl"):
        cells = table.findall("{*}tr/{*}tc")
        if len(cells) != 1:
            continue
        first = None
        for p in cells[0].findall("{*}subList/{*}p"):
            key = ids.get(p)
            if not key or slots.get(key) not in (None, "비우기"):
                break
            if layout.paragraph_text(p).strip():
                if key not in slots:
                    break
                first = first or key
        else:
            if first:
                yield first


def risks(raw, mapping, *, table_headers=None):
    """Review the scope actually kept. Return addresses and counts, never matched text."""
    keep = []
    sensitive = []
    emptied = []
    objects = images = protected = 0
    rules = mapping.get("properties", {})
    repeat = layout.uses_repeats(rules)
    with ZipFile(BytesIO(raw)) as z:
        for info, match in layout.checked_sections(list(template_fill.checked_entries(z))):
            root = ET.fromstring(z.read(info), ET.XMLParser(resolve_entities=False, no_network=True))
            check(not root.getroottree().docinfo.doctype, "editor_template", 422)
            images += sum(1 for _ in root.iter("{*}pic"))
            editable = set()
            positions = list(layout.targets(root, int(match[1]), details=repeat))
            emptied.extend(_emptied_boxes(root, positions, mapping["slots"]))
            replaced = repeat_rows.data_paragraphs(positions, rules, headers=table_headers)
            for p, item in positions:
                editable.add(p)
                if p in replaced:
                    continue
                key = item["id"]
                if (mapping["slots"].get(key) and rules.get(key, {}).get("missing") != "original"):
                    continue
                text = layout.paragraph_text(p).strip()
                if text and _compact(text) not in _LABELS:
                    keep.append(key)
                    if CONTACT.search(text) or _PHONE.search(text) or re.search(r"(담당자|성명|연락처)\s*[:：]", text):
                        sensitive.append(key)
            for p, locked in layout._unmapped_paragraphs(root, editable):
                if layout.paragraph_text(p).strip():
                    if locked:
                        protected += 1
                    elif not mapping.get("clearOtherText"):
                        objects += 1
    return dict(kept=keep, sensitive=sensitive, objects=objects, protected=protected, images=images,
                emptyBoxes=emptied)
