"""PostgreSQL execution for Galpi's existing, server-authored statement set.

Server roles, secrets, TLS and connection addresses are libpq settings,
never supplied by browser requests.
"""

from contextlib import contextmanager
from functools import lru_cache
from importlib import import_module
from pathlib import Path
from queue import LifoQueue, Empty, Full
from threading import Event, Lock
from collections import deque
from contextvars import ContextVar
import os
import select
import re
import json
from ..pg_primary import VERSION
from ..pg_transfer import ident, postgres


def select_schema(pg, marker):
    ns = marker["schema"]
    if not re.fullmatch(r"galpi_[a-z0-9_]{1,48}", ns) or marker["version"] != VERSION:
        raise RuntimeError("wrong_store_version")
    # Validated schema identifier or internal view template with separately bound settings.
    # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
    pg.execute("SET search_path=" + ident(ns) + ",pg_temp")
    if pg.execute("SELECT token,version FROM _galpi_primary").fetchone() != (
        marker["token"],
        VERSION,
    ):
        raise RuntimeError("wrong_work_store")


class Row(tuple):
    columns: dict[str, int]

    def keys(self):
        return self.columns.keys()

    def __getitem__(self, k):
        return super().__getitem__(self.columns[k] if isinstance(k, str) else k)


def records(cur):
    result = cur.pgresult
    if not result or not result.nfields:
        return tuple
    # We only need names, not a Column object for every field in every result.
    encoding = cur.connection.info.encoding
    names = {result.fname(i).decode(encoding): i for i in range(result.nfields)}

    def build(data):
        row = Row(data)
        row.columns = names
        return row

    return build


_REPLACE = {
    "settings": ("name", "value"),
    "galpi_recovery": ("workspace", "verifier created"),
    "team_connections": ("browser,seat", "session credential"),
    "team_unconfirmed": ("seat", "edition operation"),
    "items": ("turn,seq", "kind body"),
    "galpi_file_keys": ("source", "owner space title created seq"),
    "record_vectors": ("owner,record", "fingerprint vec contract"),
    "index_service": ("owner", "served"),
    "document_outlines": ("source", "hash parser payload"),
    "memories": ("id", "owner body scope source confirmed active updated kind"),
}
_PARAM = re.compile(r"'(?:''|[^'])*'|\?|(?<!:):[a-zA-Z_]\w*")


@lru_cache(maxsize=512)
def adapt(sql, pooled=False):
    # No values are ever interpolated. Translate fixed SQL idioms before binding.
    sql = sql.strip().rstrip(";")
    # Route read sides only. INSERT ... SELECT (edition copies) also needs
    # the logical payload. Never change the caller's scoped sources relation.
    if pooled and re.match(r"(?:SELECT|WITH|EXPLAIN|INSERT INTO blocks)\b", sql, re.I):
        sql = re.sub(r"\b(FROM|JOIN)\s+blocks\b", r"\1 galpi_read_blocks", sql, flags=re.I)
        sql = re.sub(r"\b(FROM|JOIN)\s+record_vectors\b", r"\1 galpi_read_records", sql, flags=re.I)
    rep = re.match(r"INSERT OR REPLACE INTO (\w+)", sql, re.I)
    if rep:
        keys, fields = _REPLACE[rep[1].lower()]
        driver = import_module("psycopg.sql")
        conflict = driver.SQL(",").join(driver.Identifier(k) for k in keys.split(","))
        updates = driver.SQL(",").join(
            # BEFORE INSERT interns the bytes before ON CONFLICT is evaluated.
            driver.SQL('"vec"=coalesce(galpi_expand_vector(excluded.vector_id),excluded.vec)')
            if pooled and rep[1].lower() == "record_vectors" and k == "vec"
            else driver.SQL("{0}=excluded.{0}").format(driver.Identifier(k))
            for k in fields.split()
        )
        sql = (
            driver.SQL("INSERT INTO {} ON CONFLICT ({}) DO UPDATE SET {}")
            .format(driver.SQL(sql[rep.start(1) :]), conflict, updates)
            .as_string()
        )
    if re.match("INSERT OR IGNORE ", sql, re.I):
        sql = "INSERT " + sql[17:] + " ON CONFLICT DO NOTHING"
    sql = re.sub(r"\bIS NOT (?=\?|[01]\b|:\w)", "IS DISTINCT FROM ", sql, flags=re.I)
    sql = re.sub(r"\bIS (?=\?|[01]\b|:\w)", "IS NOT DISTINCT FROM ", sql, flags=re.I)
    sql = re.sub(r"\bCROSS JOIN (\w+ \w+)\s+ON\b", r"JOIN \1 ON", sql, flags=re.I)
    sql = sql.replace("NOT GLOB '*[^0-9]*'", "!~ '[^0-9]'")
    sql = re.sub(
        r"cast\(substr\(value,34\) AS INTEGER\)",
        "CASE WHEN substr(value,34) ~ '^[0-9]{1,18}$' THEN substr(value,34)::bigint END",
        sql,
        flags=re.I,
    )
    sql = re.sub(
        r"\b([a-z]+) GLOB (\?|'.+?')",
        r"\1 LIKE replace(replace(\2,'_','\\_'),'*','%')",
        sql,
        flags=re.I,
    )
    sql = sql.replace("count=max(0,count-1)", "count=greatest(0,count-1)").replace(
        "min(until,?)", "least(until,?)"
    )
    sql = sql.replace(
        "min(priority,excluded.priority)",
        "least(index_jobs.priority,excluded.priority)",
    ).replace(
        "WHEN lease IS NULL THEN 0 ELSE until",
        "WHEN index_jobs.lease IS NULL THEN 0 ELSE index_jobs.until",
    )
    sql = re.sub(
        r"json_extract\(([\w.]+),'\$\[#-1\].learningOff'\)",
        r"(\1::jsonb->-1->>'learningOff'='true')::int",
        sql,
    )
    sql = sql.replace(
        "json_extract(receipts,'$[#-1].contextReferences')",
        "(receipts::jsonb->-1->'contextReferences')::text",
    )
    sql = sql.replace(
        "json_extract(value,'$.operation')", "(value::jsonb->>'operation')"
    )
    sql = sql.replace(
        "json_extract(p.lines,'$[0].headline')", "(p.lines::json->0->>'headline')"
    )
    sql = sql.replace(
        "json_extract(p.lines,'$[0].checkedTotals')", "(p.lines::json->0->>'checkedTotals')"
    ).replace(
        "json_extract(f.facts,'$.audit')", "(f.facts::json->>'audit')"
    ).replace(
        "json_extract(f.facts,'$.amounts')", "(f.facts::json->>'amounts')"
    ).replace(
        "json_extract(f.facts,'$.breakdown')", "(f.facts::json->>'breakdown')"
    ).replace(
        "json_extract(w.plan,'$.level')", "(w.plan::json->>'level')"
    )
    sql = re.sub(
        r"json_insert\(receipts,'\$\[#\]',\s*json_object\('operation','edit_discarded'\)\)",
        """(receipts::jsonb || '[{"operation":"edit_discarded"}]'::jsonb)::text""",
        sql,
    )
    sql = re.sub(r"\bb\.id=k\.value", "b.id=k.value::bigint", sql, flags=re.I)
    sql = re.sub(
        r"b.id in \(select value from json_each",
        "b.id IN (SELECT value::bigint FROM json_each",
        sql,
        flags=re.I,
    )
    sql = re.sub(
        r"\binstr\(lower\(([\w.]+)\),lower\((\?|:\w+)\)\)(?![=>])",
        r"instr(lower(\1),lower(\2))>0",
        sql,
        flags=re.I,
    )
    sql = re.sub(
        r"(?i)(\b(?:and|where|or|when|not)\s+|\()((?:\w+\.)?(?:active|confirmed|joined|done|reusable|personalize))(?=\s+(?:AND|OR|ORDER|LIMIT|THEN)\b|\)|$)",
        r"\1\2<>0",
        sql,
    )
    sql = sql.replace(":deleting AND", ":deleting<>0 AND")
    sql = sql.replace("AS grantId", 'AS "grantId"')
    if "index_jobs" in sql:
        sql = re.sub(r"\boffset\b", '"offset"', sql)
    sql = re.sub(r"\bidx match \?", "idx.body ILIKE ANY(?)", sql, flags=re.I)
    sql = re.sub(
        r"order by rank limit", "ORDER BY idx.rowid DESC LIMIT", sql, flags=re.I
    )

    sql = sql.replace("%", "%%")
    return _PARAM.sub(
        lambda m: (
            m[0]
            if m[0].startswith("'")
            else "%s"
            if m[0] == "?"
            else "%(" + m[0][1:] + ")s"
        ),
        sql,
    )


def patterns(expr):
    words = re.findall(r'"((?:[^"]|"")*)"', expr)
    return [
        "%" + re.sub(r"([\\_%])", r"\\\1", w.replace('""', '"')) + "%"
        for w in words or [expr]
    ]


def parameters(p):
    def cast(x):
        if isinstance(x, bool):
            return int(x)
        return str(x) if isinstance(x, str) and type(x) != str else x

    return (
        {k: cast(x) for k, x in p.items()}
        if isinstance(p, dict)
        else tuple(map(cast, p))
    )


class Session:
    def __init__(self, conn, ns, *, file_lookup=False):
        self.pg = conn
        self.pooled = getattr(conn, "galpi_pooled", False)
        self.namespace = ns
        self.file_lookup = file_lookup
        self.locked = False
        self.scoped = False
        self.thread_scoped = False
        self.before_commit = []
        self.object_root: Path | None = None

    @property
    def in_transaction(self):
        return bool(self.pg.info.transaction_status)

    def __enter__(self):
        return self

    def __exit__(self, typ, value, _trace):
        self.rollback() if typ else self.commit()

    def commit(self):
        callbacks, self.before_commit = self.before_commit, []
        for callback in callbacks:
            callback()
        self.pg.commit()
        self.locked = False

    def rollback(self):
        self.before_commit.clear()
        self.pg.rollback()
        self.locked = False

    def _write(self):
        if not self.locked:
            if not self.in_transaction:
                self.pg.execute("BEGIN")
            self.pg.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (self.namespace,),
            )
            self.locked = True

    def executescript(self, ddl):
        # Immutable schema installed at provisioning, no request-time DDL.
        self.require_tables(*re.findall(r"CREATE TABLE IF NOT EXISTS (\w+)", ddl, re.I))

    def require_tables(self, *tables):
        if not tables:
            return
        missing = self.pg.execute(
            "SELECT t FROM unnest(%s::text[]) names(t) WHERE to_regclass(t) IS NULL LIMIT 1",
            (list(tables),),
        ).fetchone()
        if missing:
            raise RuntimeError("upgrade_schema_required:" + missing[0])

    def scope(self, view, files, blocked, spaces, linked=()):
        self.scoped = True
        self.thread_scoped = False
        view = view.replace("main.sources", ident(self.namespace) + ".sources")
        for fn, values in (
            ("in_thread", files),
            ("in_recall", linked),
            ("previous_private", blocked),
            ("in_space", spaces),
        ):
            if fn + "(" in view:
                self.pg.execute(
                    "SELECT set_config(%s,%s,false)",
                    ("galpi." + fn, json.dumps(list(values))),
                )
                view = re.sub(
                    fn + r"\(([^)]+)\)",
                    r"(current_setting('galpi." + fn + r"')::jsonb ? \1)",
                    view,
                )
        self.pg.execute(view)
        # Validated schema identifier or internal view template with separately bound settings.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        self.pg.execute("SET search_path=" + ident(self.namespace))

    def thread_scope(self, view, files, blocked, spaces, linked):
        # Only ThreadView's known temporary view and four bound settings are
        # eligible for cleanup. Arbitrary scopes still retire the connection.
        if self.in_transaction or self.scoped or not self.pg.autocommit:
            raise RuntimeError("thread_scope_requires_fresh_lease")
        with self.pg.pipeline():
            self.scope(view, files, blocked, spaces, linked)
        self.thread_scoped = True

    def release_scope(self):
        if not self.scoped:
            return True
        if not self.thread_scoped or self.in_transaction or not self.pg.autocommit:
            return False
        try:
            # The caller's commit has already succeeded. A broken reset must
            # retire the socket without turning that commit into a failed send.
            self.pg.execute(
                "DISCARD TEMP; RESET galpi.in_thread; RESET galpi.in_recall; "
                "RESET galpi.previous_private; RESET galpi.in_space; "
                "SET search_path=" + ident(self.namespace) + ",pg_temp",
                prepare=False,
            )
        except (OSError, import_module("psycopg").Error):
            return False
        return not self.in_transaction

    def cursor(self):
        return import_module("psycopg").ClientCursor(self.pg, row_factory=records)

    def execute(self, statement, params=()):
        s = statement.strip()
        upper = s.upper()
        if upper == "BEGIN IMMEDIATE":
            self._write()
            return self.cursor()
        if upper == "BEGIN":
            return self.pg.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        if upper.startswith("CREATE TABLE IF NOT EXISTS") or upper.startswith(
            "CREATE INDEX IF NOT EXISTS"
        ):
            self.executescript(s)
            return self.cursor()
        if not upper.startswith(("SELECT", "WITH", "EXPLAIN")) or (
            upper.startswith("WITH") and re.search(r"\b(UPDATE|DELETE|INSERT)\b", upper)
        ):
            self._write()
        if upper.endswith("LIMIT ?") and params[-1] == -1:
            s = s[:-1] + "ALL"
            params = params[:-1]
        sql = adapt(s, self.pooled)
        if "idx.body ILIKE ANY" in sql:
            values = list(params)
            index = sql.partition("idx.body ILIKE ANY")[0].count("%s")
            values[index] = patterns(values[index])
            if "order by rank limit" in s.lower() and len(values[index]) > 1:
                # Prefer matches covering multiple terms. Each term is still a bound
                # parameter and the same scoped source view is used for the hit.
                sql = sql.replace(
                    "ORDER BY idx.rowid DESC LIMIT",
                    "ORDER BY (SELECT count(*) FROM unnest(%s::text[]) p(term) WHERE idx.body ILIKE p.term) DESC, idx.rowid DESC LIMIT",
                )
                values.append(values[index])
            params = values
        if self.file_lookup and not self.scoped and upper.startswith("SELECT"):
            # File leases repeat a handful of parameterized ownership and version
            # queries. Let psycopg prepare their plans, never cache the results.
            return self.pg.cursor(row_factory=records).execute(sql, parameters(params))
        return self.cursor().execute(sql, parameters(params))

    def executemany(self, sql, params):
        self._write()
        cur = self.cursor()
        cur.executemany(adapt(sql, self.pooled), map(parameters, params))
        return cur

    def copy_blocks(self, rows):
        """Stream parsed blocks under the caller's existing atomic publication lock."""
        self._write()
        with self.pg.cursor() as cur, cur.copy(
            "COPY blocks (source,n,loc,body,structure,vec,vec_contract,vec_digest,vec_plain) FROM STDIN"
        ) as stream:
            for row in rows:
                stream.write_row(row)


class Admission:
    """FIFO per class. Alternate short file lookups and regular leases if both wait."""

    def __init__(self, size, max_waiters=None):
        self.available = size
        self.max_waiters = max_waiters
        self.queue = deque()
        self.files = deque()
        self.last_file = False
        self.lock = Lock()

    def acquire(self, timeout, *, file_lookup=False):
        queue = self.files if file_lookup else self.queue
        with self.lock:
            if self.available:
                self.available -= 1
                return True
            # Both kinds of lease share one queue budget. Shed excess before
            # allocating a waiter, preserving the order of accepted requests.
            if self.max_waiters is not None and len(self.queue) + len(self.files) >= self.max_waiters:
                return False
            waiter = Event()
            queue.append(waiter)
        if waiter.wait(timeout):
            return True
        with self.lock:
            if waiter.is_set():
                return True
            queue.remove(waiter)
            return False

    def release(self):
        with self.lock:
            if self.files and (not self.queue or not self.last_file):
                self.last_file = True
                self.files.popleft().set()
            elif self.queue:
                self.last_file = False
                self.queue.popleft().set()
            else:
                self.available += 1


class StorageUnavailable(ConnectionError):
    """A failed checkout or connection must not cause a write to be replayed."""


def _pool_capacity():
    capacity = int(os.getenv("GALPI_PG_POOL", "12"))
    if not 1 <= capacity <= 128:
        raise ValueError("invalid_pool_size")
    # Only ordinary pool slots are budgeted. Operators reserve room separately
    # for nested leases, operations logs, election, replication and maintenance.
    count = os.getenv("GALPI_PG_PROCESSES")
    budget = os.getenv("GALPI_PG_BUDGET")
    if count is not None or budget is not None:
        if not all(v and re.fullmatch("[1-9][0-9]{0,8}", v) for v in (count, budget)):
            raise ValueError("invalid_pg_pool_budget")
        # Site.members hosts both archive and work pools in each process.
        stores = 2 if os.getenv("CHATNEXT_DATA") and os.getenv("GALPI_WORK_DATA") else 1
        if int(count or "0") * stores * capacity > int(budget or "0"):
            raise ValueError("pg_pool_budget_exceeded")
    return capacity


class Primary:
    def __init__(self, marker):
        self.marker = marker
        self.pid = os.getpid()
        self.capacity = _pool_capacity()
        self.object_root: Path | None = None
        self.idle = LifoQueue(self.capacity)
        wait_ms = os.getenv("GALPI_PG_WAIT_MS", "10000")
        waiting = os.getenv("GALPI_PG_WAITERS")
        if not re.fullmatch(r"[1-9][0-9]{0,4}", wait_ms) or int(wait_ms) > 10000:
            raise ValueError("invalid_pg_wait_ms")
        if waiting is not None and not re.fullmatch(r"0|[1-9][0-9]{0,3}", waiting):
            raise ValueError("invalid_pg_waiters")
        self.wait_seconds = int(wait_ms) / 1000
        self.slots = Admission(self.capacity, int(waiting) if waiting is not None else None)
        self.depth = ContextVar("db_depth", default=0)

    @contextmanager
    def scheduler_lock(self):
        # A pooled socket must never retain this session lock after shutdown.
        # The connection lifetime also bounds the lock on abrupt worker loss.
        with postgres(writable=True) as pg:
            pg.autocommit = True
            select_schema(pg, self.marker)
            acquired = pg.execute(
                "SELECT pg_try_advisory_lock(hashtextextended(%s,0))",
                ("galpi.scheduler." + self.marker["schema"],),
            ).fetchone()[0]
            yield pg if acquired else None

    @contextmanager
    def connect(self, *, file_lookup=False):
        nested = self.depth.get()
        if not nested and not self.slots.acquire(timeout=self.wait_seconds, file_lookup=file_lookup):
            raise StorageUnavailable("pg_pool_timeout")
        token = self.depth.set(nested + 1)
        try:
            with self._lease(nested, file_lookup) as session:
                yield session
        except (import_module("psycopg").OperationalError,
                import_module("psycopg").errors.ReadOnlySqlTransaction) as error:
            # Let maintenance loops retry on their next tick. A write may have
            # committed already, so never replay an interrupted request here.
            raise StorageUnavailable("postgres_unavailable") from error
        finally:
            self.depth.reset(token)
            if not nested:
                self.slots.release()

    @contextmanager
    def _lease(self, nested, file_lookup):
        if self.pid != os.getpid():
            raise RuntimeError("start_pg_store_after_fork")
        try:
            while True:
                conn = self.idle.get_nowait()
                # Only check idle sockets with pending data (including server EOF).
                if not conn.closed:
                    try:
                        poller = select.poll()
                        poller.register(conn, select.POLLIN)
                        if poller.poll(0):
                            conn.execute("SELECT 1")
                        break
                    except (OSError, import_module("psycopg").OperationalError):
                        conn.close()
        except Empty:
            conn = postgres(writable=True)
            conn.autocommit = True
            try:
                select_schema(conn, self.marker)
                conn.galpi_pooled = conn.execute(
                    "SELECT to_regclass('galpi_vector_pool') IS NOT NULL"
                ).fetchone()[0]
                conn.execute("SET lock_timeout='10s'")
            except BaseException:
                conn.close()
                raise
        lease = Session(conn, self.marker["schema"], file_lookup=file_lookup)
        lease.object_root = self.object_root
        try:
            yield lease
            if not file_lookup or lease.in_transaction or lease.before_commit:
                lease.commit()
        except BaseException:
            conn.close()
            raise
        if nested or not lease.release_scope():
            conn.close()
        else:
            try:
                self.idle.put_nowait(conn)
            except Full:
                conn.close()
