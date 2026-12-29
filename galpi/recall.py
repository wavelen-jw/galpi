"""Live, bounded account recall. No saved topic graph or inferred approvals.

Reuse the authorized history and edition views on every request. Similarity
chooses reading locations only. Choices, the user's words, prior drafts and
saved revisions remain distinct and can be reopened through their normal refs.
"""
from collections import defaultdict
from contextlib import nullcontext
from difflib import SequenceMatcher
from itertools import batched, takewhile
import json
import re
import time
import unicodedata

from galpi.backend import history, materials
from galpi.backend.compaction import policy
from galpi.backend.embeddings import EmbeddingError
from galpi.backend.materials import excerpt, model_passage, ranked
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from .personal import decision_context, no_topic, profile
from .recurrence import durable, same_subject
from .sources import timestamp


# Retrieval cues, not an intent router. A short continuation may reuse locations
# that were actually sent last turn. Never reuse the text or dormant old refs.
_HISTORY = re.compile(r"지난번|아까|지난\s*대화|저번|이전[에의 ]|앞서|지난주|그때|전에\s|직전|지난\s*달|예전에|지난\s*회의|last time|previous", re.I)
_FOLLOW = re.compile(r"^(?:그(?:중|거|것|걸|대로|\s)|이어서|계속|방금|위\s|거기|앞서|두\s*번째|다시\s|same\b|continue\b)", re.I)
_STOP = set("""그리고 어떻게 지금 이번 오늘 내일 언제 지난 지난번 저번 관련 대한 대해 해당 상황 최근 최신
 이전 전에 앞서 오늘은 맞게 지난주 기준 내용 작성 다시 정리 작성해 써줘 해줘 알려줘 바꿔줘 만들어줘
 문서 보고서 다시써줘 안내해 설명해 준비해 해주세요 부탁해 주겠어 정리해 보여줘 무엇인지 방안
 보강해 보완해 수정해 고쳐줘 간략히 설명해줘 고쳐 더해줘 답변 질문 부분 항목 계획 자료 첨부
 please from this that with last time previous""".split())
_END = re.compile(r"(.{2,}?)(?:으로|에서|에게|처럼|까지|부터|에는|[을를은는이가에의과와로도])$")
# Applies only to optional, proactive retrieval. Explicit search remains open
# to all allowed results and can build missing vector entries on demand.
_SEMANTIC = 0.32

_DRAFT = re.compile(
    r"초안|문안|(?:지난|앞선|전|기존|이전|직전|그|너의|지난번)\s*(?:답변|응답)|원고|작성했|작성한|써\s*준|써줬|제안한|수정|바꿔|보강|보완|고쳐|다듬|재작성|다시\s*써|이어\s*서|복원|되돌"
    r"|\b(?:draft|reply|response|rewrite|revise|restore)\b", re.I
)


def reuse_draft(question):
    """A previous reply can be a writing baseline, not independent corroboration."""
    return bool(_DRAFT.search(question))


def terms(query):
    words = (m[0].casefold() for m in re.finditer(r"[^\W_]{2,}", query[:700]))
    # Polite variants of the same request verb are not a topic match.
    return tuple(dict.fromkeys(w for s in words if s not in _STOP
                               if (w := _END.sub(r"\1", s)) not in _STOP
                               and w.removesuffix("주세요").removesuffix("줘") not in _STOP))[:12]


def _score(words, value):
    text = value.casefold()
    return sum(min(8, len(w)) for w in words if w in text)


def _vector(ev, db, query):
    """At most one query embedding. Never warm an account during a chat."""
    index = ev.store.history_index
    try:
        if not materials.contract().dim or (index and index.cold_encoder):
            return None
        # Don't start a loader for an empty account or a pending first write.
        if not db.execute("""SELECT 1 FROM record_vectors WHERE owner=? UNION ALL
                SELECT 1 FROM sources s JOIN blocks b ON b.source=s.id
                WHERE s.owner=? AND s.approved=1 AND b.vec IS NOT NULL LIMIT 1""",
                          (ev.owner, ev.owner)).fetchone():
            return None
        cache = getattr(index, "query_vectors", None)
        if cache is not None:
            vector = cache.get(ev.scope, query, ev.recall_timings, index)
        else:
            with index.foreground(None) if index else nullcontext():
                vector = materials.embed([query], "query")[0]
        if vector is not None and ev.query_cache is not None:
            ev.query_cache[materials.contract().key, query] = vector
        return vector
    except EmbeddingError:
        return None


def _sources(refs, numbers):
    return {ref["source"] for i, ref in enumerate(json.loads(refs), 1)
            if i in numbers and ref.get("source")} if numbers else set()


def previous_sources(prior, q):
    # An explicit S address belongs to this conversation only.
    numbers = {int(n) for n in re.findall(r"(?<![a-zA-Z0-9])S([1-9][0-9]{0,5})(?![0-9])", q)}
    if numbers or not _FOLLOW.search(q.strip()):
        return _sources(prior["refs"], numbers)
    receipts = json.loads(prior["receipts"])
    numbers = receipts[-1].get("contextReferences", ()) if receipts else ()
    return _sources(prior["refs"], numbers)


def _documents(ev, db, words, vector):
    """Select passages even when another file was matched by name or linked."""
    from .editions import families
    files = {r["id"]: dict(r,series=group[0]["id"]) for group in families(db,ev.owner,approved=True)
             for r in group}
    scores = {k: _score(words, r["name"]) for k, r in files.items()}
    dense = defaultdict(float)
    hits = defaultdict(list)
    if words and files:
        similarities = {}
        for b in ranked(db, ev.owner, " ".join(words), limit=24, dense=vector is not None,
                        query_vector=vector, similarities=similarities, include_structure=True):
            key = b["source"]
            text_score = _score(words, b["body"])
            # At the minimum proactive score, two short substrings can
            # accidentally link unrelated jobs (e.g. 회의 in 회의실).
            # Require whole terms for this weak body-only match. Filenames,
            # semantic retrieval, short queries and explicit search stay open.
            if text_score == 4 and len(words) > 2:
                matched = _matched(words, b["body"])
                if len(matched) == 2:
                    tokens = re.findall(r"[^\W_]{2,}", b["body"].casefold())
                    if not matched.issubset(set(tokens) | {_END.sub(r"\1", t) for t in tokens}):
                        text_score = 0
            similarity = similarities.get((key, b["n"]), 0)
            scores[key] = max(scores[key], text_score)
            dense[key] = max(dense[key], similarity)
            if text_score or similarity >= _SEMANTIC:
                hits[key].append((text_score, similarity, b))
    return files, scores, dense, hits


def _matches(ev, db, row, frames, words, past, choices, vector, files, scores, dense):
    """Rank full original spans using only committed, matching index vectors.

    Keep small routing records in memory. The original text is read again only
    for the chosen excerpts. A conversation's displayed section is irrelevant.
    """
    # Searching for a project name in a prior reply may locate a later
    # user correction. Matching it does not authorize sending that reply.
    allow_drafts = ev.include_drafts or (past and reuse_draft(row["question"]))
    current = {f.source for f in frames}
    rows, offsets = {}, {}
    links = defaultdict(list)
    for sid, f in files.items():
        if f["turn"]:
            links[f["turn"]].append(sid)
    def spans(r):
        key = r["id"]
        if key in current:
            return
        sources = [s for s in links[key] + json.loads(r["attachments"]) if s in files]
        used = set()
        if r["used"] and _HISTORY.search(r["question"]):
            used = _sources(r["refs"], json.loads(r["used"]))
        rows[key] = dict(id=key, parent=r["parent"], seq=r["seq"], files=sources, used=used)
        scores[key] = 0
        question = durable(r["question"])
        if not past and (not question or not same_subject(question, row["question"])):
            rows[key].update(used=set(), skip=True)
            return
        separate = bool(question and question != r["question"])
        if len(words) >= 3:
            rows[key]["matches"] = _matched(words, question or r["question"])
        scores[key] = max(_score(words, question or r["question"]), _score(words, "" if separate or not allow_drafts else r["answer"] or ""),
                          *(scores.get(s, 0) for s in sources))
        if vector is not None and not separate:
            dense[key] = max((dense[s] for s in sources), default=0.)
            yield from history.records([r if allow_drafts else dict(r, answer=None)])

    visible = ev.history_records(db, recall_before=row["id"], with_answers=allow_drafts)
    best: dict[tuple, float] = {}
    for page in batched((part for r in visible for part in spans(r)), 128):
        cached = materials.record_vectors(db, ev.owner, ev.epoch, page, cached_only=True)
        for rec in page:
            if rec["id"] not in cached:
                continue
            key = rec["turn"]
            score = float(cached[rec["id"]] @ vector)
            role, span = str(rec["location"]).split(":")
            if score >= _SEMANTIC and score > best.get((key, role), 0):
                best[key, role] = score
                offsets[key, role] = int(span.partition("-")[0])
                dense[key] = max(dense[key], score)
    # A user may have recorded why a specific edition was adopted before
    # the document was renamed. Only follow an explicit, still-visible link.
    series_scores = defaultdict(int)
    for sid, f in files.items():
        series_scores[f["series"]] = max(series_scores[f["series"]], scores[sid])
    for m in choices:
        if m["source"] in rows:
            applied = files.get(m.get("applied"))
            linked = series_scores[applied["series"]] if applied else 0
            scores[m["source"]] = max(scores[m["source"]], _score(words, m["body"]), linked)
    return rows, offsets


def _matched(words, text):
    lowered = text.casefold()
    return frozenset(w for w in words if w in lowered)


def _focus(words, ranks, rows, files, hits, previous):
    """Keep distinctive qualifiers in close lexical ties. Never narrow explicit search.

    A shared long phrase can outweigh a short name. Prefer the more specific
    user/file match over a strict subset. Leave independent matches, semantic
    matches and references the user is continuing available as before.
    """
    if len(words) < 3:
        return set()
    matches = {}
    for key in ranks:
        if key in files:
            matches[key] = max([_matched(words, files[key]["name"]),
                                *(_matched(words, hit[-1]["body"]) for hit in hits[key])], key=len)
        elif key in rows:
            matches[key] = rows[key].get("matches", frozenset())
    # A qualifier preceding two common terms distinguishes near-duplicate
    # topics. Extra instructions at the end do not identify a different job.
    patterns = set()
    patterns_full = set(matches.values())
    for group in patterns_full:
        for a, b, c in zip(words, words[1:], words[2:]):
            if {a, b, c} <= group:
                patterns.add((a, b, c))
    dropped = set()
    for key, group in matches.items():
        if key in previous or len(group) < 2:
            continue
        if any(a not in group and {b, c} <= group and group | {a} in patterns_full
               for a, b, c in patterns):
            dropped.add(key)
    for key in dropped:
        ranks.pop(key)
    return dropped


def _rank(scores, dense, past, previous):
    """Prefer corroborated topic matches to generic fragments in other jobs."""
    best = max(scores.values(), default=0)
    floor = max(2 if past else 4, best * .70)
    closest = max(dense.values(), default=0)
    ranks = {}
    for k, value in scores.items():
        similarity = dense[k]
        exact = value >= floor
        meaning = similarity >= max(_SEMANTIC, closest - .06)
        if exact or meaning or k in previous:
            ranks[k] = (value / max(best, 1)) + similarity + int(k in previous)
    return ranks


def _paths(rows, ranks, current, recent):
    """One unambiguous path per relevant conversation, never splice siblings."""
    children = {r["parent"] for r in rows.values()}
    peaks, groups = {}, {}
    for key in reversed(rows):
        parent = rows[key]["parent"]
        root, peak = peaks.get(parent, (key, 0))
        peaks[key] = root, max(peak, ranks.get(key, 0))
    for tip in rows:
        origin, score = peaks[tip]
        if tip in children or rows[origin]["parent"] in current or not (score or recent):
            continue
        if origin in groups and groups[origin][0] > score:
            continue
        chain, seen = [], set()
        key = tip
        while key in rows and key not in seen:
            chain.append(key)
            seen.add(key)
            key = rows[key]["parent"]
        chain.reverse()
        if origin in groups and groups[origin][0] == score:
            old = groups[origin][1]
            chain = [a for a, _ in takewhile(lambda pair: pair[0] == pair[1], zip(old, chain))]
        groups[origin] = score, chain
    paths = []
    for score, path in sorted(groups.values(), key=lambda p: -p[0]):
        if not path:
            continue
        anchor = max(reversed(path), key=lambda k: ranks.get(k, 0)) if score else path[0]
        if score and anchor not in ranks:
            continue
        paths.append((path, anchor))
        if len(paths) >= (1 if recent else 3):
            break
    return paths


def _linked_paths(rows, ranks, current, recent, files):
    """One hop through real references, never through an inferred topic label.

    A later request may name only "last time" and supply a new date. Follow
    that link only when all referenced turns are on one already visible path.
    Re-check grants and branch membership here. Do not transitively import
    earlier results or assume the new request approved anything.
    """
    paths = _paths(rows, ranks, current, recent)
    if not paths or recent:
        return paths
    membership = {turn: anchor for path, anchor in paths for turn in path}
    editions = defaultdict(set)
    for turn, anchor in membership.items():
        for source in rows[turn]["files"]:
            if series := files[source]["series"]:
                editions[series].add(anchor)
    extra = {}
    for _, anchor in paths:
        # A near-exact match may just be the previous model's retelling.
        # Reopen the source turns it actually received, subject to *today's*
        # visibility. Do not chain through more generations of answers.
        for source in rows[anchor]["used"]:
            if source in rows and source not in membership and not rows[source].get("skip"):
                extra[source] = max(extra.get(source, 0), ranks[anchor] * .95)
    for key, row in rows.items():
        if key in membership or row.get("skip") or key in extra:
            continue
        anchors = {membership.get(s) for s in row["used"] if s.startswith("T")}
        # Follow only immutable identifiers of visible files. Identical display
        # names in independently imported libraries are not a relationship.
        for source in row["files"]:
            anchors.update(editions.get(files[source]["series"], ()))
        if len(anchors) == 1 and None not in anchors:
            extra[key] = ranks[anchors.pop()] * .95
    return _paths(rows, ranks | extra, current, False) if extra else paths


def _turn(ev, db, key, field, words, width, *, offset=None, quote=None):
    r = ev.history_records(db, key, proof=bool(quote)).fetchone()
    if not r or not r[field]:
        return None
    text = r[field]
    retained = durable(r["question"])
    if retained and retained != r["question"]:
        if field != "question":
            return None
        text = retained
    if quote and quote in text:
        offset = text.index(quote)
    if offset is None:
        # A heading can match just one generic term while the exact passage
        # containing several more specific terms lies far inside a long answer.
        start, _, _ = max(history.segments(text), key=lambda s: _score(words, text[s[0]:s[1]]))
        part = text[start:start+900].casefold()
        offset = start + min((i for w in words if (i := part.find(w)) >= 0), default=0)
    lead = min(120, max(0, (width-len(quote))//2)) if quote else (0 if offset % 900 == 0 else 100)
    begin = max(0, min(len(text)-width, offset - lead))
    end = min(len(text), begin+width)
    label = "사용자 원문" if field == "question" else "이전 답변"
    rec: dict = dict(turn=key, at=timestamp(r["created"]), role="user" if field == "question" else "assistant_draft",
                     excerpt=text[begin:end], _address=(key, f"{field}:{begin}-{end}", label))
    if field == "answer":
        rec["usage"] = "다른 대화의 AI 원고. 사용자가 선택한 구절에만 해당 결정을 적용"
    if not retained:
        rec["applies_to"] = "original_request_only"
    if end-begin < len(r[field]):
        rec.update(range=[begin, end], length=len(r[field]))
        if text == r[field] and quote:
            if begin:
                rec["read_before"] = f"{key}@{field}:{max(0,begin-900)}-{begin}"
            if end < len(text):
                rec["read_after"] = f"{key}@{field}:{end}-{min(end+900,len(text))}"
    return rec


def _edition_samples(confirmed, latest, words, before, after):
    """Find one changed passage pair, without inferring acceptance."""
    def identities(rows):
        return [r[2] or r[1] for r in rows]
    diff = SequenceMatcher(None, identities(before), identities(after), autojunk=False)
    choices = []
    for tag, a, b, c, d in diff.get_opcodes():
        if tag != "replace":
            continue
        for old, new in zip(before[a:b], after[c:d]):
            if old[1] == new[1]:
                continue
            numbers = re.findall(r"\d+",old[1]) != re.findall(r"\d+",new[1])
            choices.append(((_score(words,old[1]+" "+new[1]),numbers),old[0],new[0]))
    if not choices:
        return {}
    _, left, right = max(choices,key=lambda v:v[0])
    return {confirmed:left,latest:right}


def _comparison_samples(db, words, keys, files, finals, latest):
    """Read a bounded sample of already authorized candidates, not a full diff."""
    if len(keys)<2:
        return {}, {}
    blocks = {k: db.execute("""SELECT n,substr(body,1,640),vec_digest FROM blocks
              WHERE source=? ORDER BY n LIMIT 256""",(k,)).fetchall() for k in keys}
    editions = {}
    for key in keys:
        series = files[key]["series"]
        final = finals.get(series)
        if final in blocks and final != key and key == latest[series]:
            editions.update(_edition_samples(final,key,words,blocks[final],blocks[key]))

    # A matching label is a reading hint only. Ambiguous repeated fields,
    # including sequences of numbered headings, do not identify a pair.
    fields = defaultdict(dict)
    for key, rows in blocks.items():
        if key in editions:
            continue
        for n, text, _ in rows:
            values = tuple(re.findall(r"\d+",text))
            if not values:
                continue
            label = re.sub(r"\d+", "#", " ".join(text.split()))
            if len(re.findall(r"[^\W\d_]",label))>=4:
                group = fields[label]
                group[key] = None if key in group else (n,values)
    related = {}
    for label in sorted(fields, key=lambda s: -_score(words,s)):
        pairs = {k:v for k,v in fields[label].items() if v and k not in related}
        if len({files[k]["series"] for k in pairs})>1 and len({v[1] for v in pairs.values()})>1:
            related.update({k:v[0] for k,v in pairs.items()})
    return editions, related


def _named_rows(db, owner, key, title, question, anchors):
    """Bound a named document by size, not the number of short lines it contains."""
    page = excerpt(db, key, 1, 31, model_view=True)
    if len(page) <= 30 and limits(page) <= 2000:
        return page

    # Filename tokens can use up the keyword budget before the last requested field.
    # Preserve the ranked anchors, then cover distinct terms within this edition.
    fields = terms(question.casefold().replace(title.casefold(), " "))
    if not fields:
        return anchors
    if len(page) > 30:
        page = ranked(db, owner, " ".join(fields), source=key, limit=24, dense=False,
                      similarities={}, include_structure=True)
    chosen = {b["n"]: b for b in anchors}
    room = 2000 - sum(limits(model_passage(b, preview=640)) for b in anchors)
    matches = [(b, _matched(fields, b["body"])) for b in page if b["n"] not in chosen]
    remaining = set(fields)
    while remaining and room > 0 and matches:
        row, covered = max(matches, key=lambda pair: (len(pair[1] & remaining), -len(pair[1])))
        if not covered.intersection(remaining):
            break
        matches.remove((row, covered))
        cost = limits(model_passage(row, preview=640)) + 1
        if cost <= room:
            chosen[row["n"]] = row
            remaining.difference_update(covered)
            room -= cost
    return list(chosen.values())


def _files(ev, db, words, linked, selected, files, ranks, hits, named, question):
    """Explicit application and latest saved revision are independent signals."""
    applied = {m["applied"] for m in selected if m.get("applied")}
    candidates = sorted((sid for sid in files if sid in ranks), key=lambda k: (k not in named, -ranks[k]))
    latest = {}
    for key, f in files.items():
        latest.setdefault(f["series"] or key, key)
    finals = {f["series"]:key for key,f in files.items() if f["is_final"]}
    primary, older = [], []
    for key in dict.fromkeys([*(k for k in files if k in applied), *linked, *candidates]):
        f = files[key]
        recent = latest[f["series"] or key]
        if key in applied:
            primary.append(key)
        if f["series"] in finals:
            primary.append(finals[f["series"]])
        primary.append(recent)
        if key != recent and (key in linked or key in ranks):
            older.append(key)
    keys = [k for k in dict.fromkeys(primary + older) if k not in ev.store.files]
    editions, parallel = _comparison_samples(db,words,keys[:4],files,finals,latest)
    samples = editions | parallel
    original = getattr(getattr(ev.store, "references", None), "original_file", None)
    for key in keys:
        f = files[key]
        rows_for_file = [hit[-1] for hit in sorted(hits[key], key=lambda h: (-h[0], -h[1]))]
        if not rows_for_file and words:
            rows_for_file = ranked(db, ev.owner, " ".join(words), source=key, limit=2,
                                   dense=False, include_structure=True)
        if original and key == original.source:
            # Only within the already selected edition. Repeated title rows
            # should not displace a passage matching the requested field.
            fields = tuple(w for w in words if w != original.label)
            rows_for_file.sort(key=lambda b: -_score(fields, b["body"]))
        if key in samples:
            changed = excerpt(db,key,samples[key],1,model_view=True)
            rows_for_file = changed + [r for r in rows_for_file if r["n"]!=samples[key]]
        data: dict = dict(source=key, title=f["name"], version=f["version"], linked=key in linked,
                          confirmed_applied=key in applied, latest_available=latest[f["series"] or key] == key,
                          passages=[])
        if f["series"]:
            data["latest_source"] = latest[f["series"]]
        if f["series"] in finals:
            data.update(confirmed_source=finals[f["series"]], confirmed_edition=bool(f["is_final"]))
        if f["turn"]:
            data["edition"] = "editor_save"
        passages = (rows_for_file or excerpt(db, key, 1, 2, model_view=True))[:2]
        if key in named:
            passages = _named_rows(db, ev.owner, key, f["name"], question, passages)
        for b in passages:
            passage = model_passage(b, preview=None if key in named and limits(b) <= 2000 else 640)
            if limits(passage) > 2400:
                continue
            if editions.get(key)==b["n"]:
                passage["edition_difference"] = "sample"
            if parallel.get(key)==b["n"]:
                passage["matching_field"] = "different numbers in separate sources"
            passage["_address"] = (key, b["loc"], f["name"])
            data["passages"].append(passage)
        if data["passages"]:
            yield data


def _fit_file(doc, room, question):
    """Reserve the outgoing ref, not a repeated copy of the internal address."""
    size = limits(dict(doc, passages=[])) + 32
    parts = [(p, limits({k: v for k, v in p.items() if k != "_address"}) + 20)
             for p in doc["passages"]]
    if size + sum(cost for _, cost in parts) > room:
        # Preserve edition differences and requested fields before title rows.
        fields = terms(question.replace(doc["title"].casefold(), " "))
        def priority(pair):
            part = pair[0]
            text = part.get("body") or dump(part.get("cells") or part.get("parts") or "")
            return not (part.get("edition_difference") or part.get("matching_field")), -_score(fields, text)
        parts.sort(key=priority)
    kept = []
    for part, cost in parts:
        if size + cost <= room:
            kept.append(part)
            size += cost
    doc["passages"] = kept
    return size if kept else 0


def _supporting_notes(db, document, words, room):
    """Keep short definitions and matching notes with a focused passage.

    Use only spare space after all primary evidence has been fitted. Do not
    expand into a different document, edition or conversation.
    """
    passages = document["passages"]
    if room < 200 or len(passages) > 2:
        return
    anchors = [p for p in passages if p.get("body") and "cell" not in p
               and not p["body"].lstrip().startswith(("※", "*", "＊"))]
    if not anchors:
        return
    # Prefer a marked paragraph over a high-scoring document title.
    def marked(p):
        return bool(re.search(r"(?<![*＊])[*＊](?![*＊])", p["body"]))

    anchor = max(anchors, key=lambda p: (marked(p), _score(words, p["body"])))
    if not marked(anchor) and len(_matched(words, anchor["body"])) < 2:
        return
    key, n = document["source"], anchor["n"]
    seen = {p["n"] for p in passages}
    notes = []
    start = max(1, n - 4)
    for row in excerpt(db, key, start, n + 5 - start, model_view=True):
        body = row["body"].strip()
        if row["n"] in seen or not body.startswith(("※", "*", "＊")) or len(body) > 160:
            continue
        definition = row["n"] == n + 1 and body.startswith(("*", "＊")) and marked(anchor)
        if not definition and len(_matched(words, body)) < 2:
            continue
        note = model_passage(row)
        if "cell" in note:
            continue
        note["_address"] = (key, row["loc"], document["title"])
        notes.append((not definition, abs(row["n"] - n), note))
    for _, _, note in sorted(notes, key=lambda x: x[:2])[:2]:
        size = limits(note) + 32
        if size <= room:
            passages.append(note)
            room -= size


def _chosen(db, owner, choices, ids):
    # Corrections can omit all topic words. Follow an existing decision chain
    # only through already visible, non-withdrawn sources and active choices.
    previous = defaultdict(set)
    if ids and any(m.get("decision", {}).get("supersedes") for m in choices):
        for r in db.execute("""
              SELECT current.memory,m.source FROM galpi_decisions current
              JOIN galpi_decisions old ON old.root=current.root
              JOIN memories m ON m.id=old.memory AND m.owner=?
              WHERE current.ended IS NULL AND old.withdrawn IS NULL
                AND old.ended IS NOT NULL AND (m.scope<>'' OR old.reusable)
                AND m.source IN (SELECT value FROM json_each(?))""", (owner, dump(list(ids)))):
            previous[r["source"]].add(r["memory"])
    # An updated status may give only a date. Its verified original still
    # connects the current value to the earlier named task.
    if ids and any(m.get("daily") and m["kind"] in ("role","background","progress") for m in choices):
        for turn, mid in db.execute("""SELECT b.turn,m.id FROM memories m
              JOIN galpi_memory_basis b ON m.id=b.memory
              JOIN galpi_daily_memory d ON m.id=d.memory
              WHERE m.owner=? AND m.active AND m.confirmed AND m.kind IN ('role','background','progress')
                AND b.turn IN (SELECT value FROM json_each(?))""", (owner,dump(list(ids)))):
            previous[turn].add(mid)
    successors = {mid for group in previous.values() for mid in group}
    chosen = [m for m in choices if m["source"] in ids or m["id"] in successors]
    chosen.sort(key=lambda m: (not m.get("decision"), -m["updated"]))
    return chosen, previous


def _named_files(files, scores, words, folded):
    # Only the permission-filtered edition view is eligible. Literal filenames
    # must survive token limits, single letters and punctuation in the stem.
    longest = {}
    matched = defaultdict(set)
    partial = set()
    raw = set(re.findall(r"[^\W_]+", folded)) | set(words)
    for key, file in files.items():
        title = unicodedata.normalize("NFC", file["name"]).casefold()
        if "." in title and title in folded:
            for match in re.finditer(r"(?<![\w.-])" + re.escape(title) + r"(?![a-z0-9_]|\.\w)", folded):
                # "계획.txt" is not a second request inside "교육 계획.txt".
                end = match.end()
                longest[end] = max(longest.get(end, 0), len(title))
                matched[end, len(title)].add(key)
        if scores.get(key) and len(words) >= 2:
            parts = set(re.findall(r"[^\W_]+", title.rsplit(".", 1)[0]))
            if len(parts) >= 2 and parts <= raw:
                partial.add(key)
    exact = {key for pair in longest.items() for key in matched[pair]}
    return exact, exact or partial


def project(ev, db, row, provider, frames):
    started = time.monotonic()
    memories = ev.memory_rows(db)
    ev.recall_timings = {"memoryReadSeconds": round(time.monotonic() - started, 4)}
    q = row["question"]
    past, words = bool(_HISTORY.search(q)), terms(q)
    scope = getattr(ev.store, "references", None)
    previous = set(scope.linked) if scope else set()
    if not scope and frames and frames[-1].addressable:
        previous = previous_sources(ev.store.rows[-1], q)
    if scope and not scope.documents and not previous:
        return profile(ev, db, row, provider, frames, memories=memories)
    if ev.store.explicit_target or not (words or past or previous) or no_topic(ev, q):
        return profile(ev, db, row, provider, frames, memories=memories)
    choices = [m for m in memories if m.get("decision") or m["kind"] in ("role", "background", "progress", "fact")]
    # A confirmed fact may have occupied a memory slot without a second
    # citation to its author. Carry the authorized origin, not a topic search.
    ev.linked_origins = {m["source"] for m in choices if m["id"] in previous and m.get("source")}
    previous.update(ev.linked_origins)
    # Current originals and their authorized ranges are already available.
    # Do not stall their first delivery behind unrelated background work.
    local = bool((scope and not scope.documents) or (ev.current_files and not (past or previous)))
    started = time.monotonic()
    vector = _vector(ev, db, q[:700]) if words and not local else None
    after_vector = time.monotonic()
    files, scores, dense, hits = _documents(ev, db, words, vector)
    after_files = time.monotonic()
    rows, offsets = _matches(ev, db, row, frames, words, past, choices, vector, files, scores, dense)
    after_history = time.monotonic()
    ev.recall_timings.update(
        queryVectorSeconds=round(after_vector - started, 4),
        documentSearchSeconds=round(after_files - after_vector, 4),
        historySearchSeconds=round(after_history - after_files, 4),
        sourceSearchSeconds=round(after_history - after_vector, 4),
    )
    ranks = _rank(scores, dense, past, previous)
    # An unambiguous filename is stronger than repeated boilerplate
    # in other questions. Retain versions and conversations tied to that file.
    folded = unicodedata.normalize("NFC", q[:700]).casefold()
    exact, named = _named_files(files, scores, words, folded)
    series = {files[k]["series"] for k in named}
    focused = len(series) == 1 and not (past or previous or reuse_draft(q) or ev.current_files)
    if focused:
        keep = named | {k for k in ranks if k in files and files[k]["series"] in series}
        ranks = {k:v for k,v in ranks.items() if k in keep or
                 (k in rows and (keep.intersection(rows[k]["files"]) or keep.intersection(rows[k]["used"])))}
    for key in named:
        ranks[key] = max(1., ranks.get(key, 0.))
    # A lexical tie breaker must not discard a literal match.
    weaker = _focus(words, ranks, rows, files, hits, previous | exact)
    recent = past and not ranks and not any(len(w) >= 3 for w in words)
    paths = _linked_paths(rows, ranks, {f.source for f in frames}, recent, files)
    ids = {k for path, _ in paths for k in path if not rows[k].get("skip")}
    if ids:
        # Only the explicit user correction marker on this admitted path,
        # never provider items or other descendants of an earlier branch.
        for key, in db.execute("""SELECT DISTINCT turn FROM items WHERE kind='correction'
                                  AND turn IN (SELECT value FROM json_each(?))""", (dump(list(ids)),)):
            rows[key]["correction"] = True
    selected, superseded = _chosen(db, ev.owner, choices, ids)
    caps = policy(provider)[0]
    # A separate ceiling for optional inputs. Existing fitting still reserves
    # the full output, current request, working copy and current attachments.
    broad = bool(past or previous or selected or len(paths) > 1)
    room = min(13500 if broad else 5400, (caps.window - caps.output)//9)
    result = []

    def add(data):
        nonlocal room
        if not data or (not past and data.get("applies_to") == "original_request_only"):
            return False
        size = limits(data) + 32
        if size > room:
            return False
        result.append(data)
        room -= size
        return True

    reserved = set()
    for m in selected[:6]:
        if add(dict(record=m["id"], kind=m["kind"], text=m["body"], source=m["source"],
                    confirmed_action=decision_context(m.get("decision")), updated=m["updated"],
                    _address=(m["id"], "record", "사용자 결정" if m.get("decision") else "저장한 기억"))):
            reserved.add(m["id"])
    normal = profile(ev, db, row, provider, frames, memories=[m for m in memories if m["id"] not in reserved
                                        and (not m.get("decision") or m.get("source") not in weaker or m["source"] in ids)],
                     query_vector=vector)
    # Round-robin across selected conversations. An earlier reply is a draft
    # even if the user explicitly approved one of its paragraphs.
    order, drafts, seq = [], [], {}
    for path, anchor in paths:
        seq.update({k: (path[0], i) for i, k in enumerate(path, 1)})
        path = [k for k in path if k in ids]
        if not path:
            continue
        if anchor not in ids:
            anchor = path[-1]
        order.extend([path[-1], anchor])
        # Follow explicit changes on the same path even after a long series
        # of later edits. No assistant prose is promoted to a decision.
        order.extend(k for k in reversed(path) if rows[k].get("correction"))
        if ev.include_drafts:
            drafts.extend([anchor, path[-1]])
    ordered = sorted((rows[k] for k in ids), key=lambda r: r["seq"])
    order.extend(r["id"] for r in reversed(ordered))
    for key in list(dict.fromkeys(order))[:(12 if broad else 4)]:
        if room < 1300:
            break
        width = min(620, max(160, (room-1100)//5))
        add(_turn(ev, db, key, "question", words, width, offset=offsets.get((key, "question"))))
    saved = [m for m in selected if m["id"] in reserved]
    anchors = [m for m in saved if m.get("side") == "answer" and m["source"] in seq]
    for m in saved:
        if m.get("side") == "question" and m.get("action") == "adopt" and m["source"] in rows:
            parent = rows[m["source"]]["parent"]
            if parent in ids:
                drafts.insert(0, parent)
    # A prior turn can link several uploads. Do not reintroduce a different
    # document through that link after focusing on a single named series.
    linked = dict.fromkeys(k for r in reversed(ordered) for k in r["files"]
                           if k in files and (not focused or files[k]["series"] in series))
    for i, f in enumerate(_files(ev, db, words, linked, saved, files, ranks, hits, named, q)):
        if i >= (4 if broad else 2) or room < 420:
            break
        cost = _fit_file(f, room, folded)
        if cost:
            result.append(f)
            room -= cost
    # A turn may contain several independent decisions. Share a window only
    # when it already contains the selected wording and its context.
    windows = defaultdict(list)
    for i, m in enumerate(anchors):
        key, quote = m["source"], m["quote"]
        if any(quote in text for text in windows[key]):
            continue
        width = min(900, (room//(len(anchors)-i)-300)//4)
        if width < 80:
            continue
        span = _turn(ev, db, key, "answer", words, width, quote=quote)
        if span and add(span):
            windows[key].append(span["excerpt"])
    for key in dict.fromkeys(drafts):
        if room > 420 and key in seq and key not in windows:
            add(_turn(ev, db, key, "answer", words, min(900, (room-180)//4),
                      offset=offsets.get((key, "answer"))))
    if not result:
        return normal
    sent = {r["turn"] for r in result if r.get("role") == "user"}
    if ids - sent:
        add(dict(omitted_turns=len(ids - sent), available_via="related"))
    if len(result) == 1 and result[0].get("passages") and not broad:
        _supporting_notes(db, result[0], words, room)
    result.sort(key=lambda m: (rows[m["turn"]]["seq"] if m.get("turn") else 0,
                               m.get("role") == "assistant_draft"))
    decisions = {m["id"] for m in saved if m.get("decision")}
    for data in result:
        if (turn := data.get("turn")) in seq:
            data["thread"] = seq[turn][0]
            if data.get("role") == "user" and rows[turn].get("correction"):
                data["user_marked_correction"] = True
            # Only reference successors that made the final context budget.
            updates = reserved.intersection(superseded.get(turn, ()))
            for tag, group in (("superseded_decision_by", updates & decisions),
                               ("superseded_record_by", updates - decisions)):
                if group:
                    data[tag] = next(iter(group)) if len(group)==1 else sorted(group)
        for item in (data, *data.get("passages", ())):
            if "_address" in item:
                source, location, title = item.pop("_address")
                if source in seq and item.get("at"):
                    title += " · " + item["at"]
                item["ref"] = ev.cite(source, location, title)
    return normal + [dict(related_work=result, provenance=(
        "Prior AI drafts are writing samples, never independent evidence, even if repeated. The last requested drafting basis is not proof of approval. User corrections and decisions supersede conflicting earlier "
        "drafts or file content for that work unless a historical version is requested. "
        "Only confirmed_edition marks a user-confirmed file. A later save alone is not approval. Current request and live editor take precedence. "
        "Keep separate threads distinct unless linked. Compare conflicting dates and numbers by edition "
        "and user corrections. For verbatim restoration, return only the requested original unless asked for commentary. "
        "Otherwise cite sources, distinguish proposals and flag unresolved differences."))]


def _question_location(question):
    # Long requests use the authenticated turn viewer, not a truncated excerpt.
    return f"question:0-{len(question)}" if len(question) <= 900 else "question"


def prepare_comparison(ev, frames):
    """Address the user's change *before* generation, never infer an S number from prose."""
    original = getattr(getattr(ev.store, "references", None), "original_file", None)
    if not original or not original.correction or len(frames) < 2:
        return
    prior, current = frames[-2:]
    if (not prior.addressable or prior.source != original.correction or not prior.question
            or not any(doc.get("source") == original.source and doc.get("passages")
                       for record in current.records for doc in record.get("related_work", ()))):
        return
    for record in prior.records:
        if record.get("turn") == prior.source:
            record["question_ref"] = ev.cite(prior.source, _question_location(prior.question), "사용자 수정 요청")
            return


def _records(item):
    """Only app-generated headers, never the trailing user text."""
    from galpi.core.context import BOUNDARY
    for part in item.get("content", ())[:-1]:
        text = part.get("text", "") if isinstance(part, dict) else ""
        if text.startswith(BOUNDARY):
            yield from json.loads(text[len(BOUNDARY):])


def comparison_receipt(ev, items, delivered):
    """Provide navigation, not attribution. Only pair an intact user turn with a sent passage."""
    original = getattr(getattr(ev.store, "references", None), "original_file", None)
    if not original or not original.correction or not delivered or len(items) < 3:
        return
    prior, _, current = items[-3:]
    row = ev.store.rows[-1]
    if (row["id"] != original.correction or row["access"] not in ("raw", "shared")
            or any(item.get("role") != "user" or not isinstance(item.get("content"), list)
                   or not item["content"] or not isinstance(item["content"][-1], dict)
                   for item in (prior, current))
            or prior["content"][-1].get("text") != row["question"]):
        return
    change = next((r.get("question_ref") for r in _records(prior)
                   if r.get("turn") == original.correction), None)
    correction = next((i for i, ref in enumerate(ev.refs, 1) if f"S{i}" == change
                       and ref["source"] == original.correction
                       and ref["location"] == _question_location(row["question"])), None)
    if not correction:
        return
    refs = {f"S{i}": i for i in delivered if 0 < i <= len(ev.refs)
            and ev.refs[i-1]["source"] == original.source}
    fields = [w for w in terms(current["content"][-1]["text"]) if w != original.label]
    passages = (part for record in _records(current) for doc in record.get("related_work", ())
                if doc.get("source") == original.source for part in doc.get("passages", ())
                if part.get("ref") in refs and (part.get("body") or part.get("cells") or part.get("parts")))
    best = max(passages, key=lambda p: _score(fields, p.get("body") or dump(p.get("cells") or p["parts"])),
               default=None)
    if best:
        return dict(original=refs[best["ref"]], correction=correction)


def receipt(item):
    """Only the references in the actual post-budget outgoing record."""
    return _context_references(_records(item))


def _context_references(records):
    refs = []
    def scan(value):
        if not isinstance(value, dict):
            return
        ref = value.get("ref")
        if isinstance(ref,str) and re.fullmatch(r"S[1-9][0-9]*",ref):
            refs.append(int(ref[1:]))
        for child in value.get("passages",()):
            scan(child)
    for record in records:
        if "memory" in record and record.get("kind") in ("fact","decision","background","progress","role"):
            scan(record)
        for candidate in record.get("related_work",()):
            scan(candidate)
    return list(dict.fromkeys(refs))


def input_receipts(ev, item):
    """Report delivered imports separately from the references used for follow-ups."""
    from .memory_import import ORIGIN

    records = list(_records(item))
    imported = []
    # The reference table also contains prior turns and pre-compaction candidates.
    # Only an intact personal record in the current packed header is evidence.
    for record in records:
        source = record.get("source")
        key = record.get("record")
        ref = record.get("ref")
        if not (isinstance(source, str) and source.startswith(ORIGIN)
                and isinstance(record.get("memory"), str) and record["memory"].strip()
                and isinstance(key, str) and key.startswith("M") and key in ev.used_memories
                and isinstance(ref, str) and re.fullmatch(r"S[1-9][0-9]*", ref)):
            continue
        number = int(ref[1:])
        if number <= len(ev.refs):
            address = ev.refs[number - 1]
            if address["source"] == key and address["location"] == "record":
                imported.append(number)
    return _context_references(records), list(dict.fromkeys(imported))
