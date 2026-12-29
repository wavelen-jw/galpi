"""Compose or revise an editable plan in the same local Onedit runtime as weekly compilation."""
from difflib import SequenceMatcher
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile
import json
import re

from fastapi import HTTPException

from ..backend.extraction import _tag, _xml
from . import weekly
from .policy import check


def _template(raw):
    if not raw or len(raw) > weekly.MAX_UPLOAD:
        return False
    try:
        weekly._content(raw)
    except (HTTPException, BadZipFile, ParseError, ValueError, KeyError):
        return False
    return True


def render(bridge, previous: bytes | None, title: str, period: str, tasks: list[dict]) -> tuple[bytes, bool]:
    """Return a new HWPX and whether we could reuse the previous plan's styles."""
    def line(value):
        return " ".join(value.split())

    plan: dict = dict(title=line(title), period=line(period), tasks=[
        dict(title=line(task["title"]), details=[line(row) for row in task["details"]])
        for task in tasks
    ])
    check(plan["title"] and plan["period"] and tasks and all(t["title"] for t in plan["tasks"]),
          "editor_weekly_file", 422)
    check(weekly._SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        with TemporaryDirectory(prefix="galpi-weekly-plan-") as tmp:
            root = Path(tmp)
            weekly._engine(bridge.assets, root)
            worker = Path(__file__).with_suffix(".mjs")
            (root / worker.name).write_bytes(worker.read_bytes())
            (root / "plan.json").write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
            if previous is not None and _template(previous):
                (root / "previous.hwpx").write_bytes(previous)
            result = weekly._worker(root, worker.name)
            output = (root / "result.hwpx").read_bytes()
            check(0 < len(output) <= weekly.MAX_UPLOAD, "editor_weekly_size", 413)
            return output, result["reused"]
    finally:
        weekly._SLOTS.release()


def _run_text(node):
    # The editor represents a typed tab or Shift+Enter as an inline element.
    # Preserve both its offset and the text following it.
    controls = {"tab": "\t", "lineBreak": "\n"}
    parts = [node.text or ""]
    for child in node:
        check(_tag(child) in controls and not child.text and len(child) == 0, "editor_weekly_file", 422)
        parts.extend((controls[_tag(child)], child.tail or ""))
    return "".join(parts)


def _outline(raw):
    """Read the same nonblank body and cell paragraphs as the native worker."""
    check(0 < len(raw) <= weekly.MAX_UPLOAD, "editor_weekly_size", 413)
    try:
        # Use the compilation guard for archive bounds and unsupported objects.
        weekly._content(raw)
        with ZipFile(BytesIO(raw)) as archive:
            section = _xml(archive, "Contents/section0.xml")
        lines, shape = [], []
        for node in section.iter():
            tag = _tag(node)
            if tag in {"tbl", "tc", "tr", "cellAddr", "cellSpan"}:
                shape.append((tag, node.attrib if tag in {"cellAddr", "cellSpan"} else None))
            elif tag == "p":
                style = None
                shape.append((tag, node.get("paraPrIDRef"), node.get("styleIDRef"),
                              node.get("pageBreak"), node.get("columnBreak")))
                lines.append([])
            elif tag == "run":
                style = node.get("charPrIDRef")
            elif tag == "t":
                check(lines, "editor_weekly_file", 422)
                if text := _run_text(node):
                    lines[-1].append((style, text))
    except (BadZipFile, ParseError, ValueError, KeyError, NotImplementedError):
        raise HTTPException(422, "editor_weekly_file") from None
    visible = [(i, spans) for i, spans in enumerate(lines) if any(s.strip() for _, s in spans)]
    return ["".join(text for _, text in spans) for _, spans in visible], visible, shape


def paragraphs(raw: bytes) -> list[str]:
    """Exact local text for alignment with reviewed edits. Never use as a model payload."""
    return _outline(raw)[0]


def _additions(before, shape, tasks, expected):
    """Use the reviewed outline's own markers or insert whole table rows."""
    if tasks is None or tasks == []:
        return [], []
    check(isinstance(tasks, list), "editor_weekly_file", 422)
    table = any(node[0] == "tbl" for node in shape)
    styles = {}
    if not table:
        for i, text in enumerate(before):
            match = re.match(r"^ *([□■ㅁ○◦ㅇ●•-]) +", text)
            if match:
                styles.setdefault("title" if match[1] in "□■ㅁ" else "detail", (i, match[0]))
        check("title" in styles and "detail" in styles, "editor_weekly_file", 422)
    donors, rows = [], []
    for task in tasks:
        check(isinstance(task, dict) and isinstance(task.get("details"), list) and task["details"],
              "editor_weekly_file", 422)
        if table:
            rows.append(len(task["details"]))
        for i, value in enumerate([task.get("title"), *task["details"]]):
            if not isinstance(value, str):
                raise HTTPException(422, "editor_weekly_file")
            check(value.strip() and all(ord(c) >= 32 for c in value),
                  "editor_weekly_file", 422)
            prefix = ""
            if not table:
                source, prefix = styles["detail" if i else "title"]
                donors.append(source)
            expected.append(prefix + " ".join(value.split()))
    return donors, rows


def revise(bridge, raw: bytes, changes: dict[int, str], *, additions=None) -> bytes:
    """Edit only accepted spans of the reviewed HWPX. Preserve private edits and styles."""
    before, runs, shape = _outline(raw)
    expected = before.copy()
    patches = {}
    for i, replacement in changes.items():
        check(type(i) is int and 0 <= i < len(before) and isinstance(replacement, str) and replacement.strip(),
              "editor_weekly_file", 422)
        if before[i] == replacement:
            continue
        # Native text offsets use Unicode code points. Work backwards so earlier
        # positions remain valid, even for multiple disjoint changes to one line.
        diff = SequenceMatcher(None, before[i], replacement, autojunk=False)
        patches[i] = [(a, b, replacement[x:y]) for op, a, b, x, y in reversed(diff.get_opcodes())
                      if op != "equal"]
        check(all(ord(c) >= 32 for a, b, text in patches[i] for c in before[i][a:b] + text),
              "editor_weekly_file", 422)
        expected[i] = replacement
    donors, rows = _additions(before, shape, additions, expected)
    if not patches and not additions:
        return raw
    check(weekly._SLOTS.acquire(blocking=False), "editor_weekly_busy", 429)
    try:
        with TemporaryDirectory(prefix="galpi-weekly-revision-") as tmp:
            root = Path(tmp)
            weekly._engine(bridge.assets, root)
            worker = Path(__file__).with_name("weekly_revision.mjs")
            (root / worker.name).write_bytes(worker.read_bytes())
            (root / "review.hwpx").write_bytes(raw)
            edits = dict(before=before, patches=patches, expected=expected, donors=donors, rows=rows)
            (root / "changes.json").write_text(json.dumps(edits, ensure_ascii=False), encoding="utf-8")
            weekly._worker(root, worker.name)
            output = (root / "result.hwpx").read_bytes()
        after, final, structure = _outline(output)
        if rows:
            # New rows go after the last cell and before any trailing blank paragraphs.
            end = max((i+1 for i, node in enumerate(shape) if node[0] == "cellSpan"), default=0)
            last = max((i+1 for i, node in enumerate(structure) if node[0] == "cellSpan"), default=0)
            check(end and sum(node[0] == "tr" for node in structure[end:last]) == len(rows),
                  "editor_weekly_integrity", 422)
            structure = structure[:end] + structure[last:]
        check(after == expected and len(structure) == len(shape) + len(donors) and structure[:len(shape)] == shape
              and all(index == final[i][0] and (i in patches or spans == final[i][1])
                      for i, (index, spans) in enumerate(runs)), "editor_weekly_integrity", 422)
        for i, source in enumerate(donors):
            donor, spans = runs[source]
            index, added = final[len(runs) + i]
            check(index == len(shape) + i and structure[index][:3] == shape[donor][:3]
                  and all(style == spans[0][0] for style, _ in added), "editor_weekly_integrity", 422)
        return output
    finally:
        weekly._SLOTS.release()
