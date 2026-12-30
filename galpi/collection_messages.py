"""Mailbox-independent request suggestions and matching of HWPX replies."""

from datetime import date, datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from io import BytesIO
import re
import unicodedata
import zipfile

from .backend.extraction import _xml, _XmlBudget, valid_empty_hwpx, MAX_UPLOAD
from .backend.store import digest, dump

KST = timezone(timedelta(hours=9))
ROUND_MARKER = re.compile(r"\[(취합-[0-9a-f]{16})\]", re.I)
CORRECTION = re.compile(
    r"(?<![가-힣a-z])(?:(?:정정|수정|보완)(?:본|분|안|제출|회신|송부)?|재제출|재송부|correction|revised)(?![가-힣a-z])",
    re.I,
)
CALENDAR = re.compile(r"(?:(20\d{2})\s*(?:년|[-./])\s*)?(\d{1,2})\s*(?:월|[-./])\s*(\d{1,2})(?:\s*일)?(?!\d)")


def clean(value):
    return " ".join(unicodedata.normalize("NFC", str(value or "")).replace("\0", "").split())


def reference(job):
    # Public round reference, independent of the private guest token.
    return "취합-" + digest(dump(("round", job)).encode())[:16]


def unmarked(title):
    return clean(ROUND_MARKER.sub(" ", title))


def stamp(msg):
    try:
        t = parsedate_to_datetime(str(msg["Date"]))
        return int((t if t.tzinfo else t.replace(tzinfo=KST)).timestamp())
    except (ValueError, TypeError, OverflowError, OSError):
        return 0


def people(msg, fields):
    result = {}
    for field in fields:
        for header in msg.get_all(field, []):
            for addr in header.addresses:
                if addr.domain and addr.username:
                    email = clean(addr.addr_spec).casefold()
                    result[email] = result.get(email) or clean(addr.display_name)
    return result


def recipients(msg):
    return [
        dict(email=email, name=name or email) for email, name in people(msg, ("To", "Cc", "Bcc")).items()
    ]


def parts(msg):
    # An attached .eml may refer to a different request or institution.
    if msg.get_content_maintype() == "message":
        return
    if msg.get_content_maintype() == "multipart":
        for child in msg.iter_parts():
            yield from parts(child)
    else:
        part = msg
        name = clean(part.get_filename())
        if name.lower().endswith(".hwpx") or part.get_content_type() == "application/hwp+zip":
            name = re.sub(r"[\\/\x00-\x1f]", "_", name)[:190]
            yield name if name.lower().endswith(".hwpx") else (name or "서식") + ".hwpx", part


def original(part):
    data = part.get_payload(decode=True)
    if not isinstance(data, bytes) or len(data) > MAX_UPLOAD or not valid_empty_hwpx(data):
        raise ValueError("attachment")
    return data


def suggestions(msg):
    content = msg.get_body(preferencelist=("plain", "html"))
    body = content.get_content() if content else ""
    if content and content.get_content_subtype() == "html":
        body = re.sub("<[^>]*>", " ", body)
    return deadline(clean(msg["Subject"]), str(body), stamp(msg))


def deadline(title, body, sent_at):
    sent = datetime.fromtimestamp(sent_at, KST).date() if sent_at else None
    found, marked = set(), set()
    for line in [title, *body.splitlines()]:
        for match in CALENDAR.finditer(line):
            if "월" in match[0] and not match[0].endswith("일"):
                continue
            year, month, day = match.groups()
            try:
                if not year:
                    if not sent:
                        continue
                    year = sent.year
                value = date(int(year), int(month), int(day))
                if sent and value < sent and not match[1] and sent.month == 12 and value.month == 1:
                    value = value.replace(year=value.year + 1)
                if sent and value < sent:
                    continue
            except ValueError:
                continue
            found.add(value)
            if re.search(r"기한|마감|까지|제출일|회신일", line):
                marked.add(value)
    dates = marked or found
    return next(iter(dates)).isoformat() if len(dates) == 1 else ""


def shape(data):
    # Only an identification hint for non-thread replies. Keep all bytes intact.
    with zipfile.ZipFile(BytesIO(data)) as z:
        section = _xml(z, "Contents/section0.xml", _XmlBudget())
        tables = []
        for table in section.findall(".//{*}tbl"):
            tables.append([(c.get("colAddr"), c.get("rowAddr")) for c in table.findall(".//{*}cellAddr")])
        return digest(dump(tables).encode()) if tables else ""


def period(title):
    result = {}
    for name, pattern in (
        ("year", r"(?<!\d)(20\d\d)(?!\d)"),
        ("month", r"(?<!\d)(\d{1,2})\s*월"),
        ("quarter", r"(\d)\s*분기"),
        ("round", r"(\d+)\s*(?:회차|차|회)(?![가-힣])"),
        ("half", r"(상|하)반기"),
    ):
        values = set(re.findall(pattern, title))
        if len(values) == 1:
            result[name] = next(iter(values)).lstrip("0")
    if pair := re.search(r"20\d\d[ ./-]+(0?[1-9]|1[0-2])(?:\D|$)", title):
        result["month"] = pair[1].lstrip("0")
    return result


def words(title):
    ignore = {
        "re",
        "fw",
        "fwd",
        "요청",
        "회신",
        "자료",
        "제출",
        "송부",
        "보고",
        "작성",
        "취합",
        "안내",
        "결과",
        "조사",
        "관련",
        "합니다",
        "제출합니다",
        "보냅니다",
        "서식",
        "첨부",
        "hwpx",
        "재송부",
    }
    return {
        s for s in re.findall(r"[가-힣a-z]{2,}", CORRECTION.sub(" ", title.casefold())) if s not in ignore
    }


def identify(msg, spec):
    """Ignore unrelated headers before fetching a body. Never infer a target from a display name alone."""
    title = clean(msg["Subject"])
    senders = people(msg, ("From",))
    if len(senders) != 1:
        return None
    sender, label = next(iter(senders.items()))
    ref = set(re.findall(r"<[^<>\s]+>", str(msg["References"]) + " " + str(msg["In-Reply-To"])))
    thread = bool(spec["message"] and spec["message"] in ref)
    if not thread and ref:
        # A reply to a different request with an overlapping subject is not this round.
        return None
    return identify_fields(spec, title, sender, label, stamp(msg), clean(msg["Message-ID"]), thread)


def identify_fields(spec, title, sender, label, stamp_at, message, thread, *, filenames=()):
    """Match structured mail fields and the provider's evidence of a reply relationship."""
    # A request sent to oneself may also be present in the inbox.
    if message and message == spec.get("message"):
        return None
    # A manually selected sent request may have its own reference, or none.
    # Never let a shared thread or the same month's template override another round's ID.
    markers = set(ROUND_MARKER.findall(title.casefold()))
    if markers:
        allowed = {spec.get("dispatch")}
        if not spec.get("dispatch"):
            allowed = {spec.get("job_reference"), *ROUND_MARKER.findall(spec["title"].casefold())}
        if len(markers) != 1 or not markers <= allowed:
            return None
        thread = True
    target = spec["addresses"].get(sender)
    if stamp_at and stamp_at < spec["time"]:
        return None
    subject, request = unmarked(title), unmarked(spec["title"])
    when = period(subject)
    expected = period(request)
    if any(key in expected and expected[key] != value for key, value in when.items()):
        return None
    request_words = words(request)
    common = words(subject) & request_words
    if not thread:
        if not target:
            return None
        if filenames:
            # A retitled reply may still name the round or the survey in its attachment.
            # No conflicting period in the subject can be overridden by a filename.
            for filename in filenames:
                common.update(words(filename) & request_words)
            if len(filenames) == 1:
                when = period(filenames[0]) | when
        if not common and not (
            filenames and expected and expected.items() <= when.items() and spec["shape"]
        ):
            return None
    reason = ""
    others = [
        name
        for name, mapped in spec.get("names", {}).items()
        if mapped != target and name and (label == name or name in title)
    ]
    if others:
        reason = "발신 주소와 표시된 기관명이 다릅니다."
    elif not target:
        reason = "요청을 보낸 주소와 발신자가 다릅니다. 기관을 확인하세요."
    elif not stamp_at:
        reason = "메일 발송 시각을 확인할 수 없습니다."
    elif spec.get("dispatch") and not markers:
        reason = "요청 번호가 없는 회신입니다. 이번 취합 자료인지 확인하세요."
    elif not thread:
        if any(key not in when for key in expected) or not expected:
            reason = "원 요청과의 회신 관계 또는 조사 기간이 불분명합니다."
        elif not common:
            reason = "조사 기간은 일치하지만 제목이 달라 해당 조사인지 확인하세요."
        elif len(common) < min(2, len(request_words)):
            reason = "제목 일부만 일치합니다. 해당 조사인지 확인하세요."
    return dict(
        target=target,
        sender=sender,
        subject=title,
        stamp=stamp_at,
        reason=reason,
        message=message,
        threaded=thread,
        correction=bool(CORRECTION.search(subject.replace(request, ""))),
    )


def evidence(header, spec, filename, data, count):
    item = dict(header)
    if count > 1:
        item["reason"] = "HWPX 첨부가 여러 개입니다. 반영할 버전을 확인하세요."
    elif not item["reason"]:
        expected = period(unmarked(spec["title"]))
        if any(
            name in filename for name, mapped in spec.get("names", {}).items() if mapped != item["target"]
        ):
            item["reason"] = "첨부 이름의 기관과 발신 주소가 다릅니다."
        elif any(k in expected and expected[k] != v for k, v in period(filename).items()):
            item["reason"] = "첨부 이름의 조사 기간이 다릅니다."
        elif spec["shape"] and shape(data) != spec["shape"]:
            item["structure"] = True
            item["reason"] = "요청 서식과 첨부 표 구성이 다릅니다."
        elif not item["threaded"] and not spec["shape"]:
            item["reason"] = "원 요청의 회신 관계와 서식 일치를 확인할 수 없습니다."
    return item
