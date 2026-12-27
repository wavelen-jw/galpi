"""Read the HWPX body in document order, independently of the numeric form parser."""

from io import BytesIO
from itertools import count
import re
from zipfile import ZipFile

from .backend.extraction import _hwpx_text, _number, _tag, _xml, _XmlBudget
from .collection_validation import grid

TEXT_VERSION = 2
MASK = "[개인정보 제외]"
# Match contact fields, not ordinary mentions such as '주민 편의' or '전화 상담 개선'.
_PRIVATE = (
    r"(?:(?:담당자|담당|신청인|대표자|작성자|제출자|제출|실무자|수신인)\s*)?"
    r"(?:성명|이름|연락처|(?:휴대)?전화(?:번호)?|휴대폰(?:번호)?|팩스(?:번호)?|"
    r"전자우편|이?메일(?:주소)?|e-?mail|주소|생년월일|주민등록번호|계좌(?:번호)?|"
    r"소속|기관명|부서명|일련번호)|담당자|작성자|제출자"
)
_LABEL = re.compile(rf"(?:{_PRIVATE})", re.I)
_INLINE = re.compile(
    rf"(?<!\w)((?:{_PRIVATE})\s*(?:\((?:필수|선택)\)\s*)?[:：=][ \t]*)"
    r"(.+?)(?=$|[\t\n;,|·]|\.\s|\s{2,}|\s+[^\s:：=]+[:：=])",
    re.I,
)
_CONTACT = re.compile(
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+|(?<!\d)(?:(?:\+82[- .]?)?0?\d{1,2}[- .]\d{3,4}[- .]\d{4}|"
    r"01[016789]\d{7,8}|\d{6}[- ]?[1-8]\d{6})(?!\d)"
)


def roots(raw):
    """Respect the package spine, then include any remaining section files."""
    with ZipFile(BytesIO(raw)) as archive:
        budget = _XmlBudget()
        paths = {n for n in archive.namelist() if re.fullmatch(r"Contents/section[0-9]+\.xml", n)}
        if not paths:
            raise ValueError("missing section")
        if "Contents/content.hpf" in archive.namelist():
            package = _xml(archive, "Contents/content.hpf", budget)
            files = {el.get("id"): el.get("href", "") for el in package.iter() if _tag(el) == "item"}
            for ref in package.iterfind(".//{*}itemref"):
                href = files.get(ref.get("idref"), "")
                path = href if href in paths else "Contents/" + href
                if path in paths:
                    paths.remove(path)
                    yield _xml(archive, path, budget)
        for path in sorted(paths, key=_number):
            yield _xml(archive, path, budget)


def redact(value):
    # Redact inline fields only through the next delimiter, preserving other
    # fields on the same line and paragraphs following a contact block.
    return _CONTACT.sub(MASK, _INLINE.sub(r"\1" + MASK, value))


def private_label(value):
    return bool(_LABEL.fullmatch(re.sub(r"[\s*＊:：]|\((?:필수|선택)\)", "", value)))


def _private_cells(table):
    """Handle both key/value rows and columns headed by identifying fields."""
    cells = grid(table)
    labels = {
        pos
        for pos, (_, value, _) in cells.items()
        if private_label(value)
    }
    if not labels:
        return set()
    header = {c: value for (r, c), (_, value, _) in cells.items() if r == 0}
    columns = (
        len(header) == 1
        or any((0, c) in labels for c in header if c % 2)
        or any(
            re.search(
                r"(?:명|구분|건수|인원|시간|금액|내용|결과|실적|비고|사례|조치|과제|사유|현황|\(.*\))$", v
            )
            for c, v in header.items()
            if c % 2
        )
    )
    sensitive = {(r, c) for r, c in cells if columns and r and (0, c) in labels}
    sensitive.update((r, c + cells[r, c][0][1]) for r, c in labels if r or not columns)
    return sensitive - labels


def paragraphs(sections):
    """Preserve inline paragraphs, captions, empty cells and nested tables."""
    serial = count(1)
    lines = []
    pending = []

    def flush(prefix):
        if pending:
            text = "".join(pending).strip()
            pending.clear()
            if text:
                lines.append(prefix + redact(text))

    def visit(node, prefix=""):
        tag = _tag(node)
        if tag in ("parameters", "fieldBegin"):  # metadata and private review notes
            return
        if tag == "t":
            pending.append(_hwpx_text(node))
        elif tag in ("tab", "br", "lineBreak"):
            pending.append("\t" if tag == "tab" else "\n")
        elif tag == "tbl":
            flush(prefix)
            table(node, prefix)
        else:
            if tag == "p":
                flush(prefix)
            for child in node:
                visit(child, prefix)
            if tag == "p":
                flush(prefix)

    def table(node, prefix):
        number = next(serial)
        hidden = _private_cells(node)
        lines.append(f"{prefix}[표 {number} 시작]")
        row = 0
        for child in node:
            if _tag(child) != "tr":
                visit(child, f"[표 {number} 설명] ")
                continue
            for col, cell in enumerate(child.findall("{*}tc")):
                at = cell.find("{*}cellAddr")
                r = int(at.get("rowAddr", row)) if at is not None else row
                c = int(at.get("colAddr", col)) if at is not None else col
                label = f"[표 {number} 행 {r + 1} 열 {c + 1}] "
                before = len(lines)
                if (r, c) in hidden:
                    lines.append(label + MASK)
                else:
                    visit(cell, label)
                    flush(label)
                if len(lines) == before:
                    lines.append(label.rstrip())
            row += 1
        lines.append(f"[표 {number} 끝]")

    for section in sections:
        visit(section)
        flush("")
    return lines
