"""Real physical streaming test on private Unix sockets, inside isolated_postgres.sh only."""
from contextlib import ExitStack
from importlib import import_module
import os
from pathlib import Path
import subprocess
import time
from unittest.mock import patch

from galpi.backend.postgres import StorageUnavailable
from galpi.backend.store import Store
from galpi.node import writer_alive
from galpi.pg_transfer import postgres
from scripts.galpi_eval_store import isolated_host, provision
from scripts.galpi_pg_watchdog import monitor


def pg_tool(name):
    directory = Path(os.environ.get("GALPI_TEST_PG_BIN", "/usr/lib/postgresql/16/bin"))
    if not directory.is_absolute() or os.pathsep in str(directory):
        raise ValueError("absolute_pg_bin_required")
    return directory / name


def require_evidence(actual, expected, message):
    if actual != expected:
        raise AssertionError(message)


def control(node, *args):
    subprocess.run([pg_tool("pg_ctl"), "-D", str(node / "data"), "-w", "-t", "30", *args], check=True)


def stop(node):
    if (node / "data/postmaster.pid").is_file():
        control(node, "-m", "fast", "stop")


def clone(stack, source, node, *, standby):
    node.mkdir(mode=0o700)
    subprocess.run([pg_tool("pg_basebackup"), "-h", str(source), "-D", str(node / "data"),
                    "-c", "fast", "-X", "stream", *(["-R"] if standby else [])], check=True)
    stack.callback(stop, node)
    options = (f"-k {node} -c listen_addresses='' -c shared_buffers=24MB "
               "-c synchronous_commit=remote_apply -c wal_keep_size=64MB")
    control(node, "-l", str(node / "server.log"), "-o", options, "start")


def pair(stack, writer, follower):
    clone(stack, writer, follower, standby=True)
    with patch.dict(os.environ, PGHOST=str(writer)), postgres(writable=True) as pg:
        pg.autocommit = True
        pg.execute("ALTER SYSTEM SET synchronous_standby_names='*'")
        pg.execute("SELECT pg_reload_conf()")
        for _ in range(200):
            if pg.execute("""SELECT 1 FROM pg_stat_replication
                          WHERE state='streaming' AND sync_state='sync'""").fetchone():
                return
            time.sleep(.05)
    raise RuntimeError("standby_not_synchronous")


def main():
    root = isolated_host()
    writer, follower, rebuilt = (root / name for name in ("writer", "follower", "rebuilt"))
    home = provision(root / "objects")
    with ExitStack() as stack:
        # Neither stop nor promote the harness server. Work only on fresh copies.
        clone(stack, root, writer, standby=False)
        pair(stack, writer, follower)
        with patch.dict(os.environ, PGHOST=f"{writer},{follower}"):
            store = Store(home)
            with store.db() as db:
                db.execute("INSERT INTO settings VALUES('ha.test','confirmed')")
            # Lose just the arbiter's path to the writer. The application
            # can still write. Refusing an unconfirmed fence is essential.
            def probe(i):
                host = follower if i else root / "unreachable"
                return import_module("psycopg").connect(host=str(host), autocommit=True, connect_timeout=2)

            def promote():
                control(follower, "promote")

            with probe(1) as replica:
                replica.execute("SELECT pg_wal_replay_pause()")
                try:
                    # Force a real receive/replay gap without changing any
                    # application row or blocking a synchronous transaction.
                    with import_module("psycopg").connect(host=str(writer), autocommit=True) as pg:
                        pg.execute("SET synchronous_commit=local")
                        pg.execute("SELECT pg_switch_wal()")
                    for _ in range(100):
                        gap = replica.execute("""SELECT pg_wal_lsn_diff(
                            pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn())""").fetchone()[0]
                        if gap and gap > 0:
                            break
                        time.sleep(.05)
                    else:
                        raise AssertionError("replication gap not reproduced")
                    print("paused replay gap bytes", int(gap))
                    monitor(probe, lambda: False, promote, interval=.05, timeout=.5)
                except TimeoutError:
                    pass
                else:
                    raise AssertionError("paused replica accepted")
                finally:
                    replica.execute("SELECT pg_wal_replay_resume()")

            try:
                monitor(probe, lambda: False, promote, timeout=5)
            except RuntimeError as exc:
                if str(exc) != "fence_unconfirmed":
                    raise
            else:
                raise AssertionError("unfenced promotion")
            with store.db() as db:
                db.execute("UPDATE settings SET value='still-live' WHERE name='ha.test'")

            def fence():
                control(writer, "-m", "immediate", "stop")
                return not (writer / "data/postmaster.pid").exists()

            def promote_after_gap():
                with probe(1) as pg:
                    require_evidence(pg.execute("SELECT pg_is_in_recovery()").fetchone()[0],
                                     True, "standby already promoted")
                try:
                    store.check_ready()
                    raise AssertionError("read-only standby accepted")
                except StorageUnavailable:
                    pass
                promote()

            store.check_ready()
            with store.scheduler_lock() as old:
                require_evidence(old is not None and writer_alive(old), True, "missing first scheduler")
                monitor(probe, fence, promote_after_gap, timeout=5)
                try:
                    if writer_alive(old):
                        raise AssertionError("old scheduler still writable")
                except import_module("psycopg").OperationalError:
                    pass
                store.check_ready()
                with store.scheduler_lock() as leader, store.scheduler_lock() as waiting:
                    require_evidence(leader is not None and writer_alive(leader), True, "missing new scheduler")
                    require_evidence(waiting, None, "duplicate scheduler after promotion")
                print("PASS readiness and exclusive scheduler election across promotion")
            with store.db() as db:
                require_evidence(db.execute("SELECT value FROM settings WHERE name='ha.test'").fetchone()[0],
                                 "still-live", "write lost during promotion")
                db.execute("UPDATE settings SET value='promoted' WHERE name='ha.test'")
        pair(stack, follower, rebuilt)
        with patch.dict(os.environ, PGHOST=f"{rebuilt},{follower}"):
            # A restarted web process sees the read-only host first.
            store = Store(home)
            with store.db() as db:
                db.execute("UPDATE settings SET value='returned' WHERE name='ha.test' AND value='promoted'")
            stop(follower)
            control(rebuilt, "promote")
            store.check_ready()
            with store.db() as db:
                require_evidence(db.execute("SELECT value FROM settings WHERE name='ha.test'").fetchone()[0],
                                 "returned", "write lost during switchback")
    print("PASS rejected paused replica and missing fence, automatic promotion, rejoin and switchback")


if __name__ == "__main__":
    main()
