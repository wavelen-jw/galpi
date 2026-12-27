"""Lineage of the generated manuscript. Manager edits always stay local."""

from collections import Counter, defaultdict
import json
import re

from .backend.store import digest
from .collection_analysis import UNITS, safe_measure
from .collection_text import MASK


def _answers(facts):
    """Keep exact single responses apart from repeated project rows and blanks."""
    fields = defaultdict(list)
    ambiguous = set()
    for fact in facts:
        local = defaultdict(list)
        body = "\n".join(fact["body"])
        for name, value in [*fact["entries"], *fact.get("explicitNone", ())]:
            # Never restore a field removed from the authorised, redacted text.
            if value.strip() and name in body and value in body and MASK not in value and MASK not in name:
                local[name].append(value)
        for name, values in local.items():
            if len(values) == 1:
                fields[name].append(values[0])
            else:
                ambiguous.add(name)
    return {k: Counter(values) for k, values in fields.items() if k not in ambiguous}


def majorities(facts, slots, *, answers=None):
    """Count a shared answer once per institution, only for unambiguous fields."""
    groups = {}
    for name, counts in (answers if answers is not None else _answers(facts)).items():
        if counts.total() != len(facts):
            continue
        value, size = counts.most_common(1)[0]
        if len(counts) > 1 and size * 2 > len(facts):
            ref = f"G{len(groups) + 1}"
            slots[ref] = f"{size}곳"
            groups[ref] = dict(field=name, value=value, count=size)
    return groups


def responses(facts, slots):
    """Supply counts for contrasting recurring answers even without a majority.

    Only compute on a fully authorised application set. A denominator is
    specific to one question, never the number of submitted files.
    """
    answers = _answers(facts)
    majority = majorities(facts, slots, answers=answers)
    known = {(v["field"], v["value"]): k for k, v in majority.items()}
    groups = {}

    def count(size):
        ref = f"G{len(known) + len(groups) + 1}"
        slots[ref] = f"{size}곳"
        return ref

    for name, counts in answers.items():
        # Do not copy individual free-text narratives into the aggregate.
        # The ordinary reading still covers every response.
        common = [(value, n) for value, n in counts.most_common() if n > 1]
        if len(common) < 2:
            continue
        total = count(counts.total())
        groups[total] = dict(field=name, answers={})
        for value, n in common:
            if (name, value) not in known:
                known[name, value] = count(n)
            groups[total]["answers"][known[name, value]] = value
    return majority, groups


def group_labels(data):
    """A rank or the number of respondents alone cannot identify an answer."""
    labels = {key: (v["field"], v["value"]) for key, v in data.get("majorities", {}).items()}
    for key, item in data.get("responses", {}).items():
        labels[key] = (item["field"], None)
        for ref, value in item["answers"].items():
            labels[ref] = (item["field"], value)
    return labels


def single_answers(fact):
    return {name: next(iter(counts)) for name, counts in _answers([fact]).items()}


def changed_answers(groups, baseline, facts, permitted):
    """Use the signed editions, even after other drafts intervened.

    Never restore historical text. An old category can be named only
    when still present among the current authorised recurring answers.
    """
    old = {r["target"]: r for r in baseline}
    fields = {group["field"]: set(group["answers"].values()) for group in groups.values()}
    changes = {}
    for row in facts:
        prior = old.get(row["target"])
        if (not prior or prior["applied"] == row["applied"]
                or prior["source"] not in permitted or row["source"] not in permitted):
            continue
        for name, value in single_answers(row).items():
            before = prior.get("answers", {}).get(name)
            if name not in fields or not before or value == before:
                continue
            pair = {"current": value}
            if before in fields[name]:
                pair["before"] = before
            changes.setdefault(row["agency"], {})[name] = pair
    return changes


def snapshot(task, facts, data, prior):
    """Keep local provenance separate from the text passed on to the next draft."""
    entries = data["agencies"]
    lineage = set()
    if prior and data.get("previous"):
        original = json.loads(prior["lines"])[0]["snapshot"]
        lineage.update(original["sources"].values())
        lineage.update(original.get("lineage", []))
    return dict(
        destination=task["destination"],
        instruction=digest(task["instruction"].encode()),
        lineage=sorted(lineage),
        sources={r["agency"]: r["source"] for r in facts if r["agency"] in entries},
        slots=data["slots"],
        metrics=data["metrics"],
        leaders=data["leaders"],
        ranges=data["ranges"],
        majorities=data.get("majorities", {}),
        groups=group_labels(data),
        labels={key: a["values"] for key, a in entries.items()},
    )


def previous(record, task, data, allowed):
    if not record or not record["ai_used"]:
        return
    rows = [r for r in json.loads(record["lines"]) if r.get("raw")]
    if not rows:
        return
    old = rows[0].get("snapshot")
    if (not old or old["destination"] != task["destination"]
            or old["instruction"] != digest(task["instruction"].encode())
            or not old["sources"].keys() <= data["agencies"].keys()
            or not set(old.get("lineage", [])) <= allowed
            or not set(old["sources"].values()) <= allowed):
        return
    # Legacy snapshots may have copied a masked contact into a metric name.
    # The old prose can quote that name too. Retain the archive only locally.
    for labels in (old["metrics"], *old["labels"].values()):
        if any(not safe_measure(name, old["slots"][ref]) for ref, name in labels.items()):
            return
    # Never use text, edit, or the locally resolved auto field. The old data
    # are comparison material, not another set of submissions to aggregate.
    prior = {r["id"]: dict(section=r["section"], sentence=r["raw"]) for r in rows}
    cited = {key for row in rows for key in row["refs"]}
    changed = {}
    for key in data["changed"]:
        if key not in old["sources"]:
            changed[key] = "추가"
            continue
        labels = old["labels"][key]
        changed[key] = dict(
            before={ref: [name, old["slots"][ref]] for ref, name in labels.items()},
            cases=[v for k, v in old["slots"].items() if k.startswith("C" + key[1:] + "_")],
        )
    # Group indices can be reused after a rank change, even at the same
    # count. Only explain cited old references within the authorised lineage.
    groups = {k: [*label, old["slots"][k]] for k, label in old.get("groups", {}).items() if k in cited}
    return dict(
        title=rows[0]["title"], lines=prior, changes=changed,
        oldGroups=groups,
        protected=[r["id"] for r in rows if r.get("edited")],
        oldValues={key: value for key, value in old["slots"].items()
                   if key in cited and data["slots"].get(key) != value},
        oldMetrics=old["metrics"], oldLeaders=old["leaders"], oldRanges=old.get("ranges", {}),
        oldMajorities=old.get("majorities", {}),
    )


LINK = re.compile(r"\[(!?)((?:overview|status|analysis|examples|actions)\d*|\+)\]\s*")


def paragraphs(lines, previous=None):
    """Adjacent references label a single observation. Text between them starts a new one."""
    protected = set(previous.get("protected", ())) if previous else set()

    def identity(match):
        # Keep the local edit attached if a formatter merged two observations.
        # Without an edit prefer the changed claim, then a named continuation.
        refs = LINK.finditer(match[0])
        return max(refs, key=lambda m: (m[2] in protected, bool(m[1]), m[2] != "+"))[0].rstrip() + " "

    for line in lines:
        if not line.startswith("○ "):
            yield line
            continue
        line = re.sub(rf"(?:{LINK.pattern}){{2,}}", identity, line)
        markers = list(LINK.finditer(line))
        start = 2
        for marker in markers[1:]:
            yield "○ " + line[start:marker.start()].strip()
            start = marker.start()
        yield "○ " + line[start:]


def link(rows, previous):
    """Carry paragraph identity across moves. Unmarked output remains backwards compatible."""
    old = previous["lines"] if previous else {}
    reserved = set()
    fixed = {"조사 개요", "제출 현황", "향후 조치"}
    for row in rows:
        key = row.get("link")
        # A new findings caption can still refer to the same edited observation.
        if key in old and key not in reserved and (
            old[key]["section"] == row["section"]
            or (old[key]["section"] not in fixed and row["section"] not in fixed)
        ):
            row["id"] = key
            reserved.add(key)
        else:
            if key:
                row["added"] = True
            row.pop("link", None)
            row.pop("invalidated", None)
    for row in rows:
        if row.get("link"):
            continue
        key = row["id"]
        i = 0
        while key in reserved or (row.get("added") and key in old):
            i += 1
            key = f'{row["id"].rstrip("0123456789")}{i}'
        row["id"] = key
        reserved.add(key)


def quantities(text):
    # Ignore thousands separators, retain dates, percentages and fractional values.
    return set(re.findall(rf"([+-]?\d+(?:\.\d+)?)\s*({UNITS}|%)?", text.replace(",", "")))


def attributed(text, names):
    """Associate explicit local subjects with their figures until the next named subject."""
    found = defaultdict(set)
    if names:
        pattern = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        parts = re.split("(" + pattern + ")", text)
        for name, clause in zip(parts[1::2], parts[2::2]):
            found[name].update(quantities(clause))
    return found


def conflict(edit, row):
    text, base, updated = edit["text"], edit["base"], row["auto"]
    if base == updated or text == updated:
        return False
    if not row.get("invalidated") and edit.get("evidence") and edit["evidence"] == row.get("evidence"):
        return False
    if not row.get("raw"):
        return True
    # Editing an explanation doesn't pin every total or the input manifest.
    # Preserve an unresolved conflict across further generations until resolved.
    if quantities(text) & (quantities(base) - quantities(updated)):
        return True
    names = set((edit.get("subjects") or {}).values()) | set(row.get("subjects", {}).values())
    if names:
        old, new = attributed(base, names), attributed(updated, names)
        for name, values in attributed(text, names).items():
            if values & (old[name] - new[name]):
                return True
    if row.get("link") and not row.get("invalidated"):
        return bool(edit.get("claim") and edit["claim"] != row["claim"])
    return True
