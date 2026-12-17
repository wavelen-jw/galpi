"""Spend only unused context on the authorized originals of this conversation."""
from collections import Counter, defaultdict
import json

from astra_agent.context import _draft_sources, flatten
from chatnext.materials import attachment, model_passage, passage_row
from chatnext.runtime import limits
from chatnext.store import dump


FILE_BYTES = 160_000
_PARTIAL = "Partial file. Use read(source,start,count) for any original range."


def _groups(rows):
    """Group all cells of a table, including children, and keep split paragraphs together."""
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


def _units(run, db, rec, original, multi, cited):
    """Use the original projection. Reconsider a partial equal share only within the pool."""
    source = rec["source"]
    if "access" in original and multi:
        original, _ = attachment(run.store, db, run.owner, source, FILE_BYTES, model_view=True)
    rows = original.get("passages", ())
    if len(rows) == original["blocks"]:
        for group in ([rows] if "verbatim" in original else _groups(rows)):
            yield original, group
        return
    # The file itself exceeds the pool. Never introduce incomplete tables or fragments.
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
            grants[i] = FILE_BYTES - sum(limits(_parts(d)) for d in docs)
            if grants[i] <= 0:
                continue
            for j, rec in enumerate(docs):
                sid = rec["source"]
                if sid in used or "access" not in rec or visible[sid] > bool(rec.get("passages")):
                    continue
                used.add(sid)
                cited = links.get(sid, set())
                old = before.get(id(rec), rec)
                shown = {r["n"] for r in rec.get("passages", ())}
                served = limits(_parts(rec))
                for orig, block in _units(run, db, rec, old, len(docs) > 1, cited):
                    add = [r for r in block if r["n"] not in shown]
                    if not add:
                        continue
                    linked = bool(cited) and any(_location(run, r) in cited for r in block)
                    cost = sum(_cost(r) for r in add)
                    rank = (not linked, -i, served, j, add[0]["n"])
                    options.append((rank, cost, rec, orig, add))
                    served += cost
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
