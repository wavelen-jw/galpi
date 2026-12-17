"""Warm the existing local history index after commit. Search remains authoritative."""
from collections import deque
from contextlib import contextmanager
from itertools import batched
from threading import Condition, Thread

from galpi.backend import history, materials
from galpi.backend.embeddings import local_backend


class _Stale(Exception):
    pass


class HistoryIndex:
    """One bounded, store-local queue of IDs. Lost work falls back to lazy search."""

    def __init__(self, store, *, recover=False):
        self.store = store
        self.pending = deque(maxlen=128)
        self.condition = Condition()
        self.closed = self.busy = self.encoding = False
        self.readers = self.dropped = self.errors = 0
        self.recover = recover
        self.scan = recover and bool(materials.contract().dim)
        self.busy = self.scan
        self.worker = Thread(target=self._run, args=(local_backend.get(),),
                             name="astra-history", daemon=True)
        self.worker.start()

    def submit(self, owner, turn, epoch):
        with self.condition:
            if not self.closed:
                if len(self.pending) == self.pending.maxlen:
                    self.dropped += 1
                    self.scan = self.recover
                self.pending.append((owner, turn, epoch))
                self.condition.notify_all()

    @property
    def cold_encoder(self):
        """Inspect a cached local loader without taking the shared inference lock."""
        backend = local_backend.get()
        stats = getattr(backend[1], "cache_info", None) if backend else None
        return bool(stats and not stats().currsize)

    def submit_file(self, owner, source):
        # None is not a turn epoch. Queue only immutable local identifiers,
        # never an uploaded body, session object or provider credential.
        if self.recover and materials.contract().dim:
            self.submit(str(owner), source, None)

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
                    self.condition.wait(.1)
            yield
        finally:
            with self.condition:
                self.readers -= 1
                self.condition.notify_all()

    def _run(self, backend):
        # Thread inherits only the embedding contract, never request credentials.
        local_backend.set(backend)
        backlog = None
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.closed or self.scan or backlog)
                if self.closed:
                    return
                job = self.pending.popleft() if self.pending else None
                self.busy = True
                if not job and backlog is None:
                    self.scan = False
                    backlog = self._recover()
            try:
                if job and job[2] is None:
                    self._document(job[0],job[1])
                elif job:
                    self._warm(*job)
                elif backlog is not None:
                    next(backlog)
            except StopIteration:
                backlog = None
            except _Stale:
                pass
            except Exception:
                # Do not log text, exception payloads or credentials.
                self.errors += 1
            finally:
                with self.condition:
                    self.busy = bool(self.scan or backlog)
                    self.condition.notify_all()

    def _recover(self):
        """Recover interrupted work from originals. ID pages never hold a lock during inference."""
        contract = materials.contract()
        if not contract.dim:
            return
        cursor = 0
        while not self.closed:
            with self.store.db() as db:
                jobs = db.execute("""SELECT t.rowid,t.owner,t.id,t.epoch
                    FROM turns t JOIN users u ON u.id=t.owner AND u.epoch=t.epoch
                    WHERE t.rowid>? AND t.status='completed' AND t.provider LIKE '%/web=0'
                    AND NOT EXISTS (SELECT 1 FROM withheld w WHERE w.owner=t.owner AND w.turn=t.id)
                    ORDER BY t.rowid LIMIT 64""", (cursor,)).fetchall()
            if not jobs:
                break
            for cursor, owner, turn, epoch in jobs:
                try:
                    self._warm(owner, turn, epoch)
                except _Stale:
                    pass
                except (RuntimeError, OSError, ValueError):
                    # One bad record must not end the scan of other originals.
                    self.errors += 1
                yield
        # Resume missing document work, including interrupted deferred uploads.
        # Only approved versions can enter the shared semantic search index.
        with self.store.db() as db:
            docs = db.execute("""SELECT s.owner,s.id FROM sources s WHERE s.approved=1
                AND EXISTS (SELECT 1 FROM blocks b WHERE b.source=s.id AND
                 (b.vec_contract<>? OR b.vec IS NULL OR length(b.vec)<>?))""",
                              (contract.key, contract.dim * 8)).fetchall()
        for owner, source in docs:
            if self.closed:
                return
            try:
                self._document(owner,source)
            except (RuntimeError, ValueError, OSError):
                self.errors += 1
            yield

    def _document(self,owner,source):
        from galpi.backend.reindex import rebuild
        c=materials.contract()
        with self.store.db() as db:
            if not db.execute("""SELECT 1 FROM blocks b JOIN sources s ON b.source=s.id
                    WHERE s.id=? AND s.owner=? AND s.approved=1
                    AND (b.vec IS NULL OR b.vec_contract<>? OR length(b.vec)<>?) LIMIT 1""",
                    (source,owner,c.key,8*c.dim)).fetchone():
                return
        try:
            rebuild(self.store, owner, only_source=source, encoding=self._encoding)
        except PermissionError:
            # A deletion or access change while encoding cancels this write.
            return

    @contextmanager
    def _encoding(self):
        with self.condition:
            self.condition.wait_for(lambda: not self.readers or self.closed)
            if self.closed:
                raise _Stale
            self.encoding = True
        try:
            yield
        finally:
            with self.condition:
                self.encoding = False
                self.condition.notify_all()

    def _warm(self, owner, turn, epoch):
        where = """ from turns t join users u on t.owner=u.id
                    where t.owner=? and t.id=? and t.epoch=? and t.epoch=u.epoch
                    and t.status='completed' and not exists (
                      select 1 from withheld w where w.owner=t.owner and w.turn=t.id)"""
        args = (owner, turn, epoch)
        with self.store.db() as db:
            row = db.execute("select t.id,t.question,t.answer,t.created" + where, args).fetchone()
        if not row or not materials.contract().dim:
            return
        for batch in batched(history.records([row]), 2):
            with self._encoding(), self.store.db() as db:
                def check():
                    if self.closed or not db.execute("select 1" + where, args).fetchone():
                        raise _Stale

                check()
                # record_vectors compares each interval's hash and encoder contract
                # before loading the encoder. A partial final turn is recoverable.
                materials.record_vectors(db, owner, epoch, batch, check=check)
                check()  # Recheck while holding the write transaction, or roll back.
