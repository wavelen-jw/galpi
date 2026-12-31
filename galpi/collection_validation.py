"""Conservative, read-only comparison with the immutable HWPX request."""

from datetime import date
from io import BytesIO
import re
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError

from .backend.extraction import _tag, _xml, _XmlBudget, _hwpx_text
from .collection_messages import clean
from .team_access import original

REQUIRED = re.compile(r"필수(?!품)|^\s*[*＊]|[*＊]\s*$")
OPTIONAL = re.compile(r"선택|선택사항|해당\s*시|해당자만|선택적|필수\s*아님")
EXAMPLE = re.compile(r"^\s*[<[(【]?(?:작성\s*)?(?:예시|예|예제|ex(?:ample)?)(?:\s*[:：.\])>】]|\s+)", re.I)
PLACEHOLDER = re.compile(
    r"^(?:[-_…·.]+|[<[(【]?(?:필수\s*)?(?:입력|기재|작성)(?:하세요|란|해 주세요)?[>\])】]?)$"
)
NO_VALUE = re.compile(r"(?:해당|대상)\s*(?:없음|없습니다|무)|없음|n/?a|0(?:\.0+)?", re.I)


def text(node):
    # A nested table is checked separately, never flattened into its parent's label.
    parts = []
    stack = [node]
    while stack:
        item = stack.pop()
        if _tag(item) == "t":
            parts.append(_hwpx_text(item))
        elif _tag(item) != "tbl":
            if _tag(item) == "p":
                parts.append(" ")
            stack.extend(reversed(item))
    return clean("".join(parts))


def sections(raw):
    with ZipFile(BytesIO(raw)) as z:
        budget = _XmlBudget()
        names = sorted(
            (n for n in z.namelist() if re.fullmatch(r"Contents/section[0-9]+\.xml", n)),
            key=lambda n: int(n[16:-4]),
        )
        if not names:
            raise ValueError("missing section")
        for name in names:
            root = _xml(z, name, budget)
            yield [text(p) for p in root if _tag(p) == "p"], list(root.iterfind(".//{*}tbl"))


def grid(table):
    cells = {}
    for row, tr in enumerate(table.findall("{*}tr")):
        for col, cell in enumerate(tr.findall("{*}tc")):
            address, span = cell.find("{*}cellAddr"), cell.find("{*}cellSpan")
            r, c = (
                (int(address.get("rowAddr", row)), int(address.get("colAddr", col)))
                if address is not None
                else (row, col)
            )
            size = (
                (int(span.get("rowSpan", "1")), int(span.get("colSpan", "1"))) if span is not None else (1, 1)
            )
            if (r, c) in cells:
                raise ValueError("duplicate cell")
            cells[r, c] = (size, text(cell), bool(cell.find(".//{*}tbl") is not None))
    return cells


def reason(label, example, value):
    if not value or PLACEHOLDER.fullmatch(value):
        if REQUIRED.search(label) and not OPTIONAL.search(label):
            return "필수 입력란이 비어 있습니다."
        return ""
    if NO_VALUE.fullmatch(value):
        return ""
    if EXAMPLE.match(example) and (value == example or value == EXAMPLE.sub("", example).strip()):
        return "서식의 작성 예시가 그대로 남아 있습니다."
    if re.search("전자우편|이메일|e-?mail", label, re.I) and not re.fullmatch(r"[^\s@]+@[^\s@]+", value):
        return "이메일 주소 형식을 확인하세요."
    if re.search("전화번호|휴대폰 번호|휴대전화", label) and not re.search(r"[0-9]", value):
        return "전화번호에 숫자가 없습니다."
    if re.search("숫자만", label) and not re.fullmatch(r"[-+]?\d[\d,]*(?:\.\d+)?", value):
        return "숫자만 작성할 항목입니다."
    if re.search(
        "숫자 입력|인원수|인원 수|참여 인원|금액|수량|건수|[（(]\\s*(?:명|원|천원|건|개|%)[)）]", label
    ):
        if not re.search(r"\d", value):
            return "숫자로 작성할 항목입니다."
    if re.search("날짜|생년월일|연월일|작성일|yyyy", label, re.I):
        match = re.fullmatch(r"(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})[.일]?", value)
        if match:
            try:
                date(*map(int, match.groups()))
            except ValueError:
                return "달력에 없는 날짜입니다."
    return ""


def entry(value):
    return not value or EXAMPLE.match(value) or PLACEHOLDER.fullmatch(value)


def _repeat_headers(table, cells, *, source):
    """Recognize a flat native form table, never a fixed matrix with preprinted rows.

    The HWPX receipt carries no trusted mapping. Require the same rectangular
    geometry and empty prototype that the form's row editor accepts. Check XML
    order as well as logical addresses, which grid() alone cannot distinguish.
    """
    rows = table.findall("{*}tr")
    if not 2 <= len(rows) <= 301 or table.get("rowCnt") != str(len(rows)):
        return None
    width = len(rows[0].findall("{*}tc"))
    if (not 2 <= width <= 32 or table.get("colCnt") != str(width)
            or table.get("lock", "0") != "0" or table.find("{*}cellzoneList/{*}cellzone") is not None
            or table.find("{*}sz") is None or table.find("{*}pos") is None):
        return None
    headers = []
    for r, row in enumerate(rows):
        columns = row.findall("{*}tc")
        if len(columns) != width:
            return None
        for c, cell in enumerate(columns):
            addr, span, sub = (cell.find("{*}" + tag) for tag in ("cellAddr", "cellSpan", "subList"))
            if (addr is None or addr.get("rowAddr") != str(r) or addr.get("colAddr") != str(c)
                    or span is None or span.get("rowSpan") != "1" or span.get("colSpan") != "1"
                    or cell.get("protect", "0") != "0" or cell.get("name") or (r and cell.get("header") == "1")
                    or cell.find("{*}cellSz") is None or sub is None or not len(sub)
                    or (source and len(sub) != 1) or sub.find(".//{*}ctrl") is not None):
                return None
            # A picture or formula can be meaningful despite having no text.
            # It cannot safely become a blank row prototype.
            if source and (_tag(sub[0]) != "p" or sub[0].find("{*}run") is None
                           or any(_tag(child) != "t" for run in sub[0].findall("{*}run") for child in run)):
                return None
            _, value, nested = cells[r, c]
            if nested or (source and r and value):
                return None
            if not r:
                if entry(value) or len(value) > 100 or re.search(r"[|\\]", value):
                    return None
                headers.append(value)
    names = {"".join(name.split()) for name in headers}
    return headers if len(names) == width else None


def compare_table(base, reply, where):
    expected, got = grid(base), grid(reply)
    headers = _repeat_headers(base, expected, source=True)
    if headers:
        actual = _repeat_headers(reply, got, source=False)
        if actual and actual != headers:
            yield dict(location=f"{where} · 1행", reason="원본의 표 머리글 또는 열 순서가 바뀌었습니다.")
            return
        if actual:
            # Validate each submitted row against the blank prototype. Neither
            # the fixed cells in other tables nor either HWPX file is changed.
            expected = {(r, c): expected[min(1, r), c] for r, c in got}
        changed = not actual
    else:
        changed = (
            expected.keys() != got.keys()
            or any(expected[p][0] != got[p][0] for p in expected)
            or any(base.get(k) != reply.get(k) for k in ("colCnt", "rowCnt") if base.get(k) and reply.get(k))
        )
    if changed:
        yield dict(location=where, reason="원본과 표의 행·열 또는 셀 병합 구조가 다릅니다.")
        return
    # The analyzer also consumes this module's grid and placeholder rules.
    from .collection_analysis import check_totals

    yield from check_totals(base, reply, where)
    # A horizontal key/value form or a column heading above blank rows. Do not
    # assign a required marker to an arbitrary cell in a multi-column group.
    # A row of headings may govern the rows below. A lone marked key
    # followed by a blank entry on its right is a horizontal field instead.
    headings = all(
        not entry(value) and not nested for (r, _), (_, value, nested) in expected.items() if r == 0
    )
    labels = set()
    for (r, c), (_, before, nested) in expected.items():
        if nested or not entry(before):
            continue
        label_at = None
        for key in [(r, c - 1), (0, c)] if headings and r else [(r, c - 1)]:
            if key not in expected:
                continue
            size, value, inner = expected[key]
            if inner or entry(value) or size != (1, 1):
                continue
            if label_at is None:
                label_at = key
            elif REQUIRED.search(value) or OPTIONAL.search(value):
                adjacent = expected[label_at][1]
                if (REQUIRED.search(adjacent) or OPTIONAL.search(adjacent)) and bool(
                    OPTIONAL.search(adjacent)
                ) != bool(OPTIONAL.search(value)):
                    label_at = None
                else:
                    label_at = key
        label = expected[label_at][1] if label_at is not None else ""
        if label_at is not None:
            labels.add(label_at)
        problem = reason(label, before, got[r, c][1])
        if problem:
            loc = f"{where} · {r + 1}행 {c + 1}열"
            yield dict(location=loc + (" · " + label[:80] if label else ""), reason=problem)
    for r, c in sorted(labels):
        old = expected[r, c][1]
        if old != got[r, c][1] and (
            c == 0 or REQUIRED.search(old) or OPTIONAL.search(old) or not got[r, c][1]
        ):
            yield dict(
                location=f"{where} · {r + 1}행 {c + 1}열 · {old[:80]}",
                reason="원본의 항목명이 바뀌거나 누락됐습니다.",
            )


def compare(template, submitted):
    base, actual = list(sections(template)), list(sections(submitted))
    if len(base) != len(actual):
        yield dict(location="문서 구역", reason="원본과 구역 수가 다릅니다.")
    for section, ((paragraphs, tables), (body, received)) in enumerate(zip(base, actual), 1):
        prefix = f"{section}구역 · " if len(base) > 1 else ""
        if paragraphs and tables and paragraphs[0] and not entry(paragraphs[0]):
            title = paragraphs[0]
            if not re.search(r"[:：_<>□※]|입력|작성란|필수|선택", title) and (
                not body or title not in body[0]
            ):
                yield dict(location=prefix + "제목", reason="원본 서식의 제목과 다릅니다.")
        fields_by_name = {}
        for line in body:
            pair = re.split("[:：]", line, 1)
            if len(pair) == 2:
                fields_by_name.setdefault(pair[0].strip(), []).append(pair[1].strip())
        for i, para in enumerate(paragraphs):
            fields = re.split("[:：]", para, 1)
            if len(fields) != 2 or not entry(fields[1].strip()):
                continue
            name = fields[0].strip()
            values = fields_by_name.get(name, [])
            location = f"{prefix}{i + 1}문단 · {name[:80]}"
            if not values and REQUIRED.search(name) and not OPTIONAL.search(name):
                yield dict(location=location, reason="원본의 필수 항목명이 바뀌거나 누락됐습니다.")
            elif len(values) == 1:
                problem = reason(name, fields[1].strip(), values[0])
                if problem:
                    yield dict(location=location, reason=problem)
        if tables and len(tables) != len(received):
            yield dict(
                location=prefix + f"표 {min(len(tables), len(received)) + 1}",
                reason="원본과 표 개수가 다릅니다.",
            )
        for i, (a, b) in enumerate(zip(tables, received), 1):
            yield from compare_table(a, b, prefix + f"표 {i}")


def inspect(store, job, data, override=None):
    with store.db() as db:
        row = db.execute(
            """SELECT s.hash FROM hwpx_collections c JOIN sources s ON s.id=c.template
            WHERE c.id=?""",
            (job,),
        ).fetchone()
    template = override or original(store, row)
    try:
        return list(compare(template, data))
    except (KeyError, ValueError, ParseError, BadZipFile, RecursionError):
        return [
            dict(location="문서 구조", reason="원본과 비교할 수 없는 문서 구조입니다. 원문을 확인하세요.")
        ]
