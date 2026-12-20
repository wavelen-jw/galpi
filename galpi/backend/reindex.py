"""Rebuild derived vectors for explicitly selected local data without changing originals."""

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path

from .embeddings import batch_size, contract, encoder, EmbeddingError
from .materials import document_vectors, parsed_blocks, record_vectors
from .store import digest


def index_status(db, owner, source=None):
    c = contract()
    total, ready = db.execute(
        """select count(*),coalesce(sum(CASE WHEN b.vec_contract=? and length(b.vec)=? THEN 1 ELSE 0 END),0)
        from blocks b join sources s on s.id=b.source where s.owner=? and s.approved=1
          and (? is null or s.id=?)""",
        (c.key, c.dim * 8, owner, source or None, source or None),
    ).fetchone()
    return dict(
        contract=c.key,
        model=c.model,
        dimension=c.dim,
        approved_blocks=total,
        ready_blocks=ready,
        pending_blocks=total - ready,
        mode="lexical"
        if not c.dim or (total and not ready)
        else "partial"
        if ready < total
        else "ready",
    )


def _projection(store, source, rows):
    data = (store.file_dir / source["hash"]).read_bytes()
    if digest(data) != source["hash"]:
        raise ValueError("source_hash_mismatch")
    hangul = Path(source["name"]).suffix.lower() in {".hwp", ".hwpx"}
    # The older Markdown converter indexed exactly the text stored in its blocks.
    blocks = None
    located = {}
    if not rows[0]["loc"].startswith("kordoc/markdown/"):
        _, blocks = parsed_blocks(source["name"], data)
        if hangul:
            located = {block["locator"]: block for block in blocks}
        elif not blocks or max(row["n"] for row in rows) > len(blocks):
            raise ValueError("extraction_version_mismatch")

    def project(group):
        bodies = []
        for r in group:
            if blocks is None:
                bodies.append(r["body"])
            elif hangul:
                b = located.get(r["loc"])
                # A newly split paragraph or caption can shift old block numbers.
                bodies.append(b["text"] if b and b.get("gfm", b["text"]) == r["body"] else r["body"])
            else:
                b = blocks[r["n"] - 1]
                if b["locator"] != r["loc"]:
                    raise ValueError("extraction_version_mismatch")
                if b.get("gfm", b["text"]) == r["body"]:
                    bodies.append(b["text"])
                else:
                    raise ValueError("extraction_version_mismatch")
        return bodies

    return project


def prepare_legacy(store, owner, sid, epoch):
    """Resolve old block projections once, without persisting any detached cache."""
    from .materials import embedding_input
    with store.db() as db:
        source = db.execute("SELECT * FROM sources WHERE owner=? AND id=? AND approved=1",
                            (owner,sid)).fetchone()
        rows = db.execute("SELECT id,n,body,loc FROM blocks WHERE source=? AND vec_digest='' ORDER BY n",
                          (sid,)).fetchall()
    if not rows or not source:
        return
    bodies = _projection(store,source,rows)(rows)
    values = [(*embedding_input(dict(text=t, gfm=r["body"])),sid,r["id"])
              for r,t in zip(rows,bodies,strict=True)]
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("""SELECT 1 FROM sources s JOIN users u ON s.owner=u.id
                       WHERE s.id=? AND s.owner=? AND s.approved=1 AND u.epoch=?""",
                      (sid,owner,epoch)).fetchone():
            db.executemany("UPDATE blocks SET vec_digest=?,vec_plain=? WHERE source=? AND id=?",values)


def rebuild(store, owner, workspace=None, destination=None, max_batches=None, *,
            only_source=None, encoding: Callable[[], AbstractContextManager] = nullcontext):
    c = contract()
    if not encoder():
        raise EmbeddingError("dense_provider_required")
    with store.db() as db:
        user = db.execute(
            "select epoch,personalize from users where id=?", (owner,)
        ).fetchone()
        if not user:
            raise ValueError("unknown_owner")
        epoch = user["epoch"]
        if workspace is not None:
            bound = db.execute(
                "select value from settings where name='destination'"
            ).fetchone()
            if not destination or not bound or bound[0] != destination:
                raise ValueError("destination_mismatch")
        sources = list(
            db.execute(
                "select * from sources where owner=? and approved=1 and (? is null or id=?) order by id",
                (owner, only_source, only_source),
            )
        )
    batches = count = updated_records = 0
    for source in sources:
        with store.db() as db:
            rows = list(
                db.execute(
                    """select id,n,body,loc from blocks where source=?
                    and (vec_contract<>? or vec is null or length(vec)<>?) order by n""",
                    (source["id"], c.key, 8 * c.dim),
                )
            )
        if not rows:
            continue
        project = _projection(store,source,rows)
        rows.sort(key=lambda r: len(r["body"]))
        for i in range(0, len(rows), batch_size()):
            group = rows[i : i + batch_size()]
            bodies = project(group)
            with encoding():
                vectors = document_vectors(source["name"], bodies)
            with store.db() as db:
                db.execute("begin immediate")
                valid = db.execute(
                    """select 1 from sources s join users u on u.id=s.owner
                    where s.id=? and s.owner=? and approved=1 and u.epoch=?""",
                    (source["id"], owner, epoch),
                ).fetchone()
                if not valid:
                    raise PermissionError("permissions_changed")
                db.executemany(
                    "update blocks set vec=?,vec_contract=? where id=? and source=?",
                    [(v, c.key, r["id"], source["id"]) for v, r in zip(vectors, group)],
                )
            count += len(group)
            batches += 1
            if max_batches is not None and batches >= max_batches:
                return dict(updated_blocks=count, paused=True)
    if workspace is not None:
        from .runtime import Evidence

        with store.db() as db:
            e = Evidence(
                store,
                owner,
                epoch,
                True,
                user["personalize"],
                destination,
                workspace=workspace.strip().casefold(),
            )
            from .history import records

            rows = list(records(e.history_records(db)))
            if user["personalize"]:
                rows += [
                    dict(r, title=r["scope"] + " · " + r["kind"])
                    for r in e.memory_rows(db)
                ]
        for i in range(0, len(rows), 24):
            with store.db() as db:
                group = rows[i : i + 24]
                before = db.total_changes
                record_vectors(db, owner, epoch, group)
                changed = db.total_changes - before
                # First write only after inference. A changed epoch rolls back this batch,
                # including any legacy cleanup, under the same short write transaction.
                db.executemany(
                    "delete from record_vectors where owner=? and record=?",
                    [(owner, t) for t in {r["turn"] for r in group if "turn" in r}],
                )
                if (
                    db.execute(
                        "select epoch from users where id=?", (owner,)
                    ).fetchone()[0]
                    != epoch
                ):
                    raise PermissionError("permissions_changed")
                updated_records += changed
                if changed:
                    batches += 1
                    if max_batches is not None and batches >= max_batches:
                        return dict(
                            updated_blocks=count,
                            updated_records=updated_records,
                            paused=True,
                        )
    with store.db() as db:
        return dict(
            updated_blocks=count,
            updated_records=updated_records,
            paused=False,
            **index_status(db, owner),
        )
