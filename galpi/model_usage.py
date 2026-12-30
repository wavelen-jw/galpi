"""Content-free monthly usage of signed-in Galpi model calls."""
import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
from queue import Empty, Queue
import re
from uuid import uuid4

from .backend.objects import staged
from .backend.postgres import StorageUnavailable
from .pg_primary import MARKER, USAGE_FILE

KST = timezone(timedelta(hours=9))
MONTH = re.compile(r"[0-9]{4}-(?:0[1-9]|1[0-2])")
UID = re.compile(r"[0-9a-f]{32}")
MODEL = re.compile(r"[a-z][a-z0-9_]*")
OWNER = re.compile(r"(@account|[a-z][a-z0-9_]*)-([0-9a-f]{32})")
# USD per million on the hosted standard tier. One long request changes
# the rate for that request only. Sources and scope in OPERATIONS-LOG.md.
LUNA_THRESHOLD = 272_000
LUNA_SHORT = dict(input=Decimal(".10"), cached_input=Decimal(".01"), output=Decimal(".50"),
                  write_30m=Decimal(".125"), write_12h=Decimal(".25"))
LUNA_LONG = dict(input=Decimal(".20"), cached_input=Decimal(".02"), output=Decimal(".75"),
                 write_30m=Decimal(".25"), write_12h=Decimal(".50"))
SOLAR = dict(input=Decimal(".10"), cached_input=Decimal(".01"), output=Decimal(".40"))
COUNTS: tuple[str, ...] = ("calls", "input_tokens", "cached_tokens", "cache_write_tokens",
                           "cache_write_12h_tokens", "output_tokens", "reasoning_tokens",
                           "total_tokens", "missing_usage")
_INSERT = """
    INSERT INTO galpi_model_usage AS u
      (month,account_id,org,model,long_context,basis,calls,input_tokens,cached_tokens,
       cache_write_tokens,cache_write_12h_tokens,output_tokens,
       reasoning_tokens,total_tokens,missing_usage,cost_usd)
"""
_ACCUMULATE = """
    ON CONFLICT (month,account_id,org,model,long_context,basis) DO UPDATE SET
        calls=u.calls+excluded.calls,
        input_tokens=u.input_tokens+excluded.input_tokens,
        cached_tokens=u.cached_tokens+excluded.cached_tokens,
        cache_write_tokens=u.cache_write_tokens+excluded.cache_write_tokens,
        cache_write_12h_tokens=u.cache_write_12h_tokens+excluded.cache_write_12h_tokens,
        output_tokens=u.output_tokens+excluded.output_tokens,
        reasoning_tokens=u.reasoning_tokens+excluded.reasoning_tokens,
        total_tokens=u.total_tokens+excluded.total_tokens,
        missing_usage=u.missing_usage+excluded.missing_usage,
        cost_usd=u.cost_usd+excluded.cost_usd
"""
UPSERT = _INSERT + "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)" + _ACCUMULATE

# The marker contains the turn ID followed by the original JSON group.
# Only the worker that actually removes it contributes a row to the sum.
_SETTLE = """
    WITH claimed AS (
        DELETE FROM settings WHERE name=%s
        RETURNING substr(value, strpos(value,' ')+1)::jsonb AS admission
    )
""" + _INSERT + """
    SELECT admission->>0, admission->>1, admission->>2, admission->>3,
           (admission->>3 = 'luna' AND %s), %s,
           %s,%s,%s,%s,%s,%s,%s,%s,%s,%s
    FROM claimed
""" + _ACCUMULATE


def _amount(value):
    if type(value) in (Decimal, int, float):
        amount = Decimal(format(value, ".15g") if type(value) is float else str(value))
        if amount.is_finite() and 0 <= amount <= 1_000_000 and (amount >= Decimal("1e-18") or amount == 0):
            return amount
    return None


def _tokens(value):
    return value if type(value) is int and 0 <= value < 2**50 else None


def _detail(usage, group, name, limit):
    fields = usage.get(group)
    value = _tokens(fields.get(name)) if isinstance(fields, dict) else None
    return value if value and value <= limit else 0


def _measure(usage):
    usage = usage if isinstance(usage, dict) else {}
    a, b = _tokens(usage.get("input_tokens")), _tokens(usage.get("output_tokens"))
    missing = a is None or b is None
    a, b = a or 0, b or 0
    cached = _detail(usage, "input_tokens_details", "cached_tokens", a)
    writes = _detail(usage, "input_tokens_details", "cache_write_tokens", a-cached)
    fields = usage.get("input_tokens_details")
    long_writes = (_detail(fields, "cache_write_tokens_details", "ttl_12h_tokens", writes)
                   if isinstance(fields, dict) else 0)
    reasoning = _detail(usage, "output_tokens_details", "reasoning_tokens", b)
    total = max(a+b, _tokens(usage.get("total_tokens")) or 0) if missing else a+b
    cost = _amount(usage.get("cost_usd"))
    if cost is None:
        basis = "unknown" if missing else "tokens"
    else:
        basis = "estimate" if usage.get("cost_source") == "list_price_estimate" else "reported"
    return basis, (1, a, cached, writes, long_writes, b, reasoning, total, int(missing), cost or Decimal(0))


def _month(stamp=None):
    when = datetime.now(KST) if stamp is None else datetime.fromtimestamp(stamp, KST)
    return when.strftime("%Y-%m")


class Settings:
    def __init__(self, institution=None):
        self.orgs = {uid: institution.issuer for uid in institution.links.values()} if institution else {}
        linked = getattr(institution, "organizations", {})
        self.prices = {}
        config = os.getenv("GALPI_USAGE_CONFIG")
        if config:
            try:
                path = Path(config)
                if not path.is_absolute():
                    raise ValueError
                data = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
                self._load(data)
                if any(data.get("organizations", {}).get(uid, org) != org for uid, org in linked.items()):
                    raise ValueError
            except (OSError, TypeError, AttributeError, ValueError):
                raise ValueError("invalid_GALPI_USAGE_CONFIG") from None

        self.orgs.update(linked)

    def _load(self, data):
        if not isinstance(data, dict) or data.keys() - {"organizations", "prices"}:
            raise ValueError
        for uid, org in data.get("organizations", {}).items():
            if (not UID.fullmatch(uid) or not isinstance(org, str) or not org.isprintable()
                    or not 0 < len(org) <= 128 or org.strip() != org):
                raise ValueError
            self.orgs[uid] = org
        for model, schedule in data.get("prices", {}).items():
            if not MODEL.fullmatch(model) or not schedule:
                raise ValueError
            self.prices[model] = {}
            for start, rates in schedule.items():
                if not MONTH.fullmatch(start) or not isinstance(rates, dict):
                    raise ValueError
                rate = rates.copy()
                long = rate.pop("long", None)
                if long is not None and model != "luna":
                    raise ValueError
                self.prices[model][start] = (self._rate(rate), self._rate(long) if long is not None else None)

    @staticmethod
    def _rate(rate):
        if (not isinstance(rate, dict) or not {"input", "output"} <= rate.keys() <= LUNA_SHORT.keys()
                or any(_amount(v) is None for v in rate.values())):
            raise ValueError
        return {"cached_input": rate["input"], **rate}

    def rate(self, model, month, long=False):
        schedule = self.prices.get(model, {})
        override = schedule.get(max((m for m in schedule if m <= month), default=""))
        if override:
            return (override[1] if long else None) or override[0]
        if model == "luna":
            return LUNA_LONG if long else LUNA_SHORT
        if model == "solar":
            return SOLAR
        return None

    def row(self, month, uid, model, usage):
        basis, counts = _measure(usage)
        long = model == "luna" and counts[1] > LUNA_THRESHOLD
        return (month, uid, self.orgs.get(uid, "미지정"), model, long, basis, *counts)


def _calls(receipts):
    # Count actual attempts, including retries, but never preflight counts,
    # recovery metadata, tool results or estimated prompt sizes.
    for entry in receipts:
        if "usage" in entry or entry.get("operation") == "stream_interrupted":
            yield entry.get("editorModel") == "gemma", entry.get("usage")


async def record_calls(store, owner, provider, receipts, stamp):
    """Batch accounting for background tasks without a foreground turn."""
    meter = getattr(getattr(store, "store", store), "model_usage", None)
    if meter is not None and (calls := list(_calls(receipts))):
        author = [usage for editing, usage in calls if not editing]
        editor = [usage for editing, usage in calls if editing]
        await asyncio.to_thread(meter.record, owner, provider, *author, stamp=stamp, editor_calls=editor)


ATTEMPT = "usage.attempt."


class Attempts:
    """Short-lived dispatch records. A lost worker never needs a model replay."""

    def __init__(self, meter):
        self.meter = meter
        self.directory = meter.store.root / ".usage-pending"

    def start(self, db, owner, provider, stamp, turn, *, editing=False):
        account = OWNER.fullmatch(owner)
        if not account:
            return None
        model = "gemma" if editing else next((p.id for p in self.meter.profiles if p.matches(provider.key)), None)
        if not model:
            self.meter._failed()
            return None
        uid = account[2]
        # The admission month and organization must not change on recovery.
        # Only the transient row needs the local lease ID. No provider IDs.
        group = [_month(stamp), uid, self.meter.settings.orgs.get(uid, "미지정"), model]
        token = uuid4().hex
        db.pg.execute("INSERT INTO settings(name,value) VALUES(%s,%s)",
                      (ATTEMPT + token, turn + " " + json.dumps(group)))
        return token

    @staticmethod
    def _settle(db, token, measurement):
        # One atomic statement, including on autocommit connections. A failed
        # monthly update leaves the dispatch record for recovery.
        basis, counts = measurement
        db.pg.execute(_SETTLE, (ATTEMPT + token, counts[1] > LUNA_THRESHOLD, basis, *counts))

    def _preserve(self, token, measured):
        # A web can be killed while waiting for a DB connection. Persist the
        # numeric report before that wait, outside files/ and drafts/. The
        # replicated marker alone suffices when there was no report.
        if measured == _measure(None):
            return None
        try:
            self.directory.mkdir(mode=0o700, exist_ok=True)
            if self.directory.is_symlink():
                raise OSError("invalid_usage_directory")
            path = self.directory / token
            with staged(path, json.dumps(measured, default=str).encode("ascii")) as publish:
                publish()
            return path
        except OSError:
            self.meter._failed()
            return None  # still try to settle directly on the writer

    def complete(self, token, usage):
        try:
            measured = _measure(usage)
            path = self._preserve(token, measured)
            with self.meter.store.db() as db:
                self._settle(db, token, measured)
            if path:
                path.unlink(missing_ok=True)
        except StorageUnavailable:
            self.meter.store.ops.record("model.usage.deferred", status=503)
        except Exception:
            self.meter._failed()

    def _read(self, path):
        try:
            with open(path, "rb", opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
                basis, values = json.loads(stream.read(1024))
            if (basis not in ("estimate", "reported", "tokens", "unknown") or not isinstance(values, list)
                    or len(values) != len(COUNTS)+1
                    or any(_tokens(n) is None for n in values[:-1]) or values[0] != 1
                    or values[-2] not in (0, 1)):
                raise ValueError
            values[-1] = _amount(Decimal(values[-1]))
            if values[-1] is None:
                raise ValueError
            return basis, values
        except FileNotFoundError:
            return _measure(None)
        except (ArithmeticError, TypeError, ValueError):
            self.meter._failed()
            return _measure(None)

    def recover(self):
        # A live worker owns its in-progress calls. Lease retirement, including
        # cancellation or deletion, lets any other worker finish the count.
        # Also remove a side file if the original commit actually succeeded.
        try:
            local = set()
            if self.directory.is_symlink():
                raise OSError("invalid_usage_directory")
            if self.directory.is_dir():
                for path in self.directory.iterdir():
                    if UID.fullmatch(path.name):
                        local.add(path.name)
                    if len(local) >= 8:
                        break
            with self.meter.store.db() as db:
                # A lexical upper bound ending in '~' sorts before some
                # token suffixes under locale-aware database collations.
                rows = db.pg.execute("""
                    SELECT name FROM settings s WHERE starts_with(s.name, %s)
                    AND NOT EXISTS (SELECT 1 FROM run_leases l WHERE l.turn=split_part(s.value,' ',1))
                    LIMIT 8""", (ATTEMPT,))
                abandoned = {name[len(ATTEMPT):] for name, in rows}
                for token in sorted(local | abandoned):
                    if not UID.fullmatch(token):
                        continue
                    path = self.directory / token
                    try:
                        measurement = self._read(path)
                    except OSError:
                        # Retain this marker for a later read without blocking
                        # unrelated members or replacing a report with zeros.
                        self.meter._failed()
                        continue
                    self._settle(db, token, measurement)
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        self.meter._failed()  # already counted, cleanup can retry
        except StorageUnavailable:
            return
        except Exception:
            self.meter._failed()


class ModelUsage:
    def __init__(self, store, institution=None):
        self.store = store
        self.settings = Settings(institution)
        self.profiles = store.model_profiles
        self.attempts = Attempts(self)
        # Only precomputed counters for calls that never got a connection.
        # Bound memory independently of outage duration and request volume.
        self._pending = Queue(maxsize=256)
        with store.db() as db:
            db.require_tables("galpi_model_usage")

    def _failed(self):
        logging.getLogger(__name__).error("model_usage_write_failed")
        self.store.ops.record("model.usage.write", status=503)

    def _write(self, rows=None):
        # Leave pending rows in the queue until checkout succeeds. Once a
        # statement may have run, never retry an additive upsert or commit.
        entered = taken = False
        try:
            with self.store.db() as db:
                entered = True
                if rows is None:
                    try:
                        rows = self._pending.get_nowait()
                    except Empty:
                        return False
                    taken = True
                with db.pg.cursor() as cur:
                    cur.executemany(UPSERT, rows)
        except StorageUnavailable:
            if entered:
                raise
            if rows is not None:
                self._pending.put_nowait(rows)
                self.store.ops.record("model.usage.deferred", status=503)
            return False
        finally:
            if taken:
                self._pending.task_done()
        return True

    def flush_pending(self):
        # Limit recovery load on a newly promoted writer.
        for _ in range(8):
            try:
                if self._pending.empty() or not self._write():
                    return
            except Exception:
                self._failed()
                return

    async def recover(self):
        while True:
            await asyncio.sleep(2)
            await asyncio.to_thread(self.attempts.recover)
            if not self._pending.empty():
                await asyncio.to_thread(self.flush_pending)

    def record(self, owner, provider, *calls, stamp=None, editor_calls=()):
        try:
            account = OWNER.fullmatch(owner)
            if not account:
                return
            model = next(spec.id for spec in self.profiles if spec.matches(provider.key))
            month = _month(stamp)
            rows = [self.settings.row(month, account[2], model, call) for call in calls]
            rows.extend(self.settings.row(month, account[2], "gemma", call) for call in editor_calls)
            # Only the aggregate rows need locking. Do not take the
            # application-wide lock for multi-table chat edits.
            self._write(rows)
        except Exception:
            self._failed()

    def report(self, params, *, download=False):
        current = _month()
        month = params.get("month", current)
        org, user, model = (params.get(key, "") for key in ("org", "user", "model"))
        if (not MONTH.fullmatch(month) or (user and not UID.fullmatch(user))
                or (model and not MODEL.fullmatch(model)) or len(org) > 512):
            raise ValueError
        models = {p.id: p.name for p in self.profiles}
        orgs, users, months = set(), {}, {month, current}
        monthly, details = defaultdict(Counter), defaultdict(Counter)
        with self.store.db() as db:
            db.execute("BEGIN")
            for m, organization, adapter in db.pg.execute(
                "SELECT DISTINCT month, org, model FROM galpi_model_usage"
            ):
                months.add(m)
                orgs.add(organization)
                models.setdefault(adapter, "Gemma 4 31B IT (편집)" if adapter == "gemma" else adapter)
            for uid, display in db.pg.execute("""
                SELECT u.account_id, a.display_name FROM
                    (SELECT DISTINCT account_id FROM galpi_model_usage) u
                    LEFT JOIN galpi_accounts a ON a.workspace=u.account_id
            """):
                users[uid] = (display or "사용자") + " · " + uid[:8]
            if (org and org not in orgs) or (user and user not in users) or (model and model not in models):
                raise ValueError
            # Other months only need overall model subtotals. Never read
            # underlying chat receipts or return every user's full history.
            rows = db.pg.execute("""
                SELECT month, CASE WHEN month=%(month)s THEN account_id END,
                       CASE WHEN month=%(month)s THEN org END, model, long_context, basis,
                       sum(calls)::bigint, sum(input_tokens)::bigint, sum(cached_tokens)::bigint,
                       sum(cache_write_tokens)::bigint, sum(cache_write_12h_tokens)::bigint,
                       sum(output_tokens)::bigint, sum(reasoning_tokens)::bigint, sum(total_tokens)::bigint,
                       sum(missing_usage)::bigint, sum(cost_usd)
                FROM galpi_model_usage
                WHERE (%(org)s='' OR org=%(org)s) AND (%(user)s='' OR account_id=%(user)s)
                  AND (%(model)s='' OR model=%(model)s)
                GROUP BY 1,2,3,4,5,6
            """, dict(month=month, org=org, user=user, model=model))
            for m, uid, organization, adapter, long, basis, *values, amount in rows:
                counts: dict[str, int | Decimal] = dict(zip(COUNTS, values))
                rate = self.settings.rate(adapter, m, long)
                if basis == "reported":
                    counts["reported"] = counts["calls"]
                elif rate and not counts["missing_usage"]:
                    writes, extended = counts["cache_write_tokens"], counts["cache_write_12h_tokens"]
                    ordinary = counts["input_tokens"] - counts["cached_tokens"] - writes
                    amount = (ordinary * rate["input"] + counts["cached_tokens"] * rate["cached_input"]
                              + (writes-extended) * rate.get("write_30m", rate["input"])
                              + extended * rate.get("write_12h", rate["input"])
                              + counts["output_tokens"] * rate["output"]) / Decimal(1_000_000)
                elif basis != "estimate":
                    counts["unpriced"] = counts["calls"]
                counts["cost_usd"] = amount
                monthly[m].update(counts)
                if m == month:
                    details[organization, uid, adapter].update(counts)
        by_org, by_user, by_model = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
        for (o, u, k), subtotal in details.items():
            by_org[o].update(subtotal)
            by_user[o, u].update(subtotal)
            by_model[k].update(subtotal)

        if download:
            # A filtered export must not include unrelated account labels
            # from the interactive form's selector.
            users = {uid: users[uid] for _, uid in by_user}
            orgs = set(by_org)
            models = {key: models[key] for key in by_model}
            months = set(monthly) | {month}

        def metrics(counts):
            priced = counts["calls"] > counts["unpriced"]
            return {key: counts[key] for key in (*COUNTS, "reported", "unpriced")} | {
                "cost_usd": format(counts["cost_usd"], "f") if priced else None}

        def ranked(groups):
            return sorted(groups.items(), key=lambda pair: (-pair[1]["total_tokens"], pair[0]))

        return dict(month=month, org=org, user=user, model=model,
                    months=sorted(months, reverse=True), orgs=sorted(orgs),
                    users=dict(sorted(users.items(), key=lambda pair: pair[1])), models=models,
                    rates={k: {name: str(v) for name, v in rate.items()} for k in models
                           if (rate := self.settings.rate(k, month))},
                    long_rates={k: {name: str(v) for name, v in rate.items()} for k in models
                                if k == "luna" and (rate := self.settings.rate(k, month, True))
                                and rate != self.settings.rate(k, month)},
                    total=metrics(monthly[month]),
                    by_month=[dict(month=m, **metrics(monthly[m])) for m in sorted(monthly, reverse=True)],
                    by_org=[dict(org=o, **metrics(c)) for o, c in ranked(by_org)],
                    by_user=[dict(org=o, user=u, **metrics(c)) for (o, u), c in ranked(by_user)],
                    by_model=[dict(model=k, **metrics(c)) for k, c in ranked(by_model)],
                    details=[dict(org=o, user=u, model=k, **metrics(c)) for (o, u, k), c in ranked(details)])


def upgrade(root):
    """Install and import surviving generation receipts once, with the website stopped."""
    from .backend.postgres import select_schema
    from .backend.store import digest
    from .institution import Institution
    from .models import DEFAULTS
    from .pg_transfer import postgres

    settings = Settings(Institution.configured())
    marker = json.loads((root / MARKER).read_bytes())
    with postgres() as pg:
        select_schema(pg, marker)
        pg.execute("SET LOCAL lock_timeout='5s'")
        pg.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (marker["schema"],))
        if pg.execute("SELECT to_regclass('galpi_model_usage')").fetchone()[0]:
            return 0
        pg.execute(USAGE_FILE.read_text(encoding="utf-8"))
        pins = {pin: model for model, pin in pg.execute(
            "SELECT substr(name,12),value FROM settings WHERE name LIKE 'work.model.%'")
            if MODEL.fullmatch(model)}
        # The managed adapters are pinned by destination. Never persist the
        # provider key (it can include a credential fingerprint).
        count = 0
        with pg.cursor(name="galpi_usage_import") as rows, pg.cursor() as writer:
            rows.execute("""SELECT t.created,a.workspace,t.provider,t.receipts
                            FROM turns t JOIN galpi_accounts a ON a.workspace=right(t.owner,32)
                            WHERE t.owner ~ '^(@account|[a-z][a-z0-9_]*)-[0-9a-f]{32}$'
                              AND t.receipts IS NOT NULL AND t.receipts <> '[]'""")
            while batch := rows.fetchmany(500):
                pending = []
                for stamp, uid, provider, raw in batch:
                    key = (provider or "").partition("/history=")[0]
                    model = next((p.id for p in DEFAULTS if p.matches(key)), None)
                    model = model or pins.get(digest(key.encode()))
                    if not model and key.startswith("comparison/thinkingmachines%2Finkling-2-small/"):
                        model = "inkling"
                    for editing, call in _calls(json.loads(raw)):
                        pending.append(settings.row(_month(stamp), uid, "gemma" if editing else model or "other", call))
                if pending:
                    writer.executemany(UPSERT, pending)
                    count += len(pending)
        return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=upgrade.__doc__)
    parser.add_argument("--upgrade", required=True, type=Path, metavar="WORK_ROOT")
    print(json.dumps({"imported_calls": upgrade(parser.parse_args().upgrade)}))
