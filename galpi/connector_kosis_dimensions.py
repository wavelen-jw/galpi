"""Reassemble KOSIS ITM pages locally, keeping only verified choices for each input."""
import re
from time import monotonic

from .connector_aggregate import MAX_PAGES, MAX_SECONDS
from .connector_auto_inputs import _CLASS_CODE, _CODE

_HEADER = re.compile(r"## 분류항목 \[([A-Za-z][A-Za-z0-9_-]{1,39})\] — 전체 ([1-9][0-9]{0,4})건, 차원 ([1-5])개")
_FIELD = re.compile(r"- (itmId|objL[1-4]) ← ([A-Za-z0-9_-]{1,32})\(([^\r\n]{1,100})\): ([1-9][0-9]{0,4})건")
_ROW = re.compile(r"- `([^`]{1,12})` ((?:[가-힣A-Za-z0-9 ·ㆍ,()/_.%‰㎡㎢℃₩~+−-]|:(?=[0-9])){1,80}?)(?: \(상위: ([A-Z0-9]{1,12})\))?")
_PARENT = re.compile(r" \(상위: ([A-Z0-9]+)\)$")
_LIMIT = 65
PAGE_SIZE = 1000


def _append(text, table, page, fields, schema=None):
    """Each page repeats the full declaration, but only includes its own row window."""
    if not isinstance(text, str) or len(text) > 250_000:
        raise ValueError("statistics_format")
    section = text.replace("\r\n", "\n")
    if "———" in section:
        section = section.split("———", 2)[1]
    lines = iter(line.strip() for line in section.split("\n") if line.strip())
    header = _HEADER.fullmatch(next(lines, ""))
    if not header or header[1] != table:
        raise ValueError("statistics_format")
    total = int(header[2])
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    if pages > MAX_PAGES or page > pages:
        raise ValueError("statistics_size")
    declarations = {}
    origins = set()
    for _ in range(int(header[3])):
        field = _FIELD.fullmatch(next(lines, ""))
        if not field:
            raise ValueError("statistics_format")
        key, origin, title, size = field.groups()
        if key in declarations or origin in origins or (origin == "ITEM") != (key == "itmId"):
            raise ValueError("statistics_format")
        origins.add(origin)
        declarations[key] = (f"### {title} (OBJ_ID: {origin} → {key})", int(size))
    if sum(n for _, n in declarations.values()) != total:
        raise ValueError("statistics_format")
    if schema is not None and schema != tuple(declarations.items()):
        raise ValueError("statistics_incomplete")
    start = (page - 1) * PAGE_SIZE
    stop = min(start + PAGE_SIZE, total)
    offset = 0
    for key, (heading, count) in declarations.items():
        expected = min(offset + count, stop) - max(offset, start)
        offset += count
        if expected <= 0:
            continue
        if next(lines, "") != heading:
            raise ValueError("statistics_format")
        choices = fields.setdefault(key, {})
        for _ in range(expected):
            row = _ROW.fullmatch(next(lines, ""))
            if not row:
                raise ValueError("statistics_format")
            code, label, parent = row.groups()
            if (code in choices or not label.strip() or parent == code
                    or not all(_CODE.fullmatch(c) or (key != "itmId" and _CLASS_CODE.fullmatch(c))
                               for c in (code, parent) if c)):
                raise ValueError("statistics_format")
            choices[code] = label.strip() + (f" (상위: {parent})" if parent else "")
    # Check the server's range against our cursor. Never execute its suggested next query.
    marker = next(lines, "")
    if marker.startswith(("- `", "### ", "## 분류항목 ", "- objL", "- itmId")):
        raise ValueError("statistics_format")
    if pages > 1 or marker.startswith("📄"):
        if marker != f"📄 표시: {start + 1}–{stop} / 필터 후 {total}건(전체 {total}건) — page {page}/{pages}":
            raise ValueError("statistics_incomplete")
    return tuple(declarations.items()), pages


def parse(text: object, table: str, *, fetch_page=None) -> dict[str, dict[str, str]]:
    """Publish choices only after every page and dimension has passed validation."""
    result: dict[str, dict[str, str]] = {}
    schema, pages = _append(text, table, 1, result)
    for page in range(2, pages + 1):
        if fetch_page is None:
            raise ValueError("statistics_incomplete")
        _append(fetch_page(page), table, page, result, schema)
    for choices in result.values():
        for label in choices.values():
            if (parent := _PARENT.search(label)) and parent[1] not in choices:
                raise ValueError("statistics_incomplete")
    return result


def collect(table, request, check):
    deadline = monotonic() + MAX_SECONDS

    def fetch_page(page):
        check()
        if monotonic() >= deadline:
            raise TimeoutError
        response = request(page)
        if monotonic() >= deadline:
            raise TimeoutError
        return response

    return parse(fetch_page(1), table, fetch_page=fetch_page)


def select(fields: dict[str, dict[str, str]], question: str) -> dict[str, dict[str, str]]:
    """Rank locally, then interleave dimensions at each priority to bound the prompt."""
    prompt = "".join(question.casefold().split())
    ranked = []
    for field, options in fields.items():
        for i, (code, label) in enumerate(options.items()):
            name = "".join(_PARENT.sub("", label).casefold().split())
            if len(name) >= 2 and name in prompt:
                priority = 0
            elif re.match("[가-힣]{2}", name) and name[:2] in prompt:
                priority = 1
            else:
                priority = 2 if not _PARENT.search(label) else 3
            ranked.append((priority, i, field, code, label))
    # Keep the leading choice of every dimension even if most matching labels
    # belong to one large classification.
    ranked.sort(key=lambda item: (item[1] != 0, item[0], item[1]))
    result: dict[str, dict[str, str]] = {}
    for _, _, field, code, label in ranked[:_LIMIT]:
        result.setdefault(field, {})[code] = label
    return result
