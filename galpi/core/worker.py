"""Durable local indexing jobs. Documents and access are re-read in the worker."""

import argparse
from contextlib import nullcontext
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from threading import Condition

from galpi.backend import materials
from galpi.backend.store import Store, uid
from . import block_index, index_resources, nemotron
from .indexing import HistoryIndex, Job, _Stale, CURRENT, UPLOAD, BACKFILL

SCHEMA = """
CREATE TABLE IF NOT EXISTS index_jobs(
 ticket INTEGER PRIMARY KEY AUTOINCREMENT,owner TEXT,kind TEXT,item TEXT,epoch INTEGER,
 priority INTEGER,offset INTEGER,lease TEXT,until INTEGER DEFAULT 0,attempts INTEGER DEFAULT 0,
 refreshed INTEGER DEFAULT 0, UNIQUE(owner,kind,item));
CREATE INDEX IF NOT EXISTS next_job ON index_jobs(priority,ticket);
CREATE TABLE IF NOT EXISTS index_service(owner TEXT PRIMARY KEY,served INTEGER);
CREATE TABLE IF NOT EXISTS index_clock(tick INTEGER PRIMARY KEY,seq INTEGER DEFAULT 0);
INSERT OR IGNORE INTO index_clock(tick) VALUES(1);
"""


class Jobs(HistoryIndex):
    """Use the existing encoder and eligibility checks without spawning a writer in the web process."""

    def __init__(self, store):
        self.store = store
        self.recover = True
        self.closed = False
        self.condition = Condition()
        self.readers = self.errors = self.reused = self.committed = 0
        self.cpus = []
        self.batch = index_resources.quantum(False)
        with store.db() as db:
            db.executescript(SCHEMA)

    def foreground(self, check):
        return nullcontext()

    @property
    def cold_encoder(self):
        # The web process still owns query embeddings, lazy-load on its first search.
        return False

    def close(self):
        self.closed = True

    def _enqueue(self, job):
        if not materials.contract().dim:
            return
        try:
            with self.store.db() as db:
                db.execute("PRAGMA busy_timeout=250")
                db.execute(
                    """INSERT INTO index_jobs(owner,kind,item,epoch,priority,offset) VALUES(?,?,?,?,?,?)
                 ON CONFLICT(owner,kind,item) DO UPDATE SET priority=min(priority,excluded.priority),
                 epoch=excluded.epoch,offset=CASE WHEN index_jobs.kind='skill' THEN index_jobs.offset ELSE 0 END,
                 refreshed=1,attempts=0,
                 until=CASE WHEN lease IS NULL THEN 0 ELSE until END WHERE excluded.priority<?
                 AND (index_jobs.kind<>'skill' OR excluded.priority<index_jobs.priority)""",
                    (
                        job.owner,
                        job.kind,
                        job.key,
                        job.epoch,
                        job.priority,
                        job.offset,
                        BACKFILL,
                    ),
                )
        except (sqlite3.OperationalError, ConnectionError, TimeoutError):
            # Periodic recovery discovers committed rows even after a missed notification.
            logging.warning("index notification deferred to recovery")

    def claim(self, stamp):
        with self.store.db() as db:
            if not db.execute(
                "SELECT 1 FROM index_jobs WHERE until<=? LIMIT 1", (stamp,)
            ).fetchone():
                return None
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT j.* FROM index_jobs j LEFT JOIN index_service s ON j.owner=s.owner
                WHERE j.until<=? ORDER BY j.priority,coalesce(s.served,0),j.ticket LIMIT 1""",
                (stamp,),
            ).fetchone()
            if not row:
                return None
            token = uid("lease")
            db.execute(
                "UPDATE index_jobs SET lease=?,until=?,refreshed=0 WHERE ticket=?",
                (token, stamp + 300, row["ticket"]),
            )
            db.execute("UPDATE index_clock SET seq=seq+1")
            db.execute(
                "INSERT OR REPLACE INTO index_service SELECT ?,seq FROM index_clock",
                (row["owner"],),
            )
            return token, Job(
                row["owner"],
                row["kind"],
                row["item"],
                row["epoch"],
                row["priority"],
                row["offset"],
            )

    def finish(self, token, next_job=None, failed=False):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM index_jobs WHERE lease=?", (token,)
            ).fetchone()
            if not row:
                return
            if row["refreshed"]:
                db.execute(
                    "UPDATE index_jobs SET lease=NULL,until=0 WHERE lease=?", (token,)
                )
            elif failed:
                db.execute(
                    "UPDATE index_jobs SET lease=NULL,until=?,attempts=attempts+1 WHERE lease=?",
                    (
                        int(time.time()) + min(3600, 5 * 2 ** min(row["attempts"], 10)),
                        token,
                    ),
                )
            else:
                db.execute("DELETE FROM index_jobs WHERE lease=?", (token,))
                if next_job:
                    j = next_job
                    db.execute(
                        "INSERT INTO index_jobs(owner,kind,item,epoch,priority,offset) VALUES(?,?,?,?,?,?)",
                        (j.owner, j.kind, j.key, j.epoch, j.priority, j.offset),
                    )


class Worker(Jobs):
    continuation = None

    def _enqueue(self, job):
        self.continuation = job

    def process(self):
        task = self.claim(int(time.time()))
        if not task:
            return False
        token, job = task
        self.continuation = None
        try:
            if job.kind == "file":
                cursor = block_index.step(
                    self, job.owner, job.key, (job.offset, job.epoch)
                )
                if cursor:
                    job.offset, job.epoch = cursor
                    if job.priority == CURRENT:
                        job.priority = UPLOAD
                    self.continuation = job
            elif job.kind == "skill":
                from ..writing import passage_index
                passage_index.step(self, job)
            elif job.kind == "turn":
                self._warm(job)
            elif job.kind == "memory":
                self._memories(job)
        except _Stale:
            self.continuation = None
        except Exception as exc:
            logging.warning("index retry: %s", type(exc).__name__)
            self.errors += 1
            self.finish(token, failed=True)
            return True
        self.finish(token, self.continuation)
        return True

    def run(self, drain):
        self.cpus = index_resources.configure()
        backend = nemotron.load()
        device = backend[1].device.type if isinstance(backend, tuple) else "api"
        self.batch = index_resources.quantum(device == "cuda")
        scan = None
        refresh = 0
        while True:
            if time.monotonic() >= refresh and scan is None:
                scan = self._recover()
            if scan is not None:
                for _ in range(8):
                    job = next(scan, None)
                    if job is None:
                        scan = None
                        refresh = time.monotonic() + 300
                        break
                    super()._enqueue(job)
            ran = self.process()
            if os.environ.get("GALPI_PG_SEARCH") == "primary":
                from ..pg_search import refresh as update_vectors

                ran = bool(update_vectors(self.store)) or ran
            if not ran and scan is None:
                if drain:
                    break
                time.sleep(0.5)
        print(
            json.dumps(
                dict(
                    committed=self.committed,
                    reused=self.reused,
                    errors=self.errors,
                    device=device,
                )
            )
        )
        if self.errors:
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--drain", action="store_true")
    args = parser.parse_args()
    from galpi.pg_primary import check_work_store

    check_work_store(args.root)
    if not (args.root / ".galpi").is_file() or not any(
        (args.root / name).is_file() for name in ("chat.sqlite", ".galpi-primary")
    ):
        parser.error("existing Galpi work store required")
    with nemotron.selected():
        if materials.contract() != nemotron.CONTRACT:
            raise ValueError("nemotron_required")
        Worker(Store(args.root)).run(args.drain)
