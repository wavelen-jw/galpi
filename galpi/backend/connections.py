"""Small per-store, per-process idle cache. Never wait for a nested lease."""

from collections import deque
from contextlib import contextmanager
import os
import sqlite3
from threading import Lock
from weakref import WeakSet
from typing import Any


class Lease:
    """Scope cursors to the lease. Never pool callbacks, temporary ACL views or PRAGMAs."""

    def __init__(self, connection):
        self._connection: Any = connection
        self._cursors = WeakSet()
        self.reusable = True

    def __enter__(self):
        return self

    def __exit__(self, typ, value, _trace):
        self.rollback() if typ else self.commit()

    def execute(self, statement, parameters=()):
        if self.reusable and statement.lstrip()[:8].upper().startswith(
            ("PRAGMA", "CREATE", "DROP", "ALTER", "ATTACH", "DETACH")
        ):
            self.reusable = False
        cur = self._connection.execute(statement, parameters)
        self._cursors.add(cur)
        return cur

    def executemany(self, statement, parameters):
        cur = self._connection.executemany(statement, parameters)
        self._cursors.add(cur)
        return cur

    def __getattr__(self, key):
        if key not in ("commit", "rollback", "in_transaction", "total_changes"):
            self.reusable = False
        return getattr(self._connection, key)

    def finish(self):
        self._connection = None
        for cursor in self._cursors:
            cursor.close()


class Local:
    def __init__(self, path):
        self.path = path
        self.idle = deque()
        self.pid = os.getpid()
        self.lock = Lock()

    @contextmanager
    def connect(self):
        with self.lock:
            if self.pid != os.getpid():
                self.idle.clear()
                self.pid = os.getpid()
            conn = self.idle.pop() if self.idle else None
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA secure_delete=ON")
        lease = Lease(conn)
        try:
            with conn:
                try:
                    yield lease
                finally:
                    lease.finish()
            if lease.reusable and not conn.in_transaction:
                with self.lock:
                    if len(self.idle) < 16:
                        self.idle.append(conn)
                        return
        except BaseException:
            conn.close()
            raise
        conn.close()
