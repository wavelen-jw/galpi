"""Local retrieval over the authorized writing menu. Never cache grants or text."""
from contextlib import nullcontext

import numpy as np

from galpi.backend import embeddings, materials

# Candidate floor, not a decision to use the skill. Short Korean skill
# descriptions have lower scores than passages in account history.
MIN_SCORE = 0.12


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
        vectors = _vectors(index, methods.values())
        return vector, {k: float(v @ vector) for k, v in vectors.items()}
    except embeddings.EmbeddingError:
        return None, {}


def passages(db, assets, vector):
    """Use only the plain-text half of existing document vectors, never a filename."""
    ranked, missing = {}, []
    contract = materials.contract()
    for i, asset in enumerate(assets):
        best = (MIN_SCORE, None)
        # The Postgres client buffers result sets. Read only the body
        # vectors, a page at a time, even for a large reference manual.
        last = -1
        while asset["source"]:
            page = db.execute("""SELECT n,substr(vec,?) FROM blocks
                    WHERE source=? AND n>? AND vec_contract=? AND length(vec)=?
                    ORDER BY n LIMIT 128""", (4 * contract.dim + 1, asset["source"],
                                              last, contract.key, 8 * contract.dim)).fetchall()
            for n, blob in page:
                score = float(np.frombuffer(blob, "<f4") @ vector)
                if np.isfinite(score) and score > best[0]:
                    best = score, n
            if len(page) < 128:
                break
            last = page[-1][0]
        ranked[asset["id"]] = best
        # Immutable shared copies contain text only. A newly uploaded file
        # can also be waiting for the normal document indexer.
        share = (6 - len(missing)) // (len(assets) - i)
        for n, text in db.execute("""SELECT n,body FROM blocks WHERE source=?
                AND (vec IS NULL OR vec_contract IS NULL OR vec_contract<>? OR length(vec)<>?)
                UNION ALL SELECT n,body FROM galpi_skill_passages WHERE material=?
                ORDER BY n LIMIT ?""", (asset["source"], contract.key, 8 * contract.dim,
                                        asset["material"], share)):
            missing.append((asset["id"], n, text))
    return ranked, missing


def complete(store, ranked, missing, vector):
    if missing:
        index = getattr(store, "history_index", None)
        try:
            with index.foreground(None) if index else nullcontext():
                embedded = materials.embed([text for _, _, text in missing], "passage")
            for (asset, n, _), passage in zip(missing, embedded, strict=True):
                if passage is not None and (score := float(passage @ vector)) > ranked[asset][0]:
                    ranked[asset] = score, n
        except embeddings.EmbeddingError:
            pass
    return {asset: n for asset, (_, n) in ranked.items() if n is not None}
