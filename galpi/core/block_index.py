"""Incremental indexing of approved uploads. No derived vector grants read access."""

import hashlib
import time

from galpi.backend import materials
from galpi.backend.store import digest
from .index_resources import file_quantum


def _reuse(db, owner, name, fingerprint, c):
    # One indexed point lookup, not a comparison against every older edition.
    # Prefer an identical full representation. Another filename can supply
    # only the independent second (plain) half.
    for same in (True, False):
        row = db.execute(
            """SELECT s.name,b.vec FROM blocks b
             CROSS JOIN sources s ON s.id=b.source
             WHERE b.vec_digest<>'' AND b.vec IS NOT NULL AND b.vec_digest=?
               AND b.vec_contract=? AND length(b.vec)=? AND s.owner=? AND s.approved=1
               AND (?=0 OR s.name=?) LIMIT 1""",
            (fingerprint, c.key, c.dim * 8, owner, same, name),
        ).fetchone()
        if row:
            return row["vec"] if same else row["vec"][c.dim * 4 :]
    return None


def step(index, owner, source, cursor):
    """One fair quantum. Carry only the cursor and epoch across yields."""
    c = materials.contract()
    after, epoch = cursor
    batch = file_quantum(index.batch, index.cpus)
    with index.store.db() as db:
        doc = db.execute(
            """SELECT s.name,s.hash,u.epoch FROM sources s JOIN users u ON u.id=s.owner
                 WHERE s.id=? AND s.owner=? AND s.approved=1""",
            (source, owner),
        ).fetchone()
        if not doc or (epoch is not None and doc["epoch"] != epoch):
            return
        epoch = doc["epoch"]
        rows = db.execute(
            """SELECT id,n,body,vec_plain,vec_digest FROM blocks
            WHERE source=? AND n>? AND (vec IS NULL OR vec_contract<>? OR length(vec)<>?)
            ORDER BY n LIMIT ?""",
            (source, after, c.key, c.dim * 8, batch + 1),
        ).fetchall()
        if not rows:
            return
        name = doc["name"]
        group = rows[:batch]
        texts = {
            r["vec_digest"]: r["vec_plain"][1:] if r["vec_plain"] else r["body"]
            for r in group
        }
        # At most the preceding same-name edition on first contact. Never
        # reparse an entire historical library just to migrate fingerprints.
        if not after:
            previous = db.execute(
                """SELECT id FROM sources WHERE owner=? AND name=?
                    AND approved=1 AND id<>? ORDER BY version DESC LIMIT 1""",
                (owner, name, source),
            ).fetchone()
            if (
                previous
                and db.execute(
                    """SELECT 1 FROM blocks WHERE source=? AND n=1
                     AND vec_digest='' AND vec_contract=? AND length(vec)=?""",
                    (previous[0], c.key, c.dim * 8),
                ).fetchone()
            ):
                from galpi.backend.reindex import prepare_legacy

                try:
                    prepare_legacy(index.store, owner, previous[0], epoch)
                except (OSError, ValueError):
                    # An unavailable/obsolete edition cannot supply vectors.
                    pass
        cached = {k: _reuse(db, owner, name, k, c) for k in texts if k}
    if "" in texts:
        # Pre-migration stores lack the exact encoder input. Let the existing
        # checked parser populate fingerprints once, then resume this cursor.
        from galpi.backend.reindex import prepare_legacy

        prepare_legacy(index.store, owner, source, epoch)
        return cursor
    if not after:
        with (index.store.file_dir / doc["hash"]).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != doc["hash"]:
                raise ValueError("source_hash_mismatch")
    if any(digest(text.encode()) != k for k, text in texts.items()):
        raise ValueError("embedding_input_changed")
    if c.model == materials.E5:
        texts = {k: t[:3500] for k, t in texts.items()}
    vectors = {k: v for k, v in cached.items() if v and len(v) == 8 * c.dim}
    started=time.monotonic()
    need = [k for k in texts if k not in vectors]
    plain = [k for k in need if not cached[k]]
    if need:
        with index._encoding():
            named = materials.embed([name + " " + texts[k] for k in need], "passage")
        if plain:
            with index._encoding():
                bodies = materials.embed([texts[k] for k in plain], "passage")
            for k, b in zip(plain, bodies, strict=True):
                if b is None:
                    raise ValueError("missing_plain_vector")
                cached[k] = b.tobytes()
        for k, v in zip(need, named, strict=True):
            body = cached[k]
            if v is None or body is None:
                raise ValueError("missing_document_vector")
            vectors[k] = v.tobytes() + body
    if any(len(v) != 8 * c.dim for v in vectors.values()):
        raise ValueError("invalid_document_vector")
    with index.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute(
            """SELECT 1 FROM sources s JOIN users u ON u.id=s.owner
               WHERE s.id=? AND s.owner=? AND s.approved=1 AND u.epoch=? AND s.name=? AND s.hash=?""",
            (source, owner, epoch, name, doc["hash"]),
        ).fetchone():
            return
        db.executemany(
            """UPDATE blocks SET vec=?,vec_contract=?
                         WHERE source=? AND id=? AND vec_digest=?""",
            [
                (vectors[r["vec_digest"]], c.key, source, r["id"], r["vec_digest"])
                for r in group
            ],
        )
    if (ops:=getattr(index.store,"ops",None)):
        ops.record("index.batch",ms=(time.monotonic()-started)*1000,
                   data={"count":len(group),"reused":2*len(group)-len(need)-len(plain)})
    index.committed += len(group)
    index.reused += 2 * len(group) - len(need) - len(plain)
    if len(rows) > len(group):
        return group[-1]["n"], epoch
