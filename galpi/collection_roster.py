"""Read-only roster suggestions. Only labelled recipients or a named column."""
import csv
from io import StringIO
from itertools import chain
import re
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from fastapi import HTTPException

from .collection_messages import clean
from .collection_validation import grid, sections

HEADERS = {"기관", "기관명", "대상기관", "대상기관명", "제출기관", "제출기관명", "수신기관", "부서", "부서명", "소속기관", "수신처", "수신자"}
LABEL = re.compile(r"^(?:수\s*신(?:\s*[처자]|\s*기\s*관)?|대상\s*기관|제출\s*기관)(?:\s*[:：]\s*|\s+|$)")
EMAIL = re.compile(r"[^\s@<>;,]+@[^\s@<>;,]+")
SKIP = {"참조", "참고", "붙임", "별첨참조", "수신처참고", "수신자참조", "수신처참조", "수신자참고", "붙임참조", "별첨", "계", "합계", "총계", "이하생략"}


PAIRS = {"(": ")", "（": "）", "[": "]", "【": "】"}
CLOSERS = set(PAIRS.values())


def parts(line, literal=False):
    # Separators surviving CSV decoding belong to the field.
    separators = "" if literal else ",;；、，"
    stack = []
    start = 0
    for i, char in enumerate(line):
        if char in PAIRS:
            stack.append(PAIRS[char])
        elif char in CLOSERS:
            if not stack or stack.pop() != char:
                raise HTTPException(422, "collection_roster_bracket")
        elif not stack and (char in separators or char in "\r\n"):
            yield line[start:i]
            start = i + 1
    if stack:
        raise HTTPException(422, "collection_roster_bracket")
    yield line[start:]


def recipients(line, *, csv_cell=False):
    for part in parts(line, literal=csv_cell):
        value = LABEL.sub("", clean(part))
        if value and value.replace(" ", "") not in SKIP | HEADERS:
            address = EMAIL.search(value)
            name = clean(EMAIL.sub("", value).strip(" <>"))
            if name:
                yield name, address.group() if address else ""


def table(rows, pasted=False, csv_columns=False):
    column = None
    for row in rows:
        if not row:
            continue
        labels = [cell.replace(" ", "").rstrip(":：") for cell in row]
        if labels[0] in {"수신", "수신처", "수신자"} and len(row)>1 and labels[1] not in {"담당자","성명","이메일","연락처","메일"}:
            yield from recipients(row[1], csv_cell=csv_columns)
            continue
        candidates = [i for i, label in enumerate(labels) if label in HEADERS]
        if candidates:
            # A form row such as 기관명 | 가람시 is not a column header.
            if not pasted and len(row) == 2 and candidates == [0] and labels[1] not in (
                HEADERS | {"담당", "담당자", "성명", "이름", "이메일", "메일", "메일주소", "연락처", "전화", "비고", "주소"}
            ):
                column = None
                continue
            column = min(candidates, key=lambda i: labels[i].startswith("부서"))
            continue
        if column is None and not pasted:
            continue
        index = column if column is not None else int(len(row)>1 and row[0].isdigit())
        if index >= len(row) or not row[index] or EMAIL.fullmatch(row[index]):
            continue
        email = next((v for v in row if EMAIL.fullmatch(v)), "")
        for name, address in recipients(row[index], csv_cell=csv_columns):
            yield name, address or email


def document(raw):
    for paragraphs, tables in sections(raw):
        for line in paragraphs:
            match = LABEL.match(line)
            if match:
                yield from recipients(line)
        for tbl in tables:
            rows = {}
            for (r, c), (_, value, nested) in grid(tbl).items():
                rows.setdefault(r, {})[c] = "" if nested else value
            yield from table([value for _, value in sorted(row.items())] for row in rows.values())


def plain_rows(data):
    for line in data.splitlines():
        # A confirmed CSV name may be quoted again alongside a new free-form line.
        if line.startswith('"') and line.endswith('"'):
            fields = next(csv.reader([line]))
            if len(fields) == 1:
                yield from recipients(fields[0], csv_cell=True)
                continue
        yield from recipients(line)


def suggest(data):
    try:
        if isinstance(data, str):
            data = data.lstrip("\ufeff")
            delimiter = "\t" if "\t" in data else ","
            rows = csv.reader(StringIO(data), delimiter=delimiter, skipinitialspace=True)
            header = next((row for row in rows if row), [])
            if delimiter == "\t" or (len(header) > 1 and any(
                clean(cell).replace(" ", "") in HEADERS | {"담당자", "이메일"} for cell in header
            )):
                values = table(([clean(cell) for cell in row] for row in chain([header], rows)),
                               pasted=True, csv_columns=delimiter == ",")
            else:
                values = plain_rows(data)
        else:
            values = document(data)
        return [dict(name=name, email=email) for name, email in values]
    except (ValueError, BadZipFile, ParseError, csv.Error, KeyError, RuntimeError) as exc:
        raise HTTPException(422, "collection_roster") from exc
