"""Shared excerpt vectors. Always resolve document or skill access before retrieval."""
from itertools import islice

from fastapi import HTTPException

from galpi.backend import materials
from galpi.backend.store import digest, dump
from . import semantic


def cached(db, kind, item, keys, c):
    if not keys:
        return {}
    return dict(db.execute(
        """SELECT fingerprint,vec FROM galpi_skill_vectors WHERE kind=? AND item=?
            AND contract=? AND length(vec)=? AND fingerprint IN (SELECT value FROM json_each(?))""",
        (kind, item, c.key, 4*c.dim, dump(list(keys)))))


def _save(db, kind, item, c, vectors):
    if vectors:
        db.executemany("""INSERT INTO galpi_skill_vectors(kind,item,fingerprint,contract,vec)
            VALUES(?,?,?,?,?) ON CONFLICT(kind,item,fingerprint)
            DO UPDATE SET contract=excluded.contract,vec=excluded.vec""",
            [(kind, item, k, c.key, v) for k, v in vectors.items()])


def _snapshot(db, item, c):
    # Detached copies use the same bounded sample for every question.
    return semantic._sample(db, dict(material=item, source=None), c, -1)


def copy_vectors(db, source, material):
    """Reuse only vectors of exact visible excerpts, never filename vectors."""
    c = materials.contract()
    if not c.dim:
        return
    windows = _snapshot(db, material, c)
    keys = {digest(text.encode()): pos for pos, text in windows}
    found = cached(db, "source", source, keys, c)
    for key, pos in keys.items():
        if key in found or isinstance(pos, tuple):
            continue
        row = db.execute("""SELECT substr(vec,?) FROM blocks WHERE source=? AND n=?
            AND vec_digest=? AND vec_contract=? AND length(vec)=?""",
            (4*c.dim + 1, source, pos, key, c.key, 8*c.dim)).fetchone()
        if row:
            found[key] = row[0]
    if len(found) == len(keys):
        found[""] = None
    _save(db, "material", material, c, found)


def _eligible(db, owner, kind, item):
    if kind == "source":
        return db.execute("""SELECT u.epoch FROM users u JOIN sources s ON s.owner=u.id
            WHERE u.id=? AND s.id=? AND s.approved=1 AND s.status IN ('extracted','partial')""",
            (owner, item)).fetchone()
    return db.execute("""SELECT u.epoch FROM users u JOIN galpi_writing_skills p ON p.owner=u.id
        JOIN galpi_skill_assets a ON a.skill=p.id
        WHERE u.id=? AND a.material=? AND a.role='knowledge' LIMIT 1""", (owner, item)).fetchone()


def ready(db, kind, item, c):
    # The empty key is a completion marker, never a search hit.
    return db.execute("""SELECT 1 FROM galpi_skill_vectors
        WHERE kind=? AND item=? AND fingerprint='' AND contract=?""", (kind, item, c.key)).fetchone()


def _earlier(db, owner, source, keys, c):
    """Only approved editions of this owner's file can supply an exact excerpt."""
    if not keys:
        return {}
    # Prefer a byte-identical upload, then the previous same-name edition.
    row = db.execute("""SELECT s.id FROM sources s JOIN sources cur ON cur.id=?
        WHERE s.owner=? AND s.approved=1 AND s.id<>cur.id
        AND (s.hash=cur.hash OR s.name=cur.name)
        AND EXISTS (SELECT 1 FROM galpi_skill_vectors v
                    WHERE v.kind='source' AND v.item=s.id AND v.contract=? AND v.fingerprint<>'')
        ORDER BY CASE WHEN s.hash=cur.hash THEN 0 ELSE 1 END, s.version DESC LIMIT 1""",
        (source, owner, c.key)).fetchone()
    found = cached(db, "source", row[0], keys, c) if row else {}
    # A window may already be an entire paragraph in another approved
    # upload. Only reuse its exact plain representation, not its file name.
    missing = [k for k in keys if k not in found]
    if missing:
        rows = db.execute("""SELECT k.value,(SELECT substr(b.vec,?) FROM blocks b
            JOIN sources s ON s.id=b.source WHERE s.owner=? AND s.approved=1
            AND b.vec_digest<>'' AND b.vec_digest=k.value AND b.vec IS NOT NULL
            AND b.vec_contract=? AND length(b.vec)=? LIMIT 1) FROM json_each(?) k""",
            (4*c.dim+1, owner, c.key, 8*c.dim, dump(missing)))
        found.update((k, v) for k, v in rows if v is not None)
    return found


# The budget is per upload, never per block. An explicitly linked knowledge
# source can still fill the remainder of the original search sample.
UPLOAD_WINDOWS = 3


def needs_sample(store, owner, item):
    with store.db() as db:
        return db.execute("""SELECT 1 FROM sources s JOIN blocks b ON b.source=s.id
            WHERE s.owner=? AND s.approved=1 AND s.id=? AND length(b.body)>? LIMIT 1""",
            (owner, item, semantic.EXCERPT)).fetchone() is not None


def _positions(db, item, locations, available):
    rows = [(item, n, start, key) for (n, start), key in locations.items() if key in available]
    if rows:
        db.executemany("""INSERT INTO galpi_block_windows(source,n,start_pos,fingerprint)
            VALUES(?,?,?,?) ON CONFLICT(source,n,start_pos)
            DO UPDATE SET fingerprint=excluded.fingerprint WHERE galpi_block_windows.fingerprint<>excluded.fingerprint""",
            rows)


def step(index, job):
    """One encoding quantum. Persist progress even across worker restarts."""
    c = materials.contract()
    kind, _, item = job.key.partition(":")
    if kind not in ("source", "material") or not c.dim:
        return
    sample = job.kind == "windows"
    partial = False
    with index.store.db() as db:
        auth = _eligible(db, job.owner, kind, item)
        if not auth or (not sample and ready(db, kind, item, c)):
            return
        if kind == "source":
            # Short blocks are already searchable from the document index.
            # Any long block can be the focus of a future question.
            rows = db.execute("""SELECT n,body FROM blocks WHERE source=? AND n>?
                AND length(body)>? ORDER BY n LIMIT 2""", (item, job.offset, semantic.EXCERPT)).fetchall()
            if sample and len(rows) > 1:
                windows = semantic._sample(db, dict(source=item, material=None), c, -1, long_only=True)
                windows = semantic._spread(windows, UPLOAD_WINDOWS)
                partial = True
            else:
                windows = semantic._spread(list(semantic.split(*rows[0])), semantic.PENDING_LIMIT) if rows else []
                if sample and len(windows) > UPLOAD_WINDOWS:
                    # Both document views already encode the opening. Spend
                    # one CPU batch on the middle and end of a large block.
                    windows = [windows[(len(windows) - 1) // 2], windows[-1]]
                    partial = True
                # Multiple long paragraphs may need a different fallback sample.
                if job.offset and len(rows) == 1:
                    windows += semantic._sample(db, dict(source=item, material=None), c, -1, long_only=True)
        else:
            rows = []
            windows = _snapshot(db, item, c)
        texts = {}
        locations = {}
        for position, text in windows:
            key = digest(text.encode())
            texts[key] = text
            if kind == "source" and isinstance(position, tuple):
                locations[position] = key
        stored = cached(db, kind, item, texts, c)
        for key in stored:
            del texts[key]
        result = _earlier(db, job.owner, item, texts, c) if kind == "source" else {}
        for key in result:
            del texts[key]
    batch = list(islice(texts, index.batch))
    if batch:
        with index._encoding():
            vectors = materials.embed([texts[k] for k in batch], "passage")
        for key, vec in zip(batch, vectors, strict=True):
            if vec is None or vec.shape != (c.dim,):
                raise ValueError("invalid_excerpt_vector")
            result[key] = vec.astype("<f4", copy=False).tobytes()
    if not partial and len(batch) == len(texts):
        if len(rows) > 1:
            job.offset = rows[0][0]
        else:
            result[""] = None
    with index.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        live = _eligible(db, job.owner, kind, item)
        if not live or live[0] != auth[0] or index.closed:
            return
        # OCR can append a page while the final batch is encoding.
        if kind == "source" and "" in result:
            last = rows[0][0] if rows else job.offset
            if db.execute("SELECT 1 FROM blocks WHERE source=? AND n>? AND length(body)>? LIMIT 1",
                          (item, last, semantic.EXCERPT)).fetchone():
                del result[""]
                job.offset = last
        _save(db, kind, item, c, result)
        if locations:
            _positions(db, item, locations, stored.keys() | result.keys())
    if len(batch) < len(texts) or (not partial and "" not in result):
        from galpi.core.indexing import BACKFILL
        # Yield subsequent batches to regular uploads and interactive work.
        job.priority = BACKFILL
        index._enqueue(job)


def schedule(store, owner, *, skill=None, draft=None):
    """Notify the existing indexer only after a link has committed."""
    index = getattr(store, "history_index", None)
    c = materials.contract()
    if index is None or not getattr(index, "recover", False) or not c.dim:
        return
    with store.db() as db:
        if skill:
            pairs = db.execute("""SELECT a.source,a.material FROM galpi_skill_files a
                JOIN galpi_writing_skills p ON p.id=a.skill WHERE p.owner=? AND a.skill=?
                AND a.available=1 AND a.role='knowledge'""", (owner, skill))
            items = {("source", s) if s else ("material", m) for s, m in pairs}
        elif isinstance(draft, list):
            from .personal import MAX_MATERIALS, _file
            items = set()
            for a in draft[:MAX_MATERIALS]:
                if not isinstance(a, dict) or a.get("linked") is not True or a.get("role") != "knowledge":
                    continue
                source = a.get("source")
                if not isinstance(source, str) or not source or len(source) > 64 or "\0" in source:
                    continue
                try:
                    _file(db, owner, source)
                except HTTPException:
                    continue
                items.add(("source", source))
        else:
            return
        pending = [(kind, item) for kind, item in items
                   if _eligible(db, owner, kind, item) and not ready(db, kind, item, c)]
    for kind, item in pending:
        index.submit_skill(owner, kind, item)
