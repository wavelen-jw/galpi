"""Derived navigation ranges. Only stored original blocks can be cited."""

from datetime import date
from itertools import groupby
import json
import re
from pathlib import Path
from .store import dump

VERSION = "source-outline-1"
MD = re.compile(r"^(#{1,6})\s+(.+)")
NUMBER = re.compile(r"^(?:[Ⅰ-ⅫIVX]+|\d{1,2})[.)]\s+\S")
DATE = re.compile(
    r"(?<!\d)((?:19|20)\d\d|[’']\d\d)[./-]\s*(\d{1,2})[./-]\s*(\d{1,2})(?!\d)"
)
META = re.compile(
    r"^(작성일|작성일자|작성부서|부서|작성자|date|author)\s*[:：]\s*(.+)", re.I
)


def calendar(text):
    m = DATE.search(text)
    if m:
        try:
            return date(
                int(m[1][-2:]) + 2000 if len(m[1]) == 3 else int(m[1]),
                int(m[2]),
                int(m[3]),
            ).isoformat()
        except ValueError:
            pass
    return None


def _outline_text(block):
    # Never use a reviewer's comment for a document title or date. If the
    # boundary itself is uncertain, leave this block out of the outline only.
    parts = block.get("parts")
    if block.get("notes"):
        from .materials import _document_parts

        text = block.get("gfm", block.get("body", block.get("text", "")))
        parts = _document_parts(text, block["notes"])
    if parts:
        return "".join(item["text"] for item in parts if item["kind"] == "body")
    return block.get("text", block.get("body", ""))


def outline(name, blocks):
    """Inclusive bounds. Typographic candidates are kept distinct from document markup."""
    if not blocks:
        return []
    if blocks[0].get("member"):
        # Members have independent heading hierarchies, including identically named files.
        sections = []
        offset = 0
        for member, group in groupby(blocks, key=lambda b: b.get("member")):
            rows = list(group)
            sections.append(dict(start=offset+1, end=offset+len(rows), level=1,
                                 title=member, basis="archive_member", parents=[],
                                 location=rows[0].get("locator", rows[0].get("loc"))))
            offset += len(rows)
        return sections
    views = [_outline_text(b).strip().replace("**", "") for b in blocks]
    entries = {}
    fence = ""
    for i, (b, txt) in enumerate(zip(blocks, views)):
        if b.get("cell") or b.get("cells") or not txt:
            continue
        marker = (
            re.match(r"^(`{3,}|~{3,})", txt)
            if name.lower().endswith((".md", ".markdown", ".txt"))
            else None
        )
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
            continue
        if fence:
            continue
        heading = MD.match(txt)
        level = b.get("level")
        if heading or level:
            entries[i] = (
                len(heading[1]) if heading else level,
                heading[2] if heading else txt,
                "markup",
                i,
            )
        elif len(txt) <= 140 and (NUMBER.match(txt) or txt.startswith("□ ")):
            entries[i] = (2, txt, "heading_candidate", i)
        # A short cover line bearing a printed date followed by an enumerated section.
        if (
            i
            and "/" in txt
            and len(txt) <= 220
            and DATE.search(txt)
            and any(NUMBER.match(s) for s in views[i + 1 : i + 4])
        ):
            j = i - 1
            if (
                0 < len(views[j]) <= 120
                and not blocks[j].get("cell")
                and not NUMBER.match(views[j])
            ):
                if (
                    j
                    and len(views[j - 1]) <= 52
                    and not re.match(r"^[#*○ㅇ□※\d]", views[j - 1])
                    and not blocks[j - 1].get("cell")
                ):
                    j -= 1
                entries[j] = (1, " ".join(views[j:i]), "cover_candidate", i)
    if 0 not in entries or entries[0][0] != 1:
        # File identity is verified; a logical report boundary is not inferred from the filename.
        if 0 not in entries:
            entries[0] = (1, Path(name).stem, "filename", 0)
    spans = []
    stack = []
    for idx, (level, title, confidence, proof) in sorted(entries.items()):
        while stack and stack[-1]["level"] >= level:
            stack.pop()["end"] = idx
        item: dict = dict(
            start=idx + 1,
            end=len(blocks),
            level=level,
            title=title[:240],
            basis=confidence,
            location=blocks[idx].get("locator", blocks[idx].get("loc")),
            parents=[r["title"] for r in stack],
        )
        if confidence == "cover_candidate":
            item["cover"] = dict(
                text=views[proof],
                location=blocks[proof].get("locator", blocks[proof].get("loc")),
            )
            if dt := calendar(views[proof]):
                item["date"] = dt
        if level == 1:
            for k in range(proof + 1, min(proof + 5, len(blocks))):
                if k in entries:
                    break
                m = META.match(views[k])
                if m:
                    item.setdefault("printed_metadata", []).append(
                        dict(
                            label=m[1],
                            value=m[2][:180],
                            location=blocks[k].get("locator", blocks[k].get("loc")),
                        )
                    )
                    if m[1].casefold() in {"작성일", "작성일자", "date"} and (
                        dt := calendar(m[2])
                    ):
                        item["date"] = dt
        stack.append(item)
        spans.append(item)
    return spans


def for_source(db, source):
    cached = db.execute(
        "select payload from document_outlines where source=? and hash=? and parser=?",
        (source["id"], source["hash"], VERSION),
    ).fetchone()
    if cached:
        return json.loads(cached[0])
    blocks = [
        dict(r) | json.loads(r["structure"])
        for r in db.execute(
            "select n,loc,body,structure from blocks where source=? order by n",
            (source["id"],),
        )
    ]
    # Older DOCX uploads predate paragraph-style metadata. Re-read only byte-verified originals.
    if source["name"].lower().endswith(".docx") and not any(
        b.get("level") for b in blocks
    ):
        from .materials import parsed_blocks
        from .store import digest

        from .objects import root_for
        path = root_for(db) / "files" / source["hash"]
        if path.is_file():
            raw = path.read_bytes()
            if digest(raw) != source["hash"]:
                raise ValueError("source_hash_mismatch")
            _, original = parsed_blocks(source["name"], raw)
            if len(blocks) == len(original) and all(
                a["loc"] == b["locator"] and a["body"] == b.get("gfm", b["text"])
                for a, b in zip(blocks, original)
            ):
                blocks = original
    items = outline(source["name"], blocks)
    written = db.execute(
        """insert or replace into document_outlines(source,hash,parser,payload)
                        select id,hash,?,? from sources where id=? and hash=? and approved=1""",
        (VERSION, dump(items), source["id"], source["hash"]),
    )
    if not written.rowcount:
        raise PermissionError("source_no_longer_approved")
    return items


def scoped_source(db, owner, value):
    sid, sep, part = value.partition("@")
    s = db.execute(
        "select id,name,hash,version from sources where owner=? and approved=1 and id=?",
        (owner, sid),
    ).fetchone()
    if not s:
        raise PermissionError("unavailable_source")
    if not sep:
        return s, None
    span = next((r for r in for_source(db, s) if str(r["start"]) == part), None)
    if not span:
        raise ValueError("unknown_section")
    return s, span


def catalog(db, owner, query, source=None):
    if source:
        s, span = scoped_source(db, owner, source)
        sources = [s]
    else:
        span = None
        sources = db.execute(
            "select id,name,hash,version from sources where owner=? and approved=1 order by created desc,rowid desc",
            (owner,),
        ).fetchall()
    terms = re.findall(r"[^\W_]+", query.casefold())[:24]
    year_range = re.search(r"\b(\d{4})\s*[-~–]\s*(\d{4})\b", query)
    found = []
    for s in sources:
        for v in for_source(db, s):
            if span and not span["start"] <= v["start"] <= span["end"]:
                continue
            if year_range and (
                not v.get("date")
                or not int(year_range[1]) <= int(v["date"][:4]) <= int(year_range[2])
            ):
                continue
            text = " ".join(
                [
                    s["name"],
                    *v["parents"],
                    v["title"],
                    v.get("date", ""),
                    dump(v.get("printed_metadata", [])),
                ]
            ).casefold()
            hits = sum(t in text for t in terms)
            if terms and not hits:
                continue
            found.append(
                (
                    hits,
                    dict(
                        v,
                        file=s["name"],
                        version=s["version"],
                        source=s["id"] + "@" + str(v["start"]),
                    ),
                )
            )
    if not terms:
        # Show the outer ranges before their children. Keep both ends if the collection itself is long.
        roots = [p for p in found if p[1]["level"] == 1]
        if len(roots) > 32:
            roots = roots[:16] + roots[-16:]
        children = [p for p in found if p[1]["level"] != 1]
        total = len(found)
        return dict(
            total=total,
            sections=[r for _, r in (roots + children)[:32]],
            truncated=total > 32,
        )
    found.sort(key=lambda p: -p[0])
    return dict(
        total=len(found), sections=[r for _, r in found[:32]], truncated=len(found) > 32
    )
