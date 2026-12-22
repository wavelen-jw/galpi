"""Read-only projection of native HWPX memos. Never address the live editor by ordinal."""

import json
from collections import Counter
from typing import TypedDict
import zipfile
import zlib

from fastapi import HTTPException
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .backend.extraction import MAX_CHARS, ExtractionBusy, _Blocks, _office, _tag

from .backend.materials import _document_parts
from .backend.store import digest, dump


def separate(block):
    """Display extracted body without silently splicing review text into it."""
    info = json.loads(block.pop("structure") or "{}")
    if not info.get("notes"):
        return
    parts = _document_parts(block["body"], info["notes"])
    block["body"] = "".join(p["text"] for p in parts if p["kind"] == "body")
    block["review"] = "unknown" if parts[0]["kind"] == "undetermined" else "separated"


class _Anchors:
    """Exact, same-paragraph text only. Never infer a location from matching words."""

    def __init__(self):
        self.fields = {}
        self.targets = {}
        self.remaining = MAX_CHARS

    def section(self, root):
        self.targets = {}
        begins = Counter(n.get("id") for n in root.iter() if _tag(n) == "fieldBegin")
        ends = Counter(
            n.get("beginIDRef") for n in root.iter() if _tag(n) == "fieldEnd"
        )
        for para in root.iter():
            if _tag(para) != "p":
                continue
            starts, text, pos = {}, [], 0
            for run in para:
                if _tag(run) != "run":
                    starts.clear()
                    continue
                for child in run:
                    if _tag(child) == "t" and not len(child):
                        value = child.text or ""
                        text.append(value)
                        pos += len(value)
                        continue
                    if _tag(child) != "ctrl":
                        starts.clear()
                        continue
                    for ctrl in child:
                        if _tag(ctrl) == "fieldBegin" and ctrl.get("type") == "MEMO":
                            key = ctrl.get("id")
                            if key and begins[key] == ends[key] == 1:
                                starts[key] = (ctrl, pos, len(text))
                        elif (
                            _tag(ctrl) == "fieldEnd"
                            and ctrl.get("beginIDRef") in starts
                        ):
                            node, start, i = starts.pop(ctrl.get("beginIDRef"))
                            if 0 < pos - start <= min(self.remaining, 10000):
                                self.remaining -= pos - start
                                self.targets[node] = dict(
                                    start=start, end=pos, text="".join(text[i:])
                                )
                        else:
                            starts.clear()

    def field(self, number, node, path):
        params = {
            p.get("name"): p.text
            for g in node
            if _tag(g) == "parameters"
            for p in g
            if p.get("name") in ("Author", "CreateDateTime") and not len(p)
        }
        self.fields[number] = dict(
            path=path,
            begin=node.get("id"),
            target=self.targets.get(node),
            author=params.get("Author"),
            created=params.get("CreateDateTime"),
        )


class MemoPage(TypedDict):
    number: int
    partial: bool
    items: list[dict]


def project(doc, version, data) -> MemoPage:
    # Reuse the bounded upload parser. Author, time and native location are
    # available only to this explicit review request, never indexed for the model.
    blocks, anchors = _Blocks(), _Anchors()
    try:
        _office(data, "hwpx", blocks, review=anchors)
    except ExtractionBusy as exc:
        raise HTTPException(503, "office_extraction_busy") from exc
    except (
        ValueError,
        KeyError,
        DefusedXmlException,
        ElementTree.ParseError,
        OSError,
        zipfile.BadZipFile,
        RuntimeError,
        zlib.error,
    ):
        return MemoPage(number=version["number"], partial=True, items=[])
    items = {}
    partial = "review_boundary_unknown" in blocks.warnings
    for row in blocks.items:
        notes = row.get("notes")
        if not notes:
            continue
        for part in _document_parts(row.get("gfm", row["text"]), notes):
            if part["kind"] == "body":
                continue
            if part["kind"] != "review_comment" or not part.get("memo"):
                partial = True
                continue
            idx = part["memo"]
            item = items.setdefault(
                idx,
                dict(
                    number=idx,
                    parent=part.get("parent"),
                    paragraphs={},
                    done=False,
                    events=[],
                ),
            )
            lines = item["paragraphs"]
            p = part["paragraph"]
            lines[p] = lines.get(p, "") + part["text"]
    for idx, item in items.items():
        item["text"] = "\n".join(item.pop("paragraphs").values())
        field = anchors.fields[idx]
        # This is a discussion key, NOT a selection token for a live editor.
        item["key"] = digest(
            dump(
                [
                    doc,
                    version["id"],
                    version["number"],
                    version["hash"],
                    field["path"],
                    field["begin"],
                    idx,
                    item["text"],
                ]
            ).encode()
        )
        item.update(
            author=field["author"], created=field["created"], target=field["target"]
        )
    return MemoPage(
        number=version["number"],
        partial=partial or len(items) != len(anchors.fields),
        items=list(items.values()),
    )


def with_events(db, doc, source, page):
    by_key = {m["key"]: m for m in page["items"]}
    for event in db.execute(
        """SELECT e.memo,e.created,e.action,e.body,
              coalesce(nullif(a.display_name,''),a.email) AS author
              FROM team_memo_events e JOIN galpi_accounts a ON a.workspace=e.author
              WHERE e.doc=? AND e.source=? ORDER BY e.rowid""",
        (doc, source),
    ):
        item = by_key.get(event["memo"])
        if item is None:
            page["partial"] = True
            continue
        if event["action"] != "reply":
            item["done"] = event["action"] == "resolve"
        item["events"].append(dict(event))
    return page
