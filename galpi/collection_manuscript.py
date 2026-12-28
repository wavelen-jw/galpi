"""Bind the one-page manuscript to validated local values before typesetting."""

from collections import defaultdict
from decimal import Decimal
import re
from typing import Any

from . import collection_analysis as analysis, collection_revision as revision

SECTIONS = ("조사 개요", "제출 현황", "주요 결과", "향후 조치")
KEYS = ("overview", "status", "analysis", "actions")
SLOT = re.compile(r"\{([A-Z]+[0-9_]*|[가-힣]+)\}")


# A rejection can be shown even before the first successful publication.
# Keep the diagnostic useful without retaining model text, names or values.
_REASONS = {
    "structure": ("format", "보고서의 제목과 문단 구성을 확인하지 못했습니다."),
    "title": ("format", "보고서 제목을 확인하지 못했습니다."),
    "section": ("format", "보고서 항목의 제목이나 구성을 확인하지 못했습니다."),
    "missing_section": ("format", "필수 항목의 본문이 빠졌습니다."),
    "paragraph": ("format", "본문 문단을 구분하지 못했습니다."),
    "number": ("number", "수치와 단위를 집계 근거에 연결하지 못했습니다."),
    "change_amount": ("number", "정정 후 전체 값을 증감량으로 표시했습니다. 변동 사유와 현재 값을 구분하세요."),
    "ambiguous_number": ("number", "같은 값의 집계 항목이 여럿이라 수치의 근거를 구분하지 못했습니다."),
    "unit": ("number", "수치의 단위가 제출 자료와 다릅니다."),
    "missing_total": ("number", "주요 집계값이 원고에서 빠졌습니다."),
    "reading": ("agency", "기관별 분석에서 반영 기관이 빠졌거나 구분되지 않았습니다."),
    "agency": ("agency", "현재 반영한 기관과 연결되지 않는 기관 표시가 있습니다."),
    "owner": ("agency", "기관과 해당 실적·사업·조건의 출처가 일치하지 않습니다."),
    "reference": ("evidence", "현재 반영 자료에서 인용한 근거를 찾지 못했습니다."),
    "missing_status": ("evidence", "기준 시각·제출 현황·기한 중 누락된 항목이 있습니다."),
    "deadline": ("evidence", "제출 기한을 결과나 후속 일정의 근거로 사용했습니다."),
}


class Unavailable(Exception):
    """Cannot issue, finish or verify the authorised report."""


class InvalidManuscript(Unavailable):
    """A completed draft failed structure or evidence checks."""

    def __init__(self, code="structure", section=None, paragraph=None):
        self.code = code
        self.category, reason = _REASONS[code]
        position = SECTIONS[section] if section is not None else ""
        if paragraph is not None:
            position += f" {paragraph}문단"
        self.reason = f"{position} · {reason}" if position else reason
        super().__init__(self.reason)


# Accept equivalent headings, whitespace and list markers, retaining the
# standard section and line identities used for prior edits and HWPX layout.
_HEADINGS = {
    "조사개요": 0, "보고개요": 0, "개요": 0,
    "제출현황": 1, "취합현황": 1, "접수현황": 1, "제출": 1,
    "주요결과": 2, "주요성과": 2, "조사결과": 2,
    "향후조치": 3, "후속조치": 3, "향후계획": 3, "남은조치": 3,
}
_BULLET = re.compile(r"^(?:[○◯◦●•]|[-*·ㅇo](?=\s))\s*")
_PRESENTATION = re.compile(
    r"(?:\((?:변동|변동 내역|증감|증감 내역|직전 확정본 대비|직전 확정본과 비교)\)\s*)?"
    r"(?:직전 확정본 대비\s*)?(\{비교표\}|\{변동요약\})[.]?"
)
_NUMBER = re.compile(rf"([+-]?(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+|[0-9]+)(?:\.[0-9]+)?)\s*({analysis.UNITS})")
_PARTICLE = (
    r"(?=(?:은|는|이|가|을|를|과|와|으로|로|에|의|에서|까지|이다|이며|으로서|만|입니다|이고|으로는|으로도|임|인)?(?![가-힣]))"
)
_LITERAL = re.compile(r"(?:(?<![\w.,+~%/−–-])|(?<=총))" + _NUMBER.pattern + _PARTICLE + r"(?![%/~])")
_DELTA = re.compile(
    rf"\{{([MA][0-9_]+)\}}\s*(?:{analysis.UNITS})?\s*(?:만큼\s*)?"
    r"(?:추가|증가|감소|증액|감액|늘어|줄어)"
)


def _lines(text):
    for line in text.splitlines():
        line = line.replace("**", "").strip()
        if not line:
            continue
        yield re.sub(r"\{\s*([A-Z]+[0-9_]*|[가-힣]+)\s*\}", r"{\1}", line)


def _body(lines):
    for line in lines:
        heading = re.sub(r"^(?:#{1,6}|□)\s*", "", line)
        heading = re.sub(r"^(?:[0-9]+[.)]|[①-⑳])\s*", "", heading)
        key = re.sub(r"\s", "", heading.strip("():："))
        if key in _HEADINGS:
            yield "### " + SECTIONS[_HEADINGS[key]]
        elif line.startswith("#"):
            yield "### " + heading
        elif line.startswith("□"):
            yield line
        else:
            yield "○ " + _BULLET.sub("", line)


def _totals(slots):
    totals = defaultdict(list)
    for key, value in slots.items():
        # A partial total also needs its coverage. Do not infer that scope
        # from a bare number or substitute a particular agency's figure.
        if re.fullmatch(r"M\d+", key) and (amount := _NUMBER.fullmatch(value)):
            totals[Decimal(amount[1].replace(",", "")), amount[2]].append(key)
    return totals


def _bind(raw, slots, totals, section, paragraph):
    # Bind a literal survey period only to the confirmed title, never to a
    # delivery date or result. Keep every other numeric check in force.
    if section in (0, 2) and "기간" in slots:
        period = r"\s*".join(map(re.escape, slots["기간"].split()))
        raw = re.sub(r"(?<![\d.\-+])" + period + r"(?!\d)", "{기간}", raw)
    if section == 0 and "대상" in slots:
        raw = re.sub(r"(?<![\d.,\-+])" + re.escape(slots["대상"]) + r"(?=\s|의|을|이|에|에서|과|$)", "{대상}", raw)
    if section == 1:
        for key in ("현황", "기준", "기한"):
            value = slots.get(key, "")
            if re.search(r"\d", value):
                raw = re.sub(r"(?<![\d.\-+])" + re.escape(value) + r"(?!\d)", "{" + key + "}", raw)
    rest = SLOT.sub("", raw)
    if not raw or raw.startswith(("|", "```")) or re.search(r"[@<>\x00-\x1f]|://", rest):
        raise InvalidManuscript("paragraph", section, paragraph)
    if "{" in rest or "}" in rest:
        raise InvalidManuscript("reference", section, paragraph)
    refs = SLOT.findall(raw)
    for ref in refs:
        if ref not in slots:
            problem = "agency" if re.fullmatch(r"A[0-9]+", ref) else "reference"
            raise InvalidManuscript(problem, section, paragraph)
    if "기한" in refs and section > 1:
        raise InvalidManuscript("deadline", section, paragraph)
    if re.search(r"\d", rest):
        # A formatter can spell out the computed aggregate. Only restore a
        # unique exact value + unit in an aggregate paragraph. An agency's
        # result, a ratio or a range must keep its own source reference.
        if any(re.fullmatch(r"[ACQ]\d+(?:_\d+)?", ref) for ref in refs):
            raise InvalidManuscript("number", section, paragraph)
        if any(name and name in rest for ref, name in slots.items() if re.fullmatch(r"A\d+", ref)):
            raise InvalidManuscript("number", section, paragraph)

        def bind(match):
            keys = totals.get((Decimal(match[1].replace(",", "")), match[2]))
            if not keys:
                raise InvalidManuscript("number", section, paragraph)
            if len(keys) != 1:
                raise InvalidManuscript("ambiguous_number", section, paragraph)
            return "{" + keys[0] + "}"

        raw = _LITERAL.sub(bind, raw)
        if re.search(r"\d", SLOT.sub("", raw)):
            raise InvalidManuscript("number", section, paragraph)
    return raw


def _ownership(raw, section, paragraph):
    owners = {r for r in SLOT.findall(raw) if re.fullmatch(r"A[0-9]+", r)}
    # A comparison may first name both projects and then detail each in
    # a separate sentence. Whole-survey totals do not identify an agency.
    for sentence in re.split(r"(?<=[.!?])\s+", raw):
        refs = [r for r in SLOT.findall(sentence) if r in owners or "_" in r]
        pairs = list(zip(refs[::2], refs[1::2]))
        if pairs and len(refs) % 2 == 0 and all(
            re.fullmatch(r"A[0-9]+_[0-9]+", value) and name in owners for value, name in pairs
        ):
            if any(value.split("_")[0] != name for value, name in pairs):
                raise InvalidManuscript("owner", section, paragraph)
            continue
        current = None
        for ref in refs:
            if ref in owners:
                current = ref
            elif owners or ref.startswith(("C", "Q")):
                owner = "A" + ref[1:].split("_")[0]
                if owner not in owners or (current and current != owner):
                    raise InvalidManuscript("owner", section, paragraph)


def resolve(text, slots, section=None, paragraph=None):
    """Korean particles depend on the local value, which may be hidden from the model."""

    # A formatter can leave a verbatim gloss immediately beside its quote
    # token. Keep the verified token, never rewrite a paraphrase or an edit.
    for key in set(SLOT.findall(text)):
        if not key.startswith("Q") or not (quote := slots[key].rstrip(".").strip()):
            continue
        literal = r"\s+".join(map(re.escape, quote.split()))
        token = re.escape("{" + key + "}")
        text = re.sub(rf"(?<!\S){literal}\s+(?={token})", "", text)
        text = re.sub(rf"({token})\s+{literal}(?=\s|[.,;]|$)", r"\1", text)

    def render(match):
        value = slots[match[1]]
        particle = match[3] or ""
        # A whole sentence followed by a particle needs quotation marks.
        if (particle and match[1].startswith("Q") and value.rstrip(".").endswith("다")
                and not match[2] and (not match.start() or text[match.start()-1] not in "「『“‘\"'")):
            value = "“" + value + "”"
        end = value.rstrip(".)」』”’ ")
        if particle and end and "가" <= end[-1] <= "힣":
            last = (ord(end[-1]) - ord("가")) % 28
            for consonant, vowel in (("은", "는"), ("이", "가"), ("을", "를"), ("과", "와"), ("으로", "로")):
                if particle in (consonant, vowel):
                    particle = consonant if last and (last != 8 or vowel != "로") else vowel
                    break
        return value + match[2] + particle

    def strip_duplicate(match):
        key, suffix = match.groups()
        amount = key.startswith(("M", "G")) or (key.startswith("A") and "_" in key)
        if key.startswith("Q") and suffix in ".,;" and slots[key].endswith("."):
            return "{" + key + "}"
        if amount and re.fullmatch(analysis.UNITS, suffix):
            unit = re.search(rf"({analysis.UNITS})(?:\(|$)", slots[key])
            # A generic counter before a noun can repeat a specific count.
            generic = suffix == "개" and unit and unit[1] in ("건", "곳", "개소", "회")
            if unit and unit[1] != suffix and not generic:
                raise InvalidManuscript("unit", section, paragraph)
            if unit:
                return "{" + key + "}"
        if key in ("기준", "기한") and slots[key].endswith(suffix):
            return "{" + key + "}"
        return match[0]

    def repeated_word(match):
        key, word = match.groups()
        return "{" + key + "}" if slots[key].split()[-1:] == [word] else match[0]

    text = re.sub(r"\{(Q\d+_\d+)\}\s+([가-힣]+)(?![가-힣])", repeated_word, text)
    text = re.sub(r"(?<=\})(?=\{)", " ", text)
    text = re.sub(r"(?<![가-힣])기관\s+(?=\{A[0-9]+\})", "", text)
    text = re.sub(r"(\{G\d+\})\s+기관(?=[은는이가을를의도과와에으]|\s|$)", r"\1", text)
    text = re.sub(r"(?<![가-힣])(기준|현황)\s*\{\1\}", r"{\1}", text)
    text = re.sub(SLOT.pattern + rf"\s*(기준|[.,;]|{analysis.UNITS})" + _PARTICLE, strip_duplicate, text)
    return re.sub(SLOT.pattern + r"([」』”’]?)(?:(으로|로|은|는|이|가|을|를|과|와)(?![가-힣]))?", render, text)


def manuscript(text, slots, previous=None, *, recover_calculation=False, current_totals=()):
    """Resolve identifiers only in the finished manuscript, never in provider history."""
    lines = _lines(text)
    title = re.sub(r"^#{1,3}\s*", "", next(lines, ""))
    # The formatter can put the survey period after the subject. Exempt
    # exactly one verified period, never a second date or a free number.
    period = slots.get("기간", "")
    if period:
        title = title.replace("{기간}", period, 1)
    title_words = title.replace(period, "", 1).strip() if period else title
    if not title_words or re.search(r"[#{}@<>\d]|://", title_words):
        raise InvalidManuscript("title")
    totals = _totals(slots)
    counts = [0] * len(SECTIONS)
    rows = []
    section = -1
    caption = ""
    paragraph = 0
    presentation = None
    used = set()
    for line in revision.paragraphs(_body(lines), previous):
        if line.startswith("### "):
            if caption and not paragraph:
                raise InvalidManuscript("missing_section", section)
            caption = line[4:].strip()
            # Task-specific headings use the same evidence rules as findings.
            # No numbers, inline formatting or source references in captions.
            if not re.fullmatch(r"[가-힣a-zA-Z][가-힣a-zA-Z ·ㆍ,()\-]*", caption):
                raise InvalidManuscript("section")
            section = SECTIONS.index(caption) if caption in SECTIONS else 2
            paragraph = 0
            continue
        # The planning-report formatter can group several bullets under a
        # square caption. The HWPX host supplies its own section captions.
        if section >= 0 and re.fullmatch(r"□ [^{}@<>\d\[\]]+", line):
            continue
        if not line.startswith("○ "):
            raise InvalidManuscript("section")
        if section < 0:
            # The formatter sometimes places the lead directly below the title.
            section, caption = 2, SECTIONS[2]
        raw = line[2:].strip()
        link = revision.LINK.search(raw)
        if link:
            raw = (raw[:link.start()] + raw[link.end():]).strip()
            if revision.LINK.search(raw):
                raise InvalidManuscript("paragraph", section, paragraph + 1)
        if section == 2 and (marker := _PRESENTATION.fullmatch(raw)):
            presentation = marker[1]
            paragraph += 1
            continue
        counts[section] += 1
        paragraph += 1
        number = counts[section]
        supplement = section == 2 and raw.startswith("(부연) ")
        if supplement:
            raw = raw.removeprefix("(부연) ").strip()
        repair = ""
        try:
            raw = _bind(raw, slots, totals, section, number)
        except InvalidManuscript as exc:
            # Never loosen numeric validation or reuse a failed sentence.
            # A complete locally verified calculation can replace one unlinked
            # finding. Leave protected revisions and all other guards intact.
            if (not recover_calculation or exc.code not in ("number", "ambiguous_number")
                    or section != 2 or link or previous or "계산" not in slots or "계산" in used
                    or "M1" not in used):
                raise
            raw = "{계산}"
            repair = (exc.reason + " 해당 문단만 제출본의 세부 합계와 비중으로 다시 작성했습니다. "
                      "기관별 집계표와 제출 원문을 확인하세요.")
        # A value can carry a valid source reference and still be the
        # wrong operand. Transition phrases such as '…으로 증가' are valid.
        if current_totals and any(m[1] in current_totals for m in _DELTA.finditer(raw)):
            raise InvalidManuscript("change_amount", section, number)
        # Remove only an exact duplicate caption, never an edited sentence
        # or a parenthesis carrying scope, evidence or a separate judgement.
        lead = re.fullmatch(r"\(([가-힣A-Za-z ·]+)\)\s+(.+)", raw)
        if lead and (
            lead[1] == caption or lead[2].startswith(lead[1] + " ")
            or any(slots.get(k) == lead[1] for k in SLOT.findall(lead[2]) if k.startswith("C"))
        ):
            raw = lead[2]
        _ownership(raw, section, number)
        refs = SLOT.findall(raw)
        used.update(refs)
        value = resolve(raw, slots, section, number)
        key = KEYS[section]
        if number > 1:
            key = "examples" if section == 2 and number == 2 else f"{key}{number - 1}"
        row: dict[str, Any] = dict(id=key, section=caption, auto=value, short=value, refs=refs, raw=raw)
        if repair:
            row["repair"] = repair
        if supplement and not any(ref.startswith("M") or ref in ("기한", "기준", "현황") for ref in refs):
            row["supplement"] = True
        if link:
            row.update(link=link[2], added=link[2] == "+", invalidated=bool(link[1]))
        rows.append(row)
    if not counts[2] or not paragraph:
        raise InvalidManuscript("missing_section", section if caption and not paragraph else 2)
    if not {"기한", "기준", "현황"} <= used:
        raise InvalidManuscript("missing_status")
    if "M1" in slots and "M1" not in used:
        raise InvalidManuscript("missing_total")
    if presentation:
        rows[0]["presentation"] = presentation
    revision.link(rows, previous)
    return title, rows
