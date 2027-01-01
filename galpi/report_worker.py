"""Local report queue diagnostics and opt-in, report-only process."""
import argparse
import json
import os
import subprocess
import sys

KEY = "galpi.report.heartbeat"
INTERVAL = 5
TIMEOUT = 15
DELAY = 300


def pulse(store):
    # One cluster-wide signal. Never clear another worker's signal on shutdown.
    with store.db() as db:
        db.pg.execute("""INSERT INTO settings(name,value)
            VALUES(%s, floor(extract(epoch FROM statement_timestamp()))::bigint::text)
            ON CONFLICT(name) DO UPDATE SET value=excluded.value""", (KEY,))


def signal(db):
    stamp, value = db.pg.execute("""SELECT floor(extract(epoch FROM statement_timestamp()))::bigint,
        (SELECT value FROM settings WHERE name=%s)""", (KEY,)).fetchone()
    age = stamp - int(value) if value and value.isdecimal() and len(value) <= 12 else None
    return stamp, age


def notice(sample, requested):
    stamp, age = sample
    elapsed = max(0, stamp - requested)
    if elapsed >= TIMEOUT and (age is None or not 0 <= age < TIMEOUT):
        return "unavailable"
    if elapsed >= DELAY:
        return "delayed"
    return None


def metrics(db):
    stamp, age = signal(db)
    count, active, oldest = db.pg.execute("""SELECT count(*),
        count(*) FILTER (WHERE lease IS NOT NULL AND expires > %s), min(requested)
        FROM collection_report_runs WHERE state='pending'""", (stamp,)).fetchone()
    return dict(online=age is not None and 0 <= age < TIMEOUT, heartbeatAgeSeconds=age,
                pending=count, leased=active, oldestSeconds=max(0, stamp-oldest) if count else 0)


def serve(port):
    # Verify the sandbox and HWPX output before opening a DB or taking a job.
    try:
        result = subprocess.run([sys.executable, "-m", "galpi.onedit.check_report"], timeout=90)
    except subprocess.TimeoutExpired:
        return 1
    if result.returncode:
        return 1
    os.environ.update(GALPI_ROLE="worker", GALPI_WORKER_QUEUES="report",
                      GALPI_REPORT_WORKER="1", GALPI_WORKER_SLOTS="1", WEB_CONCURRENCY="1")
    os.execv(sys.executable, [sys.executable, "-m", "uvicorn", "galpi.standalone:create_site",
                             "--factory", "--host", "127.0.0.1", "--port", str(port),
                             "--timeout-graceful-shutdown", "30", "--no-access-log"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    commands.add_parser("serve").add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if args.action == "serve":
        if not 1 <= args.port <= 65535:
            parser.error("invalid port")
        return serve(args.port)
    from .backend.postgres import Primary
    from .standalone import data_dir
    try:
        marker = data_dir() / "work" / ".galpi-primary"
        if marker.is_symlink() or not marker.is_file():
            raise ValueError
        with Primary(json.loads(marker.read_text())).connect() as db:
            report = metrics(db)
    except Exception:
        print("report queue unavailable", file=sys.stderr)
        return 2
    print(json.dumps(report))
    return 0 if report["online"] and report["oldestSeconds"] < DELAY else 1


if __name__ == "__main__":
    raise SystemExit(main())
