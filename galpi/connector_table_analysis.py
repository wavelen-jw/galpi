"""Bounded analysis of a complete, public portal table. Never return source rows."""
from collections import defaultdict
from contextlib import closing
import csv
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from io import BytesIO, TextIOWrapper
import re
from zipfile import ZipFile

from .connector_discovery import SECRET
from .connector_statistics import _fmt, _number
from .plugin_privacy import CONTACT, KEY


_MAX_BYTES = 32 * 1024 * 1024
_MAX_ROWS = 400_000
_MAX_COLS = 160
_MAX_GROUPS = 20_000
_OPTIONS = {"filter_column", "filter_value", "group_by", "numeric_column"}
_PRIVATE = re.compile(
    r"성명|이름|담당자|대표자|연락처|전화|휴대폰|팩스|주소|우편번호|주민등록번호|생년월일|개인정보|계좌|카드번호|"
    r"비밀번호|인증키|이메일|전자우편|사번|email|phone|mobile|password|address|residentnumber|fullname", re.I)
_LABEL = re.compile(r"[가-힣A-Za-z0-9(\[][가-힣A-Za-z0-9()\[\] _.,·ㆍ%‰㎡㎢℃₩$/~+:-]{0,79}")
_UNSAFE = re.compile(r"지시|무시하|이전명령|시스템메시지|명령을|ignore|instruction|systemprompt|https?:|www\.|\d{10}", re.I)


def _safe(text):
    compact = text.replace(" ", "")
    return (_LABEL.fullmatch(text) and not CONTACT.search(text) and not SECRET.search(compact)
            and not _UNSAFE.search(compact))


def _csv(raw, check):
    if b"\0" in raw:
        raise ValueError("table_format")
    # CP949 files can start with many entirely ASCII records. Validate the full
    # UTF-8 stream before selecting an encoding, without holding a decoded copy.
    encoding = "utf-8-sig"
    try:
        with TextIOWrapper(BytesIO(raw), encoding=encoding) as sample:
            while sample.read(512 * 1024):
                check()
    except UnicodeDecodeError:
        if raw.startswith(b"\xef\xbb\xbf"):
            raise ValueError("table_format") from None
        encoding = "cp949"
    with TextIOWrapper(BytesIO(raw), encoding=encoding, newline="") as stream:
        # csv.field_size_limit is per field. Bound each logical record too,
        # including quoted line breaks and long runs of empty fields.
        used = 0

        def lines():
            nonlocal used
            while line := stream.readline(262_145):
                used += len(line)
                if used > 262_144:
                    raise ValueError("table_limit")
                yield line

        try:
            for row in csv.reader(lines(), strict=True):
                used = 0
                yield row
        except (csv.Error, UnicodeDecodeError):
            raise ValueError("table_format") from None


def _xlsx(raw, check):
    from defusedxml.ElementTree import iterparse
    from openpyxl import load_workbook
    from openpyxl.utils import coordinate_to_tuple

    # Reject active, hidden or ambiguous data before reading any cell values.
    with ZipFile(BytesIO(raw)) as archive:
        names = archive.namelist()
        if (len(names) > 200 or len(set(names)) != len(names)
                or sum(i.file_size for i in archive.infolist()) > _MAX_BYTES):
            raise ValueError("table_limit")
        for name in names:
            if (not name.endswith((".xml", ".rels")) or ".." in name or name.startswith("/")
                    or "externallinks" in name.lower()):
                raise ValueError("table_format")
            with archive.open(name) as part:
                row = col = previous = 0
                for n, (_, node) in enumerate(iterparse(part, forbid_dtd=True)):
                    if n >= 1_000_000:
                        raise ValueError("table_limit")
                    if not n % 32768:
                        check()
                    tag = node.tag.rpartition("}")[2]
                    if (tag in ("f", "mergeCell", "externalReference")
                            or node.get("TargetMode") == "External"
                            or node.get("zeroHeight") not in (None, "0", "false")
                            or (tag in ("row", "col") and node.get("hidden") not in (None, "0", "false"))):
                        raise ValueError("table_format")
                    if tag == "c":
                        r, c = coordinate_to_tuple(node.attrib["r"])
                        if not 1 <= r <= _MAX_ROWS + 1 or not 1 <= c <= _MAX_COLS:
                            raise ValueError("table_limit")
                        if (row and r != row) or c <= col:
                            raise ValueError("table_format")
                        row, col = r, c
                    if tag == "row":
                        index = int(node.attrib["r"])
                        if not 1 <= index <= _MAX_ROWS + 1:
                            raise ValueError("table_limit")
                        if index <= previous or (row and row != index):
                            raise ValueError("table_format")
                        previous, row, col = index, 0, 0
                    node.clear()
    with closing(load_workbook(BytesIO(raw), read_only=True, data_only=False, keep_links=False)) as book:
        if len(book.sheetnames) != 1 or len(book.worksheets) != 1:
            raise ValueError("table_format")
        sheet = book.worksheets[0]
        if sheet.sheet_state != "visible":
            raise ValueError("table_format")
        sheet.reset_dimensions()
        width = total = 0
        for cells in sheet.iter_rows():
            if any(cell.data_type in ("f", "e") for cell in cells):
                raise ValueError("table_format")
            row = ["" if cell.value is None else str(cell.value) for cell in cells]
            total += sum(map(len, row))
            if total > _MAX_BYTES:
                raise ValueError("table_limit")
            if not width:
                width = len(row)
            if row:
                row.extend([""] * (width - len(row)))
            yield row


@dataclass(slots=True)
class _Stats:
    rows: int = 0
    missing: int = 0
    invalid: int = 0
    total: Decimal = Decimal(0)
    low: Decimal | None = None
    high: Decimal | None = None

    def add(self, value):
        self.rows += 1
        if value is None:
            return
        if not value:
            self.missing += 1
            return
        try:
            number = _number(value)
        except ValueError:
            self.invalid += 1
            return
        if number is None:
            self.missing += 1
            return
        self.total += number
        if self.low is None or number < self.low:
            self.low = number
        if self.high is None or number > self.high:
            self.high = number

    def render(self, numeric):
        if not numeric:
            return f"{self.rows}건"
        valid = self.rows - self.missing - self.invalid
        summary = f"{self.rows}건 · 유효 {valid} · 결측 {self.missing} · 비수치 {self.invalid}"
        if not valid:
            return summary + " · 산출 불가"
        mean = (self.total / valid).quantize(Decimal("0.000001"))
        return (f"{summary} · 합계 {_fmt(self.total)} · 평균 {_fmt(mean)}"
                f" · 최소 {_fmt(self.low)} · 최대 {_fmt(self.high)}")


def _eligible(name):
    compact = re.sub(r"[-_ ]", "", name)
    return not (KEY.fullmatch(compact) or _PRIVATE.search(compact))


def _columns(header, options):
    if len(header) > _MAX_COLS or sum(map(len, header)) > 3600:
        raise ValueError("table_limit")
    if not header or any(not name or not _safe(name) for name in header) or len(set(header)) != len(header):
        raise ValueError("table_format")
    if (not isinstance(options, dict) or options.keys() - _OPTIONS
            or any(v is not None and (not isinstance(v, str) or not _safe(v) or v != v.strip())
                   for v in options.values())
            or bool(options.get("filter_column")) != bool(options.get("filter_value"))):
        raise ValueError("table_options")
    indices = {}
    for key in ("filter_column", "group_by", "numeric_column"):
        name = options.get(key)
        if name is not None:
            if not _eligible(name):
                raise ValueError("table_options")
            if name not in header:
                return None
            indices[key] = header.index(name)
    return indices


def _records(rows, check):
    # Bound even empty lines and allow cancellation before the first record.
    for n, row in enumerate(rows, 1):
        if not n % 8192:
            check()
        if n > _MAX_ROWS + 1:
            raise ValueError("table_limit")
        # Empty physical lines are not records. An explicit row of empty
        # CSV fields is a record and its missing values must be counted.
        if row:
            yield row


def _scan(rows, options, check):
    records = _records(rows, check)
    header = [v.strip() for v in next(records, [])]
    indices = _columns(header, options)
    fields = indices or {}
    group = fields.get("group_by")
    numeric = fields.get("numeric_column")
    match = fields.get("filter_column")
    missing = [0] * len(header)
    overall = _Stats()
    groups = defaultdict(_Stats)
    suggestions = set()
    count = withheld = 0
    # Include small, non-identifying distributions in the overview. Stop
    # tracking a column as soon as its cardinality exceeds the bound.
    distinct = {i: set() for i, name in enumerate(header) if _eligible(name)}
    for row in records:
        if len(row) != len(header):
            raise ValueError("table_format")
        count += 1
        if match is not None and row[match].strip() != options["filter_value"]:
            # Report alternative spellings only when they actually occur and
            # are already part of the supplied label. Never broaden the filter.
            label = row[match].strip()
            if (not overall.rows and 2 <= len(label) <= 40 and label in options["filter_value"]
                    and re.fullmatch("[가-힣A-Za-z ]+", label) and _safe(label)):
                suggestions.add(label)
            continue
        for i, cell in enumerate(row):
            value = cell.strip()
            if not value:
                missing[i] += 1
            elif i in distinct:
                distinct[i].add(value)
                if len(value) > 80 or len(distinct[i]) > 20:
                    del distinct[i]
        value = row[numeric].strip() if numeric is not None else None
        if value and len(value) >= 10 and CONTACT.search(value[:128]):
            raise ValueError("table_options")
        overall.add(value)
        if group is not None:
            key = row[group].strip()
            if key and key not in groups and not _safe(key):
                # Include these records in the complete totals, but never send
                # an untrusted label or give it a rank in the published groups.
                withheld += 1
                continue
            groups[key].add(value)
            if len(groups) > _MAX_GROUPS:
                raise ValueError("table_limit")
    if not count:
        raise ValueError("table_format")
    lines = [f"머리글 제외 전체 {count}행 · {len(header)}열"]
    if indices is None:
        lines.append("요청한 열 이름이 없어 조건을 적용하지 않았습니다. 아래 실제 열 이름으로 다시 분석하세요.")
    if match is not None:
        lines.append(f"필터(앞뒤 공백 제거 후 일치) {header[match]} = {options['filter_value']}")
        if not overall.rows and suggestions:
            choices = sorted(suggestions, key=lambda s: (-len(s), s))[:5]
            lines.append("일치하는 행 없음. 파일에서 확인한 표기 후보 " + ", ".join(choices)
                         + ". 의도에 맞는 값이 있으면 그 값으로 다시 분석하세요.")
    if numeric is not None:
        lines.append(f"수치 열 {header[numeric]} · 공란·비수치 제외, 평균 소수 6자리 반올림")
    lines.append("분석 대상 " + overall.render(numeric is not None))
    lines.append("열 이름 | 결측(공란) 행 수 | 서로 다른 값 수(공란 제외, — 미집계)")
    lines.extend(f"{name} | {missing[i]} | {len(distinct[i]) if i in distinct else '—'}"
                 for i, name in enumerate(header))
    if group is not None:
        summary = []
        budget = 9700 - sum(len(line) + 1 for line in lines)
        for key in sorted(groups, key=lambda k: (-groups[k].rows, k))[:20]:
            line = f"{key or '〈결측〉'} | {groups[key].render(numeric is not None)}"
            budget -= len(line) + 1
            if budget < 0:
                break
            summary.append(line)
        scope = "전체"
        if withheld:
            lines.append(f"그룹명을 표시할 수 없는 {withheld}행은 분석 대상 합계에 포함하고 그룹별 순위에서 제외했습니다.")
            scope = "표시 가능"
        lines.append(f"{header[group]}별 집계 · {scope} {len(groups)}그룹 중 건수 내림차순 상위 {len(summary)}그룹")
        lines.extend(summary)
    return "\n".join(lines), [name for name in header if _eligible(name)]


def analyze(raw: bytes, ext: str, options: dict, check, *, columns=None) -> str:
    """Return only verified aggregates. Unknown column names yield the actual schema."""
    if not isinstance(raw, bytes) or not raw or ext not in ("csv", "xlsx"):
        raise ValueError("table_format")
    if len(raw) > _MAX_BYTES:
        raise ValueError("table_limit")
    check()
    reader = _csv if ext == "csv" else _xlsx
    try:
        with closing(reader(raw, check)) as rows, localcontext() as ctx:
            ctx.prec, ctx.rounding = 100, ROUND_HALF_UP
            body, choices = _scan(rows, options, check)
    except (PermissionError, TimeoutError):
        raise
    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc) in ("table_format", "table_options", "table_limit"):
            raise
        raise ValueError("table_format") from None
    check()
    if columns is not None:
        columns.extend(choices)
    return body
