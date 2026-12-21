"""Spend only unused context on the authorized originals of this conversation."""
from collections import Counter, defaultdict
from itertools import groupby
import json
import re

from galpi.core.context import _draft_sources, flatten
from galpi.backend.materials import attachment, model_passage, passage_row
from galpi.backend.runtime import limits
from galpi.backend.store import dump


FILE_BYTES = 160_000
# Explicit breadth in the current request only. This changes how much of
# the attached originals can use spare space, never the answer or tool choice.
_WHOLE = re.compile(r"전체|전부|모든|모두|전수|빠짐없|누락\s*없이|\b(?:all|every|entire)\b", re.I)
_PARTIAL = "Partial file. Use read(source,start,count) for any original range."


def _groups(rows):
    """Group all cells of a table, including children, and keep split paragraphs together."""
    for _, group in groupby(rows, key=lambda row: row.get("member")):
        yield from _member_groups(list(group))


def _member_groups(rows):
    last = {}
    for i, row in enumerate(rows):
        if "cells" in row:
            last["sheet"] = i
        if cell := row.get("cell"):
            last[cell.get("table")] = i
            if "parentCell" in cell:
                last[cell["parentCell"].get("table")] = i
    start = end = 0
    for i, row in enumerate(rows):
        if "cells" in row:
            end = max(end, last["sheet"])
        if cell := row.get("cell"):
            end = max(end, last[cell.get("table")], last[cell.get("parentCell", cell).get("table")])
        # parsed_blocks splits a single original paragraph at this length.
        size = len(row.get("body", "")) + sum(len(p["text"]) for p in row.get("parts", ()))
        if i >= end and size != 10_000:
            yield rows[start:i+1]
            start = i+1
    if start < len(rows):
        yield rows[start:]


def _links(run, db, frames):
    """Valid block addresses only. A previous claim has no authority over the user."""
    if len(frames) < 2 or (run.evidence.current_files and not run.params.target):
        return {}
    ref = run.params.target or frames[-2].source
    draft = next((f for f in frames[:-1] if f.source == ref and f.addressable), None)
    if not draft or not draft.answer or "[" not in draft.answer:
        return {}
    prior = db.execute("select refs,answer from turns where owner=? and id=? and status='completed'",
                       (run.owner, ref)).fetchone()
    if not prior or prior["answer"] != draft.answer:
        return {}
    refs = json.loads(prior["refs"])
    links = defaultdict(set)
    # Same authorization, branch, number and unique live block as selected-answer read.
    for item in _draft_sources(db, prior, run.evidence, maximum=None):
        for key in item["block_by_ref"]:
            links[item["source"]].add(refs[int(key[1:])-1]["location"])
    return links


def _parts(rec):
    return {k: rec[k] for k in ("passages", "spacing", "verbatim", "ranges") if k in rec}


def _location(run, row):
    if "loc" in row:
        return row["loc"]
    return run.evidence.refs[int(row["ref"][1:])-1]["location"]


def _standalone(run, row):
    return "cell" not in row and "cells" not in row and "/extracted-char " not in _location(run, row)


def _units(run, db, rec, original, multi, cited, extra_room=0):
    """Use the original projection. Reconsider a partial equal share only within the pool."""
    source = rec["source"]
    selector = getattr(run.evidence, "select_passages", None)
    refreshed = "access" in original and (multi or extra_room)
    if refreshed:
        original, _ = attachment(run.store, db, run.owner, source, FILE_BYTES + extra_room, model_view=True,
                                 select=selector)
    rows = original.get("passages", ())
    if len(rows) == original["blocks"]:
        for group in ([rows] if "verbatim" in original else _groups(rows)):
            if extra_room and multi and ("cells" in group[0] or "cell" in group[0]):
                for band in _table_bands(group):
                    yield original, band
            else:
                yield original, group
        return
    # The file itself exceeds the pool. Reuse complete bands selected from
    # the original rows; never reconstruct a band by guessing across gaps.
    for loc in sorted(cited):
        hits = db.execute("select n,loc,body,structure from blocks where source=? and loc=? limit 2",
                          (source, loc)).fetchall()
        if len(hits) == 1:
            part = model_passage(passage_row(hits[0], model_view=True))
            if _standalone(run, part):
                yield original, [part]
    if original is not rec:
        for row in rows:
            if _standalone(run, row) and _location(run, row) not in cited:
                yield original, [row]
        if extra_room:
            # The selector emits whole merged bands, including nested cells.
            # Never promote a legacy partial sample from a different selector.
            if refreshed and getattr(selector, "func", selector) is select_passages:
                for group in _groups(rows):
                    if "cell" in group[0] or "cells" in group[0]:
                        for band in _table_bands(group):
                            yield original, band


def _reopen(frames, history, room):
    """When a large reduction left space, prefer intact recent exchanges over previews."""
    restored = 0
    for f in reversed(frames[:-1]):
        pair = history.get(f.source)
        if not pair or pair == (f.question, f.answer):
            continue
        size = limits(list(f.items()))
        saved = f.question, f.answer, f.shortened
        f.question, f.answer = pair
        f.shortened = {}
        cost = limits(list(f.items())) - size
        if cost <= room:
            room -= cost
            restored += 1
        else:
            f.question, f.answer, f.shortened = saved
    return restored, room


def paired_changes(records):
    """Highlight aligned, fully supplied passages. Position is not proof of chronology."""
    docs = [d for d in records if "passages" in d and "blocks" in d]
    if len(docs) != 2:
        return
    left, right = docs
    if (left["name"] != right["name"] or left["version"] == right["version"]
            or left["blocks"] != right["blocks"]
            or any(len(d["passages"]) != d["blocks"] for d in docs)):
        return
    differences = []
    for a, b in zip(left["passages"], right["passages"]):
        if (a["n"] != b["n"] or a.get("cell") != b.get("cell")
                or "body" not in a or "body" not in b):
            return
        if a["body"] != b["body"]:
            differences.append(a["n"])
            if len(differences) > 32:
                return
    if differences:
        for d in docs:
            d["different_body_at_n"] = differences


def _ambiguous(db, owner, records):
    editions, copies = defaultdict(set), defaultdict(set)
    for d in records:
        h = db.execute("select hash from sources where id=? and owner=? and approved=1 "
                       "and name=? and version=?", (d["source"], owner, d["name"], d["version"])).fetchone()
        if not h:
            raise PermissionError("attachment_not_approved")
        editions[d["name"]].add(d["source"])
        copies[h[0]].add(d["source"])
    return {s for group in (*copies.values(), *editions.values()) if len(group) > 1 for s in group}


def _cost(row):
    # The row travels inside a serialized user data part. Include escaping, comma and ref.
    if "loc" in row:
        row = {k: v for k, v in row.items() if k != "loc"}
        row["ref"] = "S9999999"
    return limits(dump(row)) - 1


def refill(run, frames, before, history, room):
    """Retain existing grants. Then prefer linked whole units, recent turns, least served files."""
    # The engine already reserved the full output, tools and a subsequent
    # request, and measures the final candidate again before committing it.
    whole = bool(frames[-1].records and _WHOLE.search(frames[-1].question)
                 and any("access" in d for d in frames[-1].records))
    restored = 0
    if not whole:
        restored, room = _reopen(frames, history, room)
    files = [[r for r in f.records if "blocks" in r] for f in frames]
    flat = [r for group in files for r in group]
    visible = Counter(r["source"] for r in flat if r.get("passages"))
    options, grants = [], {}
    with run.store.db() as db:
        run.guard(db)
        used = _ambiguous(db, run.owner, flat)
        links = _links(run, db, frames) if flat else {}
        for i in reversed(range(len(files))):
            docs = files[i]
            review = whole and i == len(files) - 1
            grants[i] = room if review else FILE_BYTES - sum(limits(_parts(d)) for d in docs)
            if grants[i] <= 0:
                continue
            for j, rec in enumerate(docs):
                sid = rec["source"]
                if "access" not in rec or (not review and (
                        sid in used or visible[sid] > bool(rec.get("passages")))):
                    continue
                used.add(sid)
                cited = links.get(sid, set())
                old = before.get(id(rec), rec)
                shown = {r["n"] for r in rec.get("passages", ())}
                served = limits(_parts(rec))
                for orig, block in _units(run, db, rec, old, len(docs) > 1, cited, room if review else 0):
                    add = [r for r in block if r["n"] not in shown]
                    if not add:
                        continue
                    linked = bool(cited) and any(_location(run, r) in cited for r in block)
                    cost = sum(_cost(r) for r in add)
                    rank = (not linked, -i, served, j, add[0]["n"])
                    options.append((rank, cost, rec, orig, add))
                    served += cost
    # A complete file no longer needs its sampling map. Credit that space
    # only when the entire set fits together, never for a partial candidate.
    if whole:
        here = len(files)-1
        current = [op for op in options if -op[0][1] == here]
        filled = Counter()
        for _, _, rec, orig, add in current:
            if "access" not in orig:
                filled[id(rec)] += len(add)
        if current and all(filled[id(d)] + len(d.get("passages", ())) == d["blocks"] for d in files[here]):
            saving = sum(limits(dump(d["ranges"])) for d in files[here] if "ranges" in d)
            cost = sum(op[1] for op in current)
            originals = {id(rec): orig for _, _, rec, orig, _ in current}
            cost += sum(64+sum(limits(dump(orig[k]))+24 for k in ("spacing","verbatim") if k in orig)
                        for orig in originals.values())
            if cost <= room + saving:
                room += saving
                grants[here] += saving
                options = current
    chosen = {}
    extra = linked_count = 0
    for rank, cost, rec, orig, rows in sorted(options, key=lambda x: x[0]):
        regular, neg, *_ = rank
        key = id(rec)
        if key not in chosen:
            # File metadata is itself escaped in the input text. A fixed
            # allowance can overflow by a few bytes and reject *all* grants.
            overhead = 24
            if not rec.get("passages"):
                partial = dict(rec, access=_PARTIAL, passages=[])
                overhead = max(overhead, limits(dump(partial)) - limits(dump(rec)))
            cost += overhead + sum(limits(dump(orig[k])) + 24 for k in ("spacing", "verbatim")
                             if k in orig and k not in rec)
        if cost > min(room, grants[-neg]):
            continue
        room -= cost
        grants[-neg] -= cost
        chosen.setdefault(key, (orig, []))[1].extend(rows)
        extra += len(rows)
        if not regular:
            linked_count += 1
    if whole:
        restored, room = _reopen(frames, history, room)
    if not chosen and not restored:
        return
    # Number new references in original order. Never renumber old answers.
    for rec in flat:
        if id(rec) not in chosen:
            continue
        orig, rows = chosen[id(rec)]
        for part in sorted(rows, key=lambda r: r["n"]):
            if "loc" in part:
                part["ref"] = run.evidence.cite(rec["source"], part.pop("loc"), rec["name"])
        present = sorted([*rec.get("passages", ()), *rows], key=lambda r: r["n"])
        if len(present) == orig["blocks"] and "access" not in orig:
            for name in ("access", "ranges", "verbatim", "spacing"):
                if name in orig:
                    rec[name] = orig[name]
                else:
                    rec.pop(name, None)
        elif not rec.get("passages"):
            rec["access"] = _PARTIAL
        rec["passages"] = present
    return flatten(frames), dict(operation="attachment_refill", added_blocks=extra,
                                 linked_groups=linked_count, documents=len(chosen),
                                 restored_exchanges=restored)


def _table_bands(group):
    """Oversized tables only. Keep merged rows and child tables together."""
    if all("cells" in row for row in group):
        return [[r] for r in group]
    bands = []
    end = last = -1
    for row in group:
        cell = row.get("cell", {})
        parent = cell.get("parentCell")
        if parent:
            if not bands or parent.get("table") != group[0]["cell"].get("table"):
                return [group]
            bands[-1].append(row)
            continue
        try:
            n, span = int(cell["row"]), int(cell.get("rowSpan", 1))
        except (TypeError, ValueError, KeyError):
            return [group]
        if n < last or span < 1 or "vMerge" in cell:
            return [group]
        if n > end:
            bands.append([])
        if not bands:
            return [group]
        bands[-1].append(row)
        last, end = n, max(end, n + span - 1)
    return bands


def select_passages(rows, ranges, budget, words, *, name=""):
    """Choose whole paragraphs and tables. Large tables use explicit row ranges."""
    from .recall import _score

    # Use the existing outline rules (including body/comment separation).
    # Keep exact 1-based bounds; candidates remain distinct from explicit markup.
    from galpi.backend.sections import outline
    slot = 0
    for section in outline(name, rows):
        if section["basis"] == "filename":
            continue
        while section["start"] > ranges[slot]["end"]:
            slot += 1
        part = ranges[slot]
        entries = part.setdefault("outline", [])
        if len(entries) < 3:
            part.pop("topics", None)
            entries.append(dict(start=section["start"], end=section["end"], level=section["level"],
                                title=section["title"][:80], basis=section["basis"]))

    bins = [[] for _ in ranges]
    slot = 0
    pool = budget - limits(ranges)
    for group in _groups(rows):
        first, last = group[0]["n"], group[-1]["n"]
        table = "cell" in group[0] or "cells" in group[0]
        size = sum(limits(row)+18 for row in group)
        bands = _table_bands(group) if table and size > pool else [group]
        for j, band in enumerate(bands):
            while band[0]["n"] > ranges[slot]["end"]:
                slot += 1
            if table:
                tables = ranges[slot].setdefault("tables", [])
                if len(tables) < 3 and [first,last] not in tables:
                    tables.append([first,last])
            score = max((_score(words, row.get("body") or dump(row.get("cells", row.get("parts", ()))))
                         for row in band), default=0) if words else 0
            if len(bands) > 1:
                size = sum(limits(row)+18 for row in band)
                if not j:
                    score += 100  # Include the leading row with its original column labels.
            bins[slot].append((score, size, band))

    room = budget - limits(ranges) - 4
    # Leave space for relevant groups larger than a range's equal share.
    selected = []
    pending = []
    for bucket in bins:
        allowance = room // len(bins)
        for score, size, band in sorted(bucket, key=lambda x: -x[0]):
            if size <= allowance:
                selected.extend(band)
                allowance -= size
            else:
                pending.append((score, size, band))
                if score and size <= room:
                    # Do not spend the rest on fillers before a match fits.
                    allowance = 0
    room -= sum(limits(row)+18 for row in selected)
    for _, size, band in sorted(pending, key=lambda x: -x[0]):
        if size <= room:
            room -= size
            selected.extend(band)
    return sorted(selected, key=lambda row: row["n"])
