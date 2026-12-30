"""Warm the existing local history index after commit. Search remains authoritative."""

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from threading import Condition, Thread

from . import block_index, index_resources
from .query_vectors import QueryVectors

from galpi.backend import history, materials
from galpi.backend.embeddings import local_backend


class _Stale(Exception):
    pass


CURRENT, UPLOAD, RECENT, BACKFILL = range(4)


@dataclass
class Job:
    owner: str
    kind: str
    key: str
    epoch: int | None
    priority: int
    offset: int = 0


class HistoryIndex:
    """One store-local writer. Durable originals also serve as the recovery queue."""

    query_vectors: QueryVectors | None = None

    def __init__(self, store, *, recover=False):
        self.store = store
        self.pending = deque(maxlen=512 if recover else 128)
        self.batch = index_resources.quantum(False)
        self.cpus = []
        self.last_served = {}
        self.sequence = 0
        self.committed = self.reused = 0
        self.condition = Condition()
        self.closed = self.busy = self.encoding = False
        self.readers = self.dropped = self.errors = 0
        self.recover = recover
        self.scan = recover and bool(materials.contract().dim)
        self.busy = self.scan
        self.worker = Thread(
            target=self._run,
            args=(local_backend.get(),),
            name="astra-history",
            daemon=True,
        )
        self.worker.start()

    def _enqueue(self, job):
        with self.condition:
            if self.closed:
                return
            if self.recover:
                for old in self.pending:
                    if (old.owner, old.kind, old.key) == (job.owner, job.kind, job.key):
                        old.priority = min(old.priority, job.priority)
                        if (
                            job.kind == "memory"
                            and job.priority == RECENT
                            and not job.offset
                        ):
                            old.offset = 0
                        elif job.offset > old.offset and job.kind != "memory":
                            old.offset, old.epoch = job.offset, job.epoch
                        return
            if len(self.pending) == self.pending.maxlen:
                self.dropped += 1
                self.scan = self.recover
                if self.recover:
                    # Keep the most urgent work. Rescan the durable IDs after the burst.
                    worst = max(self.pending, key=lambda x: x.priority)
                    if job.priority > worst.priority:
                        return
                    self.pending.remove(worst)
            self.pending.append(job)
            self.condition.notify_all()

    def _take(self):
        # Oldest service time first within a priority. Stable ties give
        # each account FIFO order; unfinished files return to the tail.
        job = min(
            self.pending, key=lambda x: (x.priority, self.last_served.get(x.owner, 0))
        )
        self.pending.remove(job)
        self.sequence += 1
        self.last_served[job.owner] = self.sequence
        if len(self.last_served) > (self.pending.maxlen or 512):
            active = {j.owner for j in self.pending}
            self.last_served = {
                k: v for k, v in self.last_served.items() if k in active
            }
        return job

    def submit(self, owner, turn, epoch):
        self._enqueue(Job(str(owner), "turn", turn, epoch, RECENT))

    def submit_memories(self, owner):
        if self.recover and materials.contract().dim:
            self._enqueue(Job(str(owner), "memory", "", None, RECENT))

    @property
    def cold_encoder(self):
        """Inspect a cached local loader without taking the shared inference lock."""
        backend = local_backend.get()
        stats = getattr(backend[1], "cache_info", None) if backend else None
        return bool(stats and not stats().currsize)

    def submit_file(self, owner, source, *, current=False):
        # None is not a turn epoch. Queue only immutable local identifiers,
        # never an uploaded body, session object or provider credential.
        if self.recover and materials.contract().dim:
            self._enqueue(
                Job(str(owner), "file", source, None, CURRENT if current else UPLOAD)
            )

    def _file(self, job):
        cursor = block_index.step(self, job.owner, job.key, (job.offset, job.epoch))
        if cursor:
            # Expedite the first useful page, then rotate between uploads.
            if job.priority == CURRENT:
                job.priority = UPLOAD
            job.offset, job.epoch = cursor
            self._enqueue(job)
            return
        # A separate low priority continuation can never displace the next
        # document batch. The durable worker replaces its lease atomically.
        from ..writing import passage_index
        if passage_index.needs_sample(self.store, job.owner, job.key):
            self._enqueue(Job(job.owner, "windows", "source:" + job.key, None, BACKFILL))

    def submit_skill(self, owner, kind, item):
        if self.recover and materials.contract().dim:
            self._enqueue(Job(str(owner), "skill", kind + ":" + item, None, UPLOAD))

    def close(self):
        with self.condition:
            self.closed = True
            self.pending.clear()
            self.condition.notify_all()
        self.worker.join()

    @contextmanager
    def foreground(self, check):
        # Yield at batch boundaries. Readers see the last commit before looking
        # for missing vectors. Never hold a DB transaction while waiting.
        with self.condition:
            self.readers += 1
        try:
            with self.condition:
                while self.encoding:
                    if check:
                        check()
                    self.condition.wait(0.1)
            yield
        finally:
            with self.condition:
                self.readers -= 1
                self.condition.notify_all()

    def _run(self, backend):
        # Thread inherits only the embedding contract, never request credentials.
        local_backend.set(backend)
        if self.recover and backend:
            from .nemotron import CONTRACT

            if backend[0] == CONTRACT:
                try:
                    self.cpus = index_resources.configure()
                    loaded = materials.encoder()
                    if loaded is None:
                        raise RuntimeError("missing_nemotron")
                    device = (
                        getattr(loaded[1], "device", None)
                        if isinstance(loaded, tuple)
                        else None
                    )
                    self.batch = index_resources.quantum(
                        getattr(device, "type", None) == "cuda"
                    )
                except Exception:
                    # Keep text access available, never run an unrestricted
                    # worker after an affinity or model initialization failure.
                    with self.condition:
                        self.errors += 1
                        self.closed = True
                        self.pending.clear()
                        self.busy = False
                        self.condition.notify_all()
                    return
        backlog = None
        while True:
            with self.condition:
                self.condition.wait_for(
                    lambda: self.pending or self.closed or self.scan or backlog
                )
                if self.closed:
                    return
                self.busy = True
                if self.scan and backlog is None:
                    self.scan = False
                    backlog = self._recover()
                # Keep a small rotating page of interrupted work, never a list
                # of the whole library. New interactive work jumps ahead.
                fill = (
                    backlog is not None
                    and len(self.pending) < 16
                    and all(j.priority == BACKFILL for j in self.pending)
                )
                job = None if fill else self._take()
            try:
                if job is None:
                    if backlog is None:
                        raise RuntimeError("missing_index_backlog")
                    self._enqueue(next(backlog))
                elif job.kind == "file":
                    self._file(job)
                elif job.kind in ("skill", "windows"):
                    from ..writing import passage_index
                    passage_index.step(self, job)
                elif job.kind == "memory":
                    self._memories(job)
                else:
                    self._warm(job)
            except StopIteration:
                backlog = None
            except _Stale:
                pass
            except Exception:
                self.errors += 1
            finally:
                with self.condition:
                    self.busy = bool(self.scan or backlog)
                    self.condition.notify_all()

    def _recover(self):
        c = materials.contract()
        with self.store.db() as db:
            skills = db.execute("SELECT 1 WHERE to_regclass('galpi_skill_assets') IS NOT NULL").fetchone()
        if skills:
            cursor = 0
            while not self.closed:
                with self.store.db() as db:
                    jobs = db.execute("""SELECT a.rowid,p.owner,a.source,a.material
                        FROM galpi_skill_assets a JOIN galpi_writing_skills p ON p.id=a.skill
                        WHERE a.rowid>? AND a.role='knowledge'
                        AND (a.material IS NOT NULL OR EXISTS (SELECT 1 FROM sources s
                            WHERE s.id=a.source AND s.approved=1 AND s.owner=p.owner))
                        AND NOT EXISTS (SELECT 1 FROM galpi_skill_vectors v
                            WHERE v.kind=CASE WHEN a.source IS NULL THEN 'material' ELSE 'source' END
                            AND v.item=coalesce(a.source,a.material) AND v.fingerprint='' AND v.contract=?)
                        ORDER BY a.rowid LIMIT 64""", (cursor, c.key)).fetchall()
                if not jobs:
                    break
                for cursor, owner, source, material in jobs:
                    key = "source:" + source if source else "material:" + material
                    yield Job(owner, "skill", key, None, BACKFILL)

        for kind, sql, args in (
            (
                "file",
                """SELECT s.rowid,s.owner,s.id,NULL FROM sources s WHERE s.rowid>? AND s.approved=1
                AND EXISTS (SELECT 1 FROM blocks b WHERE b.source=s.id AND
                 (b.vec_contract<>? OR b.vec IS NULL OR length(b.vec)<>?))
                 ORDER BY s.rowid LIMIT 64""",
                (c.key, 8 * c.dim),
            ),
            # Populate the position map for existing, already-indexed knowledge
            # without initiating a full re-embedding of the document library.
            (
                "windows",
                """SELECT s.rowid,s.owner,'source:'||s.id,NULL FROM sources s
                 WHERE s.rowid>? AND s.approved=1 AND s.status IN ('extracted','partial')
                 AND EXISTS (SELECT 1 FROM galpi_skill_vectors v WHERE v.kind='source'
                    AND v.item=s.id AND v.contract=? AND v.fingerprint<>'' AND length(v.vec)=?)
                 AND NOT EXISTS (SELECT 1 FROM galpi_block_windows w WHERE w.source=s.id)
                 ORDER BY s.rowid LIMIT 64""",
                (c.key, 4 * c.dim),
            ),
            (
                "turn",
                """SELECT t.rowid,t.owner,t.id,t.epoch
                    FROM turns t JOIN users u ON u.id=t.owner AND u.epoch=t.epoch
                    WHERE t.rowid>? AND t.status='completed' AND t.provider LIKE '%/web=0'
                    AND NOT EXISTS (SELECT 1 FROM settings WHERE name='studio.turn.'||t.id)
                    AND NOT EXISTS (SELECT 1 FROM withheld w WHERE w.owner=t.owner AND w.turn=t.id)
                    ORDER BY t.rowid LIMIT 64""",
                (),
            ),
            (
                "memory",
                """SELECT rowid,id,'',epoch FROM users WHERE rowid>? AND personalize=1
                        AND EXISTS (SELECT 1 FROM memories m WHERE m.owner=users.id AND active AND confirmed)
                        ORDER BY rowid LIMIT 64""",
                (),
            ),
        ):
            cursor = 0
            while not self.closed:
                with self.store.db() as db:
                    jobs = db.execute(sql, (cursor, *args)).fetchall()
                if not jobs:
                    break
                for cursor, owner, key, epoch in jobs:
                    yield Job(owner, kind, key, epoch, BACKFILL)

    def _memories(self, job):
        with self.store.db() as db:
            rows = db.execute(
                """SELECT m.id,m.body,m.scope||' · '||m.kind title,u.epoch
                 FROM active_memories m JOIN users u ON u.id=m.owner
                 WHERE m.owner=? AND u.personalize AND m.active AND m.confirmed
                 ORDER BY m.updated DESC,m.id LIMIT ? OFFSET ?""",
                (job.owner, self.batch + 1, job.offset),
            ).fetchall()
            if not rows:
                return
            batch = [dict(r) for r in rows[: self.batch]]

            def check():
                for r in batch:
                    if (
                        self.closed
                        or not db.execute(
                            """SELECT 1 FROM active_memories m JOIN users u ON u.id=m.owner
                         WHERE m.id=? AND m.owner=? AND m.active AND m.confirmed AND m.body=?
                         AND m.scope||' · '||m.kind=? AND u.personalize AND u.epoch=?""",
                            (r["id"], job.owner, r["body"], r["title"], r["epoch"]),
                        ).fetchone()
                    ):
                        raise _Stale

            with self._encoding():
                materials.record_vectors(
                    db, job.owner, rows[0]["epoch"], batch, check=check
                )
                check()
        if len(rows) > self.batch:
            job.offset += self.batch
            self._enqueue(job)

    @contextmanager
    def _encoding(self):
        with self.condition:
            self.condition.wait_for(lambda: not self.readers or self.closed)
            if self.closed:
                raise _Stale
            self.encoding = True
            self.condition.notify_all()
        try:
            yield
        finally:
            with self.condition:
                self.encoding = False
                self.condition.notify_all()

    def _warm(self, job):
        owner, turn, epoch = job.owner, job.key, job.epoch
        where = """ from turns t join users u on t.owner=u.id
                    where t.owner=? and t.id=? and t.epoch=? and t.epoch=u.epoch
                    and not exists (select 1 from settings where name='studio.turn.'||t.id)
                    and t.status='completed' and not exists (
                      select 1 from withheld w where w.owner=t.owner and w.turn=t.id)"""
        args = (owner, turn, epoch)
        with self.store.db() as db:
            # Fixed WHERE clause; owner, turn and epoch are bound.
            # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
            row = db.execute(
                "select t.id,t.question,t.answer,t.created" + where, args
            ).fetchone()
        if not row or not materials.contract().dim:
            return
        size = min(self.batch, 2)
        parts = list(islice(history.records([row]), job.offset, job.offset + size + 1))
        batch = parts[:size]
        if batch:
            with self._encoding(), self.store.db() as db:

                def check():
                    if (
                        self.closed
                        # Fixed WHERE clause; owner, turn and epoch are bound.
                        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
                        or not db.execute("select 1" + where, args).fetchone()
                    ):
                        raise _Stale

                check()
                # record_vectors compares each interval's hash and encoder contract
                # before loading the encoder. A partial final turn is recoverable.
                materials.record_vectors(db, owner, epoch, batch, check=check)
                check()  # Recheck while holding the write transaction, or roll back.
        if len(parts) > size:
            job.offset += size
            self._enqueue(job)
