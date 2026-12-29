"""Read one KOSIS ITM page, keeping only validated choices for each input."""
import re

from .connector_auto_inputs import _CODE

_HEADER = re.compile(r"## 분류항목 \[([A-Za-z][A-Za-z0-9_-]{1,39})\] — 전체 ([1-9][0-9]{0,2})건, 차원 ([1-5])개")
_FIELD = re.compile(r"- (itmId|objL[1-4]) ← ([A-Za-z0-9_-]{1,32})\(([^\r\n]{1,100})\): ([1-9][0-9]{0,2})건")
_ROW = re.compile(r"- `([^`]{1,12})` ((?:[가-힣A-Za-z0-9 ·ㆍ,()/_.%‰㎡㎢℃₩~+−-]|:(?=[0-9])){1,80}?)(?: \(상위: ([A-Z0-9]{1,12})\))?")
_PARENT = re.compile(r" \(상위: ([A-Z0-9]+)\)$")
_LIMIT = 65


def parse(text: object, table: str) -> dict[str, dict[str, str]]:
    """The declaration, section headings and row counts must all agree."""
    if not isinstance(text, str) or len(text) > 250_000:
        raise ValueError("statistics_format")
    section = text.replace("\r\n", "\n")
    if "———" in section:
        section = section.split("———", 2)[1]
    lines = iter(line.strip() for line in section.split("\n") if line.strip())
    header = _HEADER.fullmatch(next(lines, ""))
    if not header or header[1] != table or int(header[2]) > 500:
        raise ValueError("statistics_format")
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
    if sum(n for _, n in declarations.values()) != int(header[2]):
        raise ValueError("statistics_format")
    result = {}
    for key, (heading, count) in declarations.items():
        if next(lines, "") != heading:
            raise ValueError("statistics_format")
        choices = {}
        for _ in range(count):
            row = _ROW.fullmatch(next(lines, ""))
            if not row:
                raise ValueError("statistics_format")
            code, label, parent = row.groups()
            if (code in choices or not _CODE.fullmatch(code) or not label.strip()
                    or parent and (not _CODE.fullmatch(parent) or parent == code)):
                raise ValueError("statistics_format")
            choices[code] = label.strip() + (f" (상위: {parent})" if parent else "")
        result[key] = choices
    # Notes, examples and suggested queries are not part of the codebook.
    if next(lines, "").startswith(("- `", "### ", "## 분류항목 ", "- objL", "- itmId")):
        raise ValueError("statistics_format")
    return result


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
