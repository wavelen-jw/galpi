"""Local retrieval over the authorized writing menu. Never cache grants or text."""
from contextlib import nullcontext
from hashlib import sha256

import numpy as np

from galpi.backend import embeddings, materials

# Candidate floor, not a decision to use the skill. Short Korean skill
# descriptions have lower scores than passages in account history.
MIN_SCORE = 0.12
# One bounded foreground batch across all knowledge files. Cover even the
# last attachment when none of them has a usable document index yet.
PENDING_LIMIT = 16
EXCERPT = 440


def _enabled(index):
    return (embeddings.local_backend.get() is not None and materials.contract().dim
            and not (index and index.cold_encoder))


def _vectors(index, items):
    # The only cached values are model vectors for an exact, immutable
    # edition. Every lookup starts with the caller's current authorized IDs.
    cache = getattr(getattr(index, "query_vectors", None), "skill_vectors", {})
    contract = materials.contract().key
    with index.foreground(None) if index else nullcontext(), embeddings.query_slot():
        found, missing = {}, {}
        for item in items:
            key = contract, item["key"], item["sha256"]
            if key in cache:
                found[item["key"]] = cache[key]
            elif len(missing) < 24:
                missing[key] = item["title"] + " " + item["description"]
        if missing:
            vectors = materials.embed(list(missing.values()), "passage")
            for key, vector in zip(missing, vectors, strict=True):
                if vector is not None:
                    if len(cache) >= 1024:
                        cache.pop(next(iter(cache)))
                    cache[key] = found[key[1]] = vector
        return found


def prime(store, item):
    """Warm the per-index cache after the skill transaction has committed."""
    index = getattr(store, "history_index", None)
    try:
        if getattr(index, "query_vectors", None) and _enabled(index):
            _vectors(index, [item])
    except embeddings.EmbeddingError:
        pass  # Saving is independent of encoder availability.


def score(ev, methods, query):
    from ..personal import no_topic
    index = getattr(ev.store, "history_index", None)
    try:
        if no_topic(ev, query) or not _enabled(index):
            return None, {}
        # The normal account recall may already have encoded this question.
        q = query[:700]
        key = materials.contract().key, q
        vector = ev.query_cache.get(key)
        if vector is None:
            cache = getattr(index, "query_vectors", None)
            if cache is not None:
                vector = cache.get(ev.scope, q, getattr(ev, "recall_timings", {}), index)
            else:
                with index.foreground(None) if index else nullcontext():
                    vector = materials.embed([q], "query")[0]
            if vector is None:
                return None, {}
            ev.query_cache[key] = vector
        vectors = _vectors(index, methods.values()) if methods else {}
        return vector, {k: float(v @ vector) for k, v in vectors.items()}
    except embeddings.EmbeddingError:
        return None, {}


def _spread(windows, share):
    if len(windows) <= share:
        return windows
    def choose(indices, count):
        if count == 1:
            return indices[-1:]
        return [indices[i * (len(indices) - 1) // (count - 1)] for i in range(count)]

    # A short footer must not displace the end of a long paragraph. Cover
    # separate blocks first, then spend remaining slots on their interiors.
    ends = {}
    for i, (position, _) in enumerate(windows):
        ends[position[0] if isinstance(position, tuple) else position] = i
    if len(ends) >= share:
        return [windows[i] for i in choose(list(ends.values()), share)]
    keep = set(ends.values())
    rest = [i for i in range(len(windows)) if i not in keep]
    count = share - len(keep)
    keep.update(rest[:1] if count == 1 else choose(rest, count))
    return [windows[i] for i in sorted(keep)]


def _sample(db, asset, contract, focus):
    # Duplicate headers/rows must not take every slot in a long document.
    # Number the distinct texts in source order, then interpolate positions
    # including both ends. Return only those bodies to the app (also on PG).
    intervals = PENDING_LIMIT - 1
    rows = db.execute("""WITH pending AS (
            SELECT n,body FROM blocks WHERE source=?
            AND (vec IS NULL OR vec_contract IS NULL OR vec_contract<>? OR length(vec)<>?
                 OR (length(body)>? AND (?<0 OR n=?)))
            UNION ALL SELECT n,body FROM galpi_skill_passages WHERE material=?),
        numbered AS (
            SELECT min(n) AS n,body,row_number() OVER (ORDER BY min(n))-1 AS pos,
                   count(*) OVER ()-1 AS last_pos FROM pending GROUP BY body)
        SELECT n,body FROM numbered WHERE last_pos<? OR pos=last_pos
            OR (pos * ?) % nullif(last_pos,0) < ?
        ORDER BY n""", (asset["source"], contract.key, 8 * contract.dim, EXCERPT, focus, focus, asset["material"],
                         PENDING_LIMIT, intervals, intervals))
    # A multi-page paragraph can occupy a single 10,000-character block.
    # Encode an excerpt we can actually deliver, not the prefix of that block.
    windows = []
    for n, body in rows:
        windows.append(((n, 0) if len(body) > EXCERPT else n, body[:EXCERPT]))
        for end in range(EXCERPT, len(body), EXCERPT):
            start = min(end, len(body) - EXCERPT)
            windows.append(((n, start), body[start:start+EXCERPT]))
    return _spread(windows, PENDING_LIMIT)


def passages(db, assets, vector):
    """Use only the plain-text half of existing document vectors, never a filename."""
    ranked, pending = {}, []
    contract = materials.contract()
    for asset in assets:
        best = (MIN_SCORE, None)
        # An indexed paragraph may exceed both the encoder's token limit
        # and the space we can show. Use that vector to pick a paragraph
        # for refinement, never as a score for its first 440 characters.
        focus = (MIN_SCORE, -1)
        # The Postgres client buffers result sets. Read only the body
        # vectors, a page at a time, even for a large reference manual.
        last = -1
        while asset["source"]:
            page = db.execute("""SELECT n,substr(vec,?),length(body) FROM blocks
                    WHERE source=? AND n>? AND vec_contract=? AND length(vec)=?
                    ORDER BY n LIMIT 128""", (4 * contract.dim + 1, asset["source"],
                                              last, contract.key, 8 * contract.dim)).fetchall()
            for n, blob, size in page:
                score = float(np.frombuffer(blob, "<f4") @ vector)
                if not np.isfinite(score):
                    continue
                if size > EXCERPT:
                    if score > focus[0]:
                        focus = score, n
                elif score > best[0]:
                    best = score, n
            if len(page) < 128:
                break
            last = page[-1][0]
        ranked[asset["id"]] = best
        # Immutable shared copies contain text only. A newly uploaded file
        # can also be waiting for the normal document indexer.
        # A truncated prefix may have missed the topic entirely. In that
        # case sample long paragraphs just like pending or copied ones.
        if windows := _sample(db, asset, contract, focus[1]):
            pending.append((asset["id"], windows))
    # Fill short files first. Indexed excerpts consume no foreground slots.
    missing = []
    pending.sort(key=lambda pair: len(pair[1]))
    for i, (key, windows) in enumerate(pending):
        share = (PENDING_LIMIT - len(missing)) // (len(pending) - i)
        missing.extend((key, n, text) for n, text in _spread(windows, share))
    return ranked, missing


def _windows(index, missing):
    # Re-read authorized blocks on every request. Only reuse the numeric
    # embedding of an identical fragment within the very same asset.
    cache = getattr(getattr(index, "query_vectors", None), "passage_vectors", {})
    contract = materials.contract().key
    keys = [(contract, asset, sha256(text.encode()).digest()) for asset, _, text in missing]
    with index.foreground(None) if index else nullcontext(), embeddings.query_slot():
        found = {k: cache[k] for k in keys if k in cache}
        needed = {k: row[2] for k, row in zip(keys, missing, strict=True) if k not in found}
        if needed:
            fresh = materials.embed(list(needed.values()), "passage")
            for key, vector in zip(needed, fresh, strict=True):
                if vector is not None:
                    if len(cache) >= 256:  # 2 MiB of float32 vectors for Nemotron.
                        cache.pop(next(iter(cache)))
                    found[key] = cache[key] = vector.copy()
        return [found.get(k) for k in keys]


def complete(store, ranked, missing, vector):
    if missing:
        try:
            encoded = _windows(getattr(store, "history_index", None), missing)
            for (asset, n, _), passage in zip(missing, encoded, strict=True):
                if passage is not None and (score := float(passage @ vector)) > ranked[asset][0]:
                    ranked[asset] = score, n
        except embeddings.EmbeddingError:
            pass
    return {asset: n for asset, (_, n) in ranked.items() if n is not None}
