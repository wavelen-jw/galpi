"""Bounded local extractors. Each locator refers to the immutable uploaded bytes."""
from collections import deque
from dataclasses import dataclass
import hashlib
import io
from itertools import groupby
import re
import stat
import struct
import subprocess
import tempfile
import threading
import time
import zipfile
import zlib
from pathlib import PurePosixPath
from xml.etree.ElementTree import TreeBuilder
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .ocr import ScanBudget, run_poppler

MAX_UPLOAD = 64 * 1024 * 1024
MAX_XML = 24 * 1024 * 1024
MAX_ARCHIVE = 256 * 1024 * 1024
MAX_CHARS = 8_000_000
MAX_BLOCKS = 60_000
MAX_XML_NODES = 150_000
MAX_XML_ATTRIBUTES = 450_000
MAX_XML_NAMESPACES = 8_000
MAX_XML_TEXT_EVENTS = 300_000
MAX_XML_TOTAL = 48 * 1024 * 1024
_OFFICE_SLOTS = threading.BoundedSemaphore(2)


class ExtractionLimit(ValueError):
    pass


class ExtractionBusy(ValueError):
    pass


def _tag(el):
    return el.tag.rsplit('}', 1)[-1]


def _add_styled(blocks, runs, locator, notes=()):
    plain, styled = [], []
    # Only map explicit XML boundaries. Preserve the renderer and its escaping,
    # including a bold span that crosses from the body into a comment.
    edges = deque(sorted({p for a, b, _ in notes for p in (a, b)}))
    mapped = {}
    rendered_size = 0
    # Map code points while rendering, so a change of underline inside a
    # bold run never splits the bold run or changes the embedded text.
    underline = None
    if any(marked for _, _, marked in runs):
        underline = b''.join(bytes([marked]) * len(text) for text, _, marked in runs)
    offset, visible = 0, bytearray()

    def emit(piece, bold=False):
        nonlocal offset, rendered_size
        if bold:
            escaped = piece.replace('\\', '\\\\').replace('*', '\\*')
            styled.append('**' + escaped + '**')
        else:
            styled.append(piece)
        if not notes and underline is None:
            return
        if notes:
            at = extra = 0
            while edges and edges[0] <= offset + len(piece):
                edge = edges.popleft()
                idx = edge - offset
                if bold:
                    extra += piece.count('*', at, idx) + piece.count('\\', at, idx)
                at = idx
                wrappers = 2 * ((idx > 0) + (idx == len(piece))) if bold else 0
                mapped[edge] = rendered_size + idx + extra + wrappers
            rendered_size += len(styled[-1])
        if underline is None:
            offset += len(piece)
            return
        flags = underline[offset:offset+len(piece)]
        offset += len(piece)
        if not bold:
            visible.extend(flags)
            return
        visible.extend(b'\0\0')
        for char, flag in zip(piece, flags, strict=True):
            if char in '\\*':
                visible.append(0)
            visible.append(flag)
        visible.extend(b'\0\0')

    for bold, group in groupby(runs, key=lambda run: run[1]):
        text = ''.join(value for value, _, _ in group)
        plain.append(text)
        if not bold:
            emit(text)
            continue
        for piece in re.split(r'(\r\n|\r|\n)', text):
            core = piece.strip()
            if not core:
                emit(piece)
                continue
            start = len(piece) - len(piece.lstrip())
            end = start + len(core)
            emit(piece[:start])
            emit(core, True)
            emit(piece[end:])
    rendered = ''.join(styled)
    before = len(blocks.items)
    blocks.add(''.join(plain), locator, rendered)
    if notes and len(blocks.items) > before:
        trim = len(rendered) - len(rendered.lstrip())
        last = len(rendered.rstrip())
        regions = []
        for a, b, note in notes:
            left, right = max(mapped[a], trim), min(mapped[b], last)
            if left < right:
                regions.append(dict(start=left-trim, end=right-trim, **note))
        if regions:
            blocks.items[-1]['notes'] = regions
    if visible and len(blocks.items) > before:
        for line_break in re.finditer(r'[\r\n]', rendered):
            visible[line_break.start()] = 0
        trim = len(rendered) - len(rendered.lstrip())
        # Many escaped bold characters can turn one run into millions of
        # disjoint spans. Bound optional records separately from body text.
        marks = []
        for m in re.finditer(b'\x01+', visible[trim:len(rendered.rstrip())]):
            if blocks.mark_count + len(marks) >= MAX_BLOCKS:
                blocks.warnings.add('underline_metadata_incomplete')
                return
            marks.append(dict(kind='underline', start=m.start(), end=m.end()))
        if marks:
            blocks.mark_count += len(marks)
            blocks.items[-1]['marks'] = marks


def _hwpx_text(node):
    parts = [node.text or '']
    for child in node:
        tag = _tag(child)
        if tag in ('parameters', 'fieldBegin'):
            parts.append(child.tail or '')
            continue
        parts.append({'tab': '\t', 'br': '\n', 'lineBreak': '\n'}.get(tag)
                     or _hwpx_text(child))
        parts.append(child.tail or '')
    return ''.join(parts)


class _Blocks:
    body_only = False

    def __init__(self):
        self.items = []
        self.size = 0
        self.mark_count = 0
        self.warnings = set()
        self.no_underline = False

    def add(self, text, locator, gfm=None):
        text = text.strip()
        if not text:
            return
        self.size += len(text)
        if self.size > MAX_CHARS or len(self.items) >= MAX_BLOCKS:
            raise ExtractionLimit('extraction_limit')
        block = {'id': 'b' + str(len(self.items) + 1), 'locator': locator, 'text': text}
        if gfm and gfm.strip() != text:
            block['gfm'] = gfm.strip()
        self.items.append(block)


@dataclass
class _XmlBudget:
    nodes: int = 0
    attributes: int = 0
    namespaces: int = 0
    size: int = 0
    chars: int = 0
    text_events: int = 0


class _BoundedTree:
    def __init__(self, budget, *, build=True):
        self.tree = TreeBuilder() if build else None
        self.budget = budget
        self.depth = 0

    def _count_chars(self, count):
        self.budget.chars += count
        if self.budget.chars > MAX_XML_TOTAL:
            raise ExtractionLimit('xml_text_limit')

    def start(self, tag, attrs):
        self.depth += 1
        self.budget.nodes += 1
        self.budget.attributes += len(attrs)
        if self.depth > 81:
            raise ExtractionLimit('xml_depth_limit')
        if self.budget.nodes > MAX_XML_NODES or self.budget.attributes > MAX_XML_ATTRIBUTES:
            raise ExtractionLimit('xml_structure_limit')
        self._count_chars(len(tag) + sum(len(k) + len(v) for k, v in attrs.items()))
        if self.tree is not None:
            return self.tree.start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        if self.tree is not None:
            return self.tree.end(tag)

    def data(self, data):
        self.budget.text_events += 1
        if self.budget.text_events > MAX_XML_TEXT_EVENTS:
            raise ExtractionLimit('xml_structure_limit')
        self._count_chars(len(data))
        if self.tree is not None:
            self.tree.data(data)

    def close(self):
        if self.tree is not None:
            return self.tree.close()

    def start_ns(self, prefix, uri):
        self.budget.namespaces += 1
        if self.budget.namespaces > MAX_XML_NAMESPACES:
            raise ExtractionLimit('xml_structure_limit')
        self._count_chars(len(prefix or '') + len(uri or ''))


def _parse_member(member, budget, *, build):
    parser = ElementTree.DefusedXMLParser(target=_BoundedTree(budget, build=build), forbid_dtd=True)
    for chunk in iter(lambda: member.read(64 * 1024), b''):
        budget.size += len(chunk)
        if budget.size > MAX_XML_TOTAL:
            raise ExtractionLimit('xml_size_limit')
        if b'\0' in chunk:
            raise ValueError('unsupported_xml_declaration')
        parser.feed(chunk)
    return parser.close()


def validate_xml(data):
    """Enforce the extraction limits before a second parser builds an editable tree."""
    if len(data) > MAX_XML:
        raise ExtractionLimit('xml_size_limit')
    try:
        _parse_member(io.BytesIO(data), _XmlBudget(), build=False)
    except (ElementTree.ParseError, DefusedXmlException, LookupError) as exc:
        raise ValueError("invalid_document_xml") from exc


def _xml(z, path, budget=None):
    if budget is None:
        budget = _XmlBudget()
    if z.getinfo(path).file_size > MAX_XML:
        raise ExtractionLimit('xml_size_limit')
    with z.open(path) as member:
        return _parse_member(member, budget, build=True)


def _number(path):
    match = re.search(r'(\d+)\.xml$', path)
    if match is None:
        raise ValueError('invalid_section_path')
    return int(match.group(1))


def _office(data, ext, blocks, *, review=None, wait: float = 0):
    if not _OFFICE_SLOTS.acquire(timeout=wait):
        raise ExtractionBusy('office_extraction_busy')
    try:
        _office_content(data, ext, blocks, review=review)
    finally:
        _OFFICE_SLOTS.release()


class _ReviewBlocks(_Blocks):
    """Only for an explicit revision read. Index and model context stay unchanged."""
    body_only = True
    region = "body"

    def add(self, text, locator, gfm=None):
        before = len(self.items)
        super().add(text, locator)
        if before < len(self.items):
            self.items[-1]["region"] = self.region


def hwpx_review_regions(data, indexed):
    # Use exactly the existing bounded reader. Do not disclose text outside
    # the previously authorised extraction or guess regions from a phrase.
    blocks = _ReviewBlocks()
    _office(data, "hwpx", blocks)
    if not any(b["region"] != "body" for b in blocks.items):
        return None
    out, size = [], 0
    for item in blocks.items:
        for line in item["text"].splitlines():
            if line.strip():
                size += len(line)
                if len(out) >= 3000 or size > 240000:
                    raise ExtractionLimit("comparison_limit")
                out.append((item["region"], line))
    compact = lambda lines: "".join("".join(line.split()) for line in lines)
    if compact(indexed) != compact(line for region, line in out):
        raise ValueError("comparison_mismatch")
    return out


def hwpx_edge_spaces(data):
    """Keep exact paragraph edges only for on-demand version comparison."""
    class Edges(_Blocks):
        body_only = True

        def __init__(self):
            super().__init__()
            self.edges = []

        def add(self, text, locator, gfm=None):
            if len(self.edges) >= MAX_BLOCKS:
                raise ExtractionLimit('extraction_limit')
            core = text.strip()
            start = len(text) - len(text.lstrip())
            self.edges.append((core, text[:start], text[start + len(core):]))
            super().add(text, locator, gfm)

    blocks = Edges()
    try:
        _office(data, 'hwpx', blocks)
    except (DefusedXmlException, ElementTree.ParseError, ValueError, KeyError, OSError,
            zipfile.BadZipFile, RuntimeError, zlib.error):
        return None
    return blocks.edges


def valid_empty_hwpx(data):
    """Recognize the structural parts of a successfully parsed blank HWPX."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.getinfo('mimetype').file_size>64 or z.read('mimetype').strip()!=b'application/hwp+zip':
                return False
            budget = _XmlBudget()
            head = _xml(z,'Contents/header.xml',budget)
            package = _xml(z,'Contents/content.hpf',budget)
            section = _xml(z,'Contents/section0.xml',budget)
            return (_tag(head) in ('head','header') and _tag(package)=='package'
                    and _tag(section) in ('sec','section') and any(_tag(el)=='p' for el in section.iter()))
    except (DefusedXmlException,ElementTree.ParseError,ValueError,KeyError,OSError,zipfile.BadZipFile):
        return False


def _office_content(data, ext, blocks, *, review=None):
    budget = _XmlBudget()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        names = z.namelist()
        if (len(infos) > 8000 or sum(f.file_size for f in infos) > MAX_ARCHIVE or
                len(set(names)) != len(infos)):
            raise ExtractionLimit('archive_limit_or_duplicate_paths')
        if any(n.startswith(('/', '\\')) or '..' in PurePosixPath(n.replace('\\', '/')).parts for n in names):
            raise ValueError('invalid_archive_path')
        strong, underlined = set(), set()
        # Only explicit NONE on every visible text run can establish absence.
        # Unknown, missing or duplicate style references are not negative evidence.
        clear, declared = set(), set()
        all_clear = ext == 'hwpx'
        if ext == 'hwpx':
            if any('\\' in f.filename or ':' in f.filename or stat.S_ISLNK(f.external_attr >> 16) for f in infos):
                raise ValueError('invalid_archive_path')
            if any(f.flag_bits & 1 for f in infos):
                raise ValueError('protected_hwp')
            if 'META-INF/manifest.xml' in names:
                manifest_xml = _xml(z, 'META-INF/manifest.xml', budget)
                if any(_tag(el).casefold() in {'encryption-data', 'encryptedkey'} for el in manifest_xml.iter()):
                    raise ValueError('protected_hwp')
            sections = sorted((n for n in names if re.fullmatch(r'Contents/section\d+\.xml', n)), key=_number)
            if 'Contents/content.hpf' in names:
                package = _xml(z, 'Contents/content.hpf', budget)
                manifest = {el.get('id'):el.get('href','') for el in package.iter() if _tag(el)=='item'}
                ordered = []
                for item in package.iter():
                    if _tag(item)=='itemref':
                        path = manifest.get(item.get('idref'),'')
                        for candidate in (path, 'Contents/'+path):
                            if candidate in sections and candidate not in ordered:
                                ordered.append(candidate)
                if ordered:
                    sections = ordered + [path for path in sections if path not in ordered]
            if 'Contents/header.xml' in names:
                for el in _xml(z, 'Contents/header.xml', budget).iter():
                    if _tag(el) != 'charPr':
                        continue
                    key = el.get('id')
                    styles = [c.get('type') for c in el if _tag(c) == 'underline']
                    if key and key not in declared and styles == ['NONE']:
                        clear.add(key)
                    else:
                        clear.discard(key)
                    declared.add(key)
                    if any(_tag(c) == 'bold' for c in el):
                        strong.add(el.get('id'))
                    if key and 'BOTTOM' in styles:
                        underlined.add(key)
        elif ext == 'docx':
            sections = ['word/document.xml'] if 'word/document.xml' in names else []
            if any(re.fullmatch(r'word/(?:header[0-9]+|footer[0-9]+|footnotes|endnotes|comments)\.xml', n) for n in names):
                blocks.warnings.add('docx_additional_parts_not_extracted')
        else:
            sections = sorted((n for n in names if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)), key=_number)
            if any(n.startswith('ppt/notesSlides/notesSlide') for n in names):
                blocks.warnings.add('speaker_notes_not_extracted')
        if not sections:
            raise ValueError('missing_body')

        memo_number = 0

        def paragraph(el, locator, enclosing=None):
            runs = []
            notes = []
            cursor = 0
            uncertain = False
            fragments = 0
            def flush():
                nonlocal fragments, cursor
                if ext == 'hwpx':
                    before = len(blocks.items)
                    location = f'{locator}/after-table-{fragments}' if fragments else locator
                    _add_styled(blocks, runs, location, notes)
                    if len(blocks.items) > before:
                        fragments += 1
                else:
                    blocks.add(''.join(t for t, _, _ in runs), locator,
                               ''.join('**' + t + '**' if b and t.strip() else t for t, b, _ in runs))
                runs.clear()
                notes.clear()
                cursor = 0

            def visit(node, bold=False, underline=False, note=None, shape=None):
                nonlocal memo_number, cursor, uncertain, all_clear
                tag = _tag(node)
                if ext == 'hwpx' and tag == 'parameters':
                    return
                if isinstance(blocks, _ReviewBlocks) and tag in ('header','footer'):
                    flush()
                    walk(node, locator + '/' + tag, note)
                    return
                if ext == 'hwpx' and tag == 'fieldBegin' and node.get('type') == 'MEMO':
                    if blocks.body_only:
                        return
                    memo_number += 1
                    if review is not None:
                        review.field(memo_number, node, locator)
                    number, paragraph_no = memo_number, 0
                    # Parameters may contain private authors or other metadata.
                    # Neither the closing field nor subsequent body runs are a comment.
                    for group in node:
                        if _tag(group) != 'subList':
                            continue
                        for p in group:
                            if _tag(p) != 'p':
                                blocks.warnings.add('review_boundary_unknown')
                                uncertain = True
                                continue
                            paragraph_no += 1
                            link = dict(memo=number, paragraph=paragraph_no)
                            if note:
                                link['parent'] = note['memo']
                            visit(p, bold, underline, link)
                    if not paragraph_no:
                        blocks.warnings.add('review_boundary_unknown')
                        uncertain = True
                    return
                if tag == 'tbl':
                    flush()
                    table(node, locator + '/table' + str(len(blocks.items)), note)
                    return
                if tag in ('pic', 'drawing', 'graphicFrame', 'ole', 'chart', 'equation'):
                    blocks.warnings.add('visual_content_not_extracted')
                if tag in ('t', 'tab', 'br', 'lineBreak'):
                    if tag == 't':
                        if ext == 'hwpx' and any(_tag(c) == 'fieldBegin' for c in node.iter()):
                            blocks.warnings.add('review_boundary_unknown')
                            uncertain = True
                        val = _hwpx_text(node) if ext == 'hwpx' else ''.join(node.itertext())
                    else:
                        val = '\t' if tag == 'tab' else '\n'
                    runs.append((val, bold, underline))
                    if all_clear and val and shape not in clear:
                        all_clear = False
                    if note and val:
                        if notes and notes[-1][1] == cursor and notes[-1][2] == note:
                            notes[-1] = (notes[-1][0], cursor + len(val), note)
                        else:
                            notes.append((cursor, cursor + len(val), note))
                    cursor += len(val)
                    return
                if tag in ('run', 'r'):
                    shape = node.get('charPrIDRef')
                    underline = shape in underlined
                    bold = shape in strong or any(
                        _tag(c) == 'b' and not any(v in ('false', '0') for v in c.attrib.values())
                        for rp in node if _tag(rp) == 'rPr' for c in rp
                    )
                for c in node:
                    visit(c, bold, underline, note, shape)
            start = len(blocks.items)
            visit(el, note=enclosing)
            flush()
            if uncertain:
                for item in blocks.items[start:]:
                    item["notes"] = "unknown"
            if ext == 'docx':
                for prop in el.findall('./{*}pPr/*'):
                    val = next(iter(prop.attrib.values()), '')
                    level = None
                    if _tag(prop) == 'outlineLvl' and val in '012345' and len(val) == 1:
                        level = int(val) + 1
                    elif _tag(prop) == 'pStyle' and (m := re.fullmatch(r'Heading([1-6])', val, re.I)):
                        level = int(m[1])
                    if level:
                        for item in blocks.items[start:]:
                            if item['locator'] == locator:
                                item['level'] = level
                        break

        def table(el, locator, note=None):
            # Resolve each physical cell exactly once, carrying row/column through
            # nested tables. Do not index a flattened copy of the parent table.
            ri = 0
            for index, row in enumerate(el):
                if ext == 'hwpx' and _tag(row) == 'caption':
                    walk(row, f'{locator}/caption{index}', note)
                if _tag(row) != 'tr':
                    continue
                for ci, cell in enumerate(c for c in row if _tag(c) == 'tc'):
                    address = next((c for c in cell if _tag(c) == 'cellAddr'), None)
                    span = next((c for c in cell if _tag(c) == 'cellSpan'), None)
                    row_n = address.get('rowAddr', str(ri)) if address is not None else str(ri)
                    col_n = address.get('colAddr', str(ci)) if address is not None else str(ci)
                    pos = f'{locator}/r{row_n}c{col_n}'
                    spans = {k:span.get(k, '1') for k in ('rowSpan','colSpan')} if span is not None else {}
                    # OOXML horizontal spans and vertical continuation are structural data.
                    for props in (c for c in cell if _tag(c) == 'tcPr'):
                        for prop in props:
                            if _tag(prop) in ('gridSpan','vMerge'):
                                spans[_tag(prop)] = next(iter(prop.attrib.values()), 'continue')
                    before = len(blocks.items)
                    for k, body in enumerate(cell):
                        walk(body, pos + '/' + str(k), note)
                    for item in blocks.items[before:]:
                        item.setdefault('cell', {'locator':pos,'row':row_n,'col':col_n,**spans})
                ri += 1

        def walk(el, locator, note=None):
            tag = _tag(el)
            if ext == 'hwpx' and tag == 'parameters':
                return
            if isinstance(blocks, _ReviewBlocks) and tag in ('header','footer'):
                previous = blocks.region
                blocks.region = tag
                try:
                    for child in el:
                        walk(child, locator + '/' + tag, note)
                finally:
                    blocks.region = previous
            elif tag == 'p':
                paragraph(el, locator + '/p', note)
            elif tag == 'tbl':
                table(el, locator + '/tbl', note)
            elif ext == 'hwpx' and tag == 'fieldBegin' and el.get('type') == 'MEMO':
                # A field outside any containing paragraph has no reliable anchor.
                blocks.warnings.add('review_boundary_unknown')
                paragraph(el, locator + '/field', note)
            else:
                if tag in ('pic', 'drawing', 'ole', 'chart', 'equation'):
                    blocks.warnings.add('visual_content_not_extracted')
                for k, c in enumerate(el):
                    walk(c, locator + '/' + str(k), note)

        for n in sections:
            root = _xml(z, n, budget)
            if review is not None:
                review.section(root)
            walk(root, n)
            del root
        blocks.no_underline = all_clear and bool(clear) and not blocks.mark_count
        if ext == 'hwpx' and 'Preview/PrvText.txt' in names:
            if z.getinfo('Preview/PrvText.txt').file_size > MAX_XML:
                raise ExtractionLimit('preview_size_limit')
            preview = z.read('Preview/PrvText.txt').decode('utf-8-sig', 'replace')
            if blocks.items and blocks.items[-1]['text'] not in preview:
                blocks.warnings.add('preview_incomplete_body_used')


def _hwp_records(raw):
    pos = 0
    view = memoryview(raw)
    while pos < len(raw):
        if pos + 4 > len(raw):
            raise ValueError('truncated_hwp_record')
        header = struct.unpack_from('<I', view, pos)[0]
        pos += 4
        size = header >> 20
        if size == 0xfff:
            if pos + 4 > len(raw):
                raise ValueError('truncated_hwp_record')
            size = struct.unpack_from('<I', view, pos)[0]
            pos += 4
        end = pos + size
        if end > len(raw):
            raise ValueError('truncated_hwp_record')
        yield header & 0x3ff, (header >> 10) & 0x3ff, pos, view[pos:end]
        pos = end


@dataclass
class _HwpTable:
    level: int
    locator: str
    shape: tuple[int, int] | None = None
    cell: dict | None = None
    paragraphs_left: int = 0
    paragraph_level: int | None = None
    continuation: tuple | None = None

    def start_cell(self, payload):
        self.cell = None
        self.paragraph_level = None
        self.paragraphs_left = 0
        # A caption has its own paragraph list and is not a cell.
        if self.shape is None or len(payload) in (20, 22):
            return True
        # Files store an 8-byte list header before the 26-byte cell attributes.
        if len(payload) < 34:
            return False
        col, row, col_span, row_span = struct.unpack_from('<4H', payload, 8)
        rows, cols = self.shape
        if not (col_span and row_span and col + col_span <= cols and row + row_span <= rows):
            return False
        self.cell = dict(
            locator=f'{self.locator}/r{row}c{col}',
            row=str(row), col=str(col), rowSpan=str(row_span), colSpan=str(col_span),
        )
        self.paragraphs_left = struct.unpack_from('<H', payload)[0]
        return True


def _hwp_runs(text, shape_record, bold_shapes, underline_shapes):
    # Shape offsets count UTF-16 code units, including the units of inline controls.
    spans = iter(())
    if shape_record and (bold_shapes or underline_shapes) and len(shape_record) % 8 == 0:
        previous = -1
        for start, _ in struct.iter_unpack('<II', shape_record):
            if (previous == -1 and start != 0) or not previous < start < len(text) // 2:
                break
            previous = start
        else:
            spans = struct.iter_unpack('<II', shape_record)
    span = next(spans, None)
    runs = []
    current = bytearray()
    pos = 0
    style = (False, False)
    while pos + 1 < len(text):
        if span is not None and span[0] <= pos // 2:
            while span is not None and span[0] <= pos // 2:
                next_style = (span[1] in bold_shapes, span[1] in underline_shapes)
                span = next(spans, None)
            if current and next_style != style:
                runs.append((current.decode('utf-16-le', 'replace'), *style))
                current.clear()
            style = next_style
        code = struct.unpack_from('<H', text, pos)[0]
        if code == 11 and pos + 16 <= len(text) and text[pos+2:pos+6] == b' lbt':
            if current:
                runs.append((current.decode('utf-16-le', 'replace'), *style))
                current.clear()
            runs.append((None, False, False))
        if code >= 32:
            end = pos + 2
            if 0xd800 <= code <= 0xdbff and end + 1 < len(text):
                if 0xdc00 <= struct.unpack_from('<H', text, end)[0] <= 0xdfff:
                    end += 2
            current.extend(text[pos:end])
            pos = end
            continue
        if code in (9, 10, 13):
            current.extend(b'\t\0' if code == 9 else b'\n\0')
        pos += 16 if code in {1,2,3,4,5,6,7,8,9,11,12,14,15,16,17,18,19,20,21,22,23} else 2
    if current:
        runs.append((current.decode('utf-16-le', 'replace'), *style))
    return runs


def _hwp_section(raw, section, blocks, bold_shapes=(), underline_shapes=()):
    para_header, para_text, para_shape, ctrl_header, list_header, table_body = 66, 67, 68, 71, 72, 77
    tables = []
    inline_tails = {}
    pending = None

    def emit(runs, locator, cell):
        before = len(blocks.items)
        _add_styled(blocks, runs, locator)
        if cell and len(blocks.items) > before:
            blocks.items[-1]['cell'] = cell

    def emit_paragraph(paragraph, shapes=None):
        text, level, locator, cell = paragraph
        segments = [[]]
        for run in _hwp_runs(text, shapes, bold_shapes, underline_shapes):
            if run[0] is None:
                segments.append([])
            else:
                segments[-1].append(run)
        emit(segments[0], locator, cell)
        if len(segments) > 1:
            inline_tails[level] = deque(
                (segment, f'{locator}/after-table-{i}', cell)
                for i, segment in enumerate(segments[1:], 1)
            )

    def close_table(table):
        if table.continuation is not None:
            emit(*table.continuation)

    for tag, level, pos, payload in _hwp_records(raw):
        if pending:
            emit_paragraph(pending, payload if tag == para_shape and level == pending[1] else None)
            pending = None
        while tables and level <= tables[-1].level:
            close_table(tables.pop())
        for depth in list(inline_tails):
            if level < depth or (level == depth and tag == para_text):
                for continuation in inline_tails.pop(depth):
                    emit(*continuation)
        table = tables[-1] if tables else None
        if tag == ctrl_header and payload[:4] == b' lbt':
            parent = table.cell if table and table.paragraph_level == level - 1 else None
            locator = parent['locator'] if parent else section
            tails = inline_tails.get(level)
            continuation = tails.popleft() if tails else None
            if tails is not None and not tails:
                del inline_tails[level]
            tables.append(_HwpTable(level, f'{locator}/table@{pos}', continuation=continuation))
        elif table and level == table.level + 1 and tag == table_body:
            if len(payload) >= 8:
                table.shape = struct.unpack_from('<2H', payload, 4)
            if not table.shape or not all(table.shape):
                blocks.warnings.add('hwp_table_structure_partial')
        elif table and level == table.level + 1 and tag == list_header:
            if not table.start_cell(payload):
                blocks.warnings.add('hwp_table_structure_partial')
        elif table and tag == para_header and level in (table.level + 1, table.level + 2):
            # A cell's paragraphs may follow its list header at the same level.
            table.paragraph_level = None
            if table.paragraphs_left:
                table.paragraphs_left -= 1
                table.paragraph_level = level
        elif tag == para_text:
            cell = table.cell if table and table.paragraph_level == level - 1 else None
            pending = (payload, level, f'{section}@{pos}', cell)
    if pending:
        emit_paragraph(pending)
    while tables:
        close_table(tables.pop())
    for tails in inline_tails.values():
        for continuation in tails:
            emit(*continuation)


def _hwp_stream(ole, path, compressed):
    if ole.get_size(path) > MAX_XML:
        raise ExtractionLimit('hwp_size_limit')
    raw = ole.openstream(path).read()
    if compressed:
        inflater = zlib.decompressobj(-15)
        raw = inflater.decompress(raw, MAX_XML + 1)
        if len(raw) > MAX_XML or not inflater.eof:
            raise ExtractionLimit('hwp_decompression_limit')
    return raw


def _hwp_shapes(raw):
    bold, underline = set(), set()
    index = 0
    for tag, _, _, payload in _hwp_records(raw):
        if tag == 21:  # HWPTAG_CHAR_SHAPE: bold bit 1, underline position bits 2–3.
            if len(payload) >= 50:
                attrs = struct.unpack_from('<I', payload, 46)[0]
                if attrs & 2:
                    bold.add(index)
                if ((attrs >> 2) & 3) == 1:  # BOTTOM only. No inference from other line styles.
                    underline.add(index)
            index += 1
    return bold, underline


def _legacy_hwp(data, blocks):
    try:
        import olefile
    except ImportError:
        raise ValueError('hwp_reader_unavailable') from None
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        header = ole.openstream('FileHeader').read(256)
        if len(header) < 40 or not header.startswith(b'HWP Document File') or header[35] != 5:
            raise ValueError('unsupported_hwp_header')
        flags = struct.unpack_from('<I', header, 36)[0]
        # Password, distribution, DRM, certificate encryption, certificate DRM.
        if flags & ((1 << 1) | (1 << 2) | (1 << 4) | (1 << 8) | (1 << 10)):
            raise ValueError('protected_hwp')
        paths = [p for p in ole.listdir() if len(p) == 2 and p[0] == 'BodyText' and re.fullmatch('Section[0-9]+', p[1])]
        if not paths:
            raise ValueError('missing_body')
        bold_shapes, underline_shapes = set(), set()
        if ole.exists('DocInfo'):
            try:
                bold_shapes, underline_shapes = _hwp_shapes(_hwp_stream(ole, 'DocInfo', flags & 1))
            except (ValueError, OSError, zlib.error):
                blocks.warnings.add('hwp_character_styles_incomplete')
        for path in sorted(paths, key=lambda p: int(p[1][7:])):
            raw = _hwp_stream(ole, path, flags & 1)
            _hwp_section(raw, '/'.join(path), blocks, bold_shapes, underline_shapes)
        blocks.warnings.add('hwp_layout_and_styles_unverified')


_MEMBER_TYPES = {".hwp", ".hwpx", ".docx", ".pptx", ".xlsx", ".pdf", ".csv", ".tsv",
                 ".json", ".txt", ".md", ".markdown", ".png", ".jpg", ".jpeg", ".webp"}


def _archive(data, blocks, scans):
    # All members go through the normal attachment readers, without a second upload.
    from .materials import structured

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 120 or sum(f.file_size for f in entries) > MAX_XML:
            raise ExtractionLimit('archive_limit')
        paths = {}
        for f in entries:
            name = f.filename.replace('\\', '/')
            if not f.flag_bits & 0x800 and not name.isascii():
                try:
                    name = name.encode('cp437').decode('cp949')
                except UnicodeError:
                    pass
            path = PurePosixPath(name)
            if (path.is_absolute() or not path.name or '..' in path.parts or path in paths
                    or len(name) > 512 or re.match(r'^[a-zA-Z]:', name)
                    or any(ord(c) < 32 for c in name) or stat.S_ISLNK(f.external_attr >> 16)):
                raise ValueError('invalid_archive_path')
            paths[path] = f

        expanded = 0
        start = time.monotonic()
        for index, (path, entry) in enumerate(paths.items(), 1):
            if time.monotonic() - start > 190:
                raise ExtractionLimit("archive_limit")
            if entry.is_dir():
                continue
            if path.suffix.lower() not in _MEMBER_TYPES or entry.flag_bits & 1:
                blocks.warnings.update(('archive_members_skipped', 'zip_members_v2'))
                continue
            try:
                raw = archive.read(entry)
                if path.suffix.lower() in {'.hwpx', '.xlsx', '.pptx', '.docx', '.hwp'} and raw.startswith(b'PK'):
                    with zipfile.ZipFile(io.BytesIO(raw)) as office:
                        expanded += sum(i.file_size for i in office.infolist())
                    if expanded > MAX_ARCHIVE:
                        blocks.warnings.add('archive_limit')
                        continue
                result = structured(path.name, raw, scans=scans)
            except ExtractionBusy:
                raise
            except (OSError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error):
                blocks.warnings.add('archive_member_failed')
                continue
            if not result['blocks']:
                blocks.warnings.add('archive_member_failed')
            elif result['status'] != 'extracted':
                blocks.warnings.add('archive_member_partial')
            blocks.warnings.update(w for w in result['warnings'] if w.startswith('ocr_') or w == 'xlsx_display_cached_v1')
            for item in result['blocks']:
                if 'cell' in item:
                    # Several paragraphs may share a single cell metadata object.
                    cell = item['cell']
                    item['cell'] = dict(cell, locator=f"zip {index}/" + cell['locator'])
                blocks.size += max(len(item['text']), len(item.get('gfm', '')))
                if blocks.size > MAX_CHARS or len(blocks.items) >= MAX_BLOCKS:
                    raise ExtractionLimit('extraction_limit')
                item.update(id=f'b{len(blocks.items)+1}', member=str(path),
                            locator=f"zip {index}/{path}/{item['locator']}")
                blocks.items.append(item)


def image_pages(data, scans):
    # Poppler lists pixel dimensions and effective PPI. Ignore tiny logos.
    try:
        rows = scans._run("pdfimages", ["-list", "-"], data).splitlines()[2:]
        pages = set()
        for line in rows:
            fields = line.split()
            if len(fields) < 14 or fields[2] != b"image":
                continue
            w, h, x, y = (int(fields[i]) for i in (3, 4, -4, -3))
            if x > 0 and y > 0 and w * h >= 8 * x * y:
                pages.add(int(fields[0]))
        return pages
    except (ValueError, OSError, subprocess.SubprocessError, TimeoutError):
        return set()


def novel_lines(text, native):
    if not text:
        return
    existing = "".join(native.split())
    # Preserve OCR line numbers (cell coordinates) and repeated OCR-only rows.
    # Longer lines already use a substring check against the full native page.
    short = {s for row in native.splitlines() if len(s := "".join(row.split())) < 8}
    for i, line in enumerate(text.splitlines(), 1):
        clean = "".join(line.split())
        if clean and (clean not in short if len(clean) < 8 else clean not in existing):
            yield i, line


def _pdf(data, blocks, scans):
    with tempfile.TemporaryFile() as out:
        try:
            run_poppler("pdftotext", ["-layout", "-enc", "UTF-8", "-", "-"], data, stdout=out, timeout=15)
        except FileNotFoundError as exc:
            raise ValueError("pdf_reader_unavailable") from exc
        except subprocess.CalledProcessError as exc:
            raise ValueError("pdf_conversion_failed") from exc
        out.seek(0)
        pages = out.read(16_000_001).decode('utf-8').split('\f')
        if pages and not pages[-1].strip() and len(pages) > 1:
            pages.pop()  # pdftotext appends a final form feed.
        mixed = image_pages(data, scans) if any(s.strip() for s in pages) else set()
        if len(pages) > 10000:
            raise ExtractionLimit("pdf_page_limit")
        started = False
        for page, value in enumerate(pages, 1):
            for i, p in enumerate(re.split(r'\n\s*\n', value), 1):
                if p.strip():
                    blocks.add(p, f'page {page}/p' + str(i))
            if value.strip() and page not in mixed:
                continue
            if scans.background and started:
                scans.pending.append(page)
                blocks.warnings.add("ocr_pending")
                continue
            started = True
            text = scans.read(data, blocks.warnings, page)
            if not text:
                scans.failed.append(page)
            for i, line in novel_lines(text, value):
                blocks.add(line, f'page {page}/OCR {i}')
                if i in scans.cells:
                    blocks.items[-1]['grid_xywh'] = scans.cells[i]


def extract(filename, data, *, scans=None, office_wait: float = 0):
    if not isinstance(data, bytes) or len(data) > MAX_UPLOAD:
        raise ValueError('upload_size_limit')
    if (not isinstance(filename, str) or not filename or len(filename) > 255 or
            any(ch in filename for ch in ('/', '\\', '\0')) or filename in ('.', '..')):
        raise ValueError('invalid_filename')
    ext = PurePosixPath(filename).suffix.lower().lstrip('.')
    blocks = _Blocks()
    status = 'extracted'
    try:
        if ext in {'md', 'markdown', 'txt', 'csv', 'tsv', 'json'}:
            if len(data) > 4 * MAX_CHARS:
                raise ExtractionLimit('text_size_limit')
            for n, line in enumerate(data.decode('utf-8-sig').splitlines(), 1):
                blocks.add(line, f'line {n}')
        elif ext in {'hwpx', 'docx', 'pptx'}:
            _office(data, ext, blocks, wait=office_wait)
        elif ext == 'hwp':
            if data.startswith(b'PK'):
                _office(data, 'hwpx', blocks)
                blocks.warnings.add('hwpx_detected_by_content')
            else:
                _legacy_hwp(data, blocks)
        elif ext == 'zip':
            # Some reference reports are wrapped plain Markdown files.
            _archive(data, blocks, scans or ScanBudget())
        elif ext == 'pdf':
            _pdf(data, blocks, scans or ScanBudget())
        else:
            status = 'unsupported'
            blocks.warnings.add('unsupported_format')
        if status == 'extracted' and not blocks.items:
            status = 'partial' if 'ocr_pending' in blocks.warnings else 'failed'
            blocks.warnings.add('no_extractable_text')
        elif blocks.warnings - {'preview_incomplete_body_used','hwpx_detected_by_content','ocr_text','ocr_grid_fallback','ocr_korean_v5','ocr_cpu_fallback','xlsx_display_cached_v1'}:
            status = 'partial' if blocks.items else status
    except ExtractionBusy:
        raise
    except DefusedXmlException:
        status = 'partial' if blocks.items else 'failed'
        blocks.warnings.add('unsupported_xml_declaration')
    except (ValueError, KeyError, OSError, RuntimeError, EOFError, struct.error,
            zipfile.BadZipFile, zlib.error, ElementTree.ParseError, subprocess.TimeoutExpired) as exc:
        status = 'partial' if blocks.items else 'failed'
        code = str(exc)
        blocks.warnings.add(code if re.fullmatch('[a-z_]{1,64}', code) else 'invalid_or_unreadable_file')
    if blocks.no_underline and status == 'extracted' and blocks.items:
        blocks.items[0]['no_underline'] = True
    return {'blocks': blocks.items, 'status': status, 'warnings': sorted(blocks.warnings),
            'sha256': hashlib.sha256(data).hexdigest(), 'size': len(data)}
