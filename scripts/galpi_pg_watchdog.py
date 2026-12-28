"""Single independent arbiter for disposable synchronous PostgreSQL pairs only."""
from importlib import import_module
from time import monotonic, sleep


def monitor(connect, fence, promote, *, timeout: float = 30, interval: float = .2):
    """Watch one term. The sole supervisor owns restart and out-of-band fencing.

    Nodes are fixed by the lab. Never infer that a failed probe is a fence.
    Any ambiguous fencing/promotion outcome aborts this term without retry.
    """
    failures = 0
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        sleep(interval)
        try:
            with connect(0) as primary:
                if primary.execute("SELECT pg_is_in_recovery()").fetchone()[0]:
                    raise RuntimeError("unexpected_role_change")
            failures = 0
        except import_module("psycopg").OperationalError:
            failures += 1
        if failures < 3:
            continue
        with connect(1) as candidate:
            def ready():
                return candidate.execute("""
                    SELECT pg_is_in_recovery() AND NOT pg_is_wal_replay_paused()
                       AND pg_last_wal_replay_lsn() >= pg_last_wal_receive_lsn()
                """).fetchone()[0]

            if not ready():
                continue
            if fence() is not True:
                raise RuntimeError("fence_unconfirmed")
            # A final WAL batch may have arrived while stopping the old node.
            if not ready():
                raise RuntimeError("replica_not_ready")
        promote()
        return
    raise TimeoutError("no_failover")
