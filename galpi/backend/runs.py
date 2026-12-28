"""Fence abandoned generations without interrupting another web process."""

import json

from .store import dump, now

# Keep room for a short writer promotion and renew well before expiry.
TTL = 24

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_leases(
 turn TEXT PRIMARY KEY, worker TEXT NOT NULL, expires INTEGER NOT NULL, cancelled INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS lease_worker ON run_leases(worker);
CREATE TRIGGER IF NOT EXISTS run_ended AFTER UPDATE OF status ON turns WHEN new.status<>'running'
 BEGIN DELETE FROM run_leases WHERE turn=new.id; END;
CREATE TRIGGER IF NOT EXISTS run_removed AFTER DELETE ON turns
 BEGIN DELETE FROM run_leases WHERE turn=old.id; END;
"""


def start(db, turn, worker):
    db.execute(
        "INSERT INTO run_leases(turn,worker,expires) VALUES(?,?,?)",
        (turn, worker, now() + TTL),
    )


# References only. Chat visibility, title and final status always come from
# the current head, including after cancellation or worker recovery.
def pending(db, owner):
    row = db.execute(
        "SELECT value FROM settings WHERE name=?", ("activity." + owner,)
    ).fetchone()
    return json.loads(row[0]) if row else {}


def _save(db, owner, entries):
    key = "activity." + owner
    if entries:
        db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, dump(entries)))
    else:
        db.execute("DELETE FROM settings WHERE name=?", (key,))


def watch(db, owner, chat, turn, document):
    entries = pending(db, owner)
    entries.pop(chat, None)
    mode = (document or {}).get("mode")
    entries[chat] = [turn, mode if mode in ("compose", "edit") else "answer"]
    _save(db, owner, dict(list(entries.items())[-20:]))


def report_phase(store, owner, chat, turn, phase):
    # Only Galpi's two actual report stages. Never write tokens or tool output.
    try:
        with store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            entries = pending(db, owner)
            if chat in entries and entries[chat][0] == turn and entries[chat][1] != phase:
                entries[chat][1] = phase
                _save(db, owner, entries)
    except (ConnectionError, TimeoutError):
        # A transient notification failure must not abort generation.
        return


def seen(db, owner, turn):
    entries = pending(db, owner)
    for chat, (rid, _) in entries.items():
        if rid == turn:
            del entries[chat]
            _save(db, owner, entries)
            return


def heartbeat(store, worker, active=None):
    stamp = now()
    with store.db() as db:
        if not db.execute(
            "SELECT 1 FROM turns WHERE status='running' LIMIT 1"
        ).fetchone():
            return []
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE turns SET status='interrupted' WHERE status='running'
                  AND NOT EXISTS (SELECT 1 FROM run_leases WHERE turn=turns.id AND expires>?)""",
            (stamp,),
        )
        # If final cleanup failed during an outage, do not keep renewing a
        # request after its task has already left the worker.
        if active is None or active:
            db.execute(
                """UPDATE run_leases SET expires=? WHERE worker=? AND expires<?
                   AND (?=1 OR turn IN (SELECT value FROM json_each(?)))""",
                (stamp + TTL, worker, stamp + TTL - 4, active is None, dump(active or [])),
            )
        return [
            r[0]
            for r in db.execute(
                "SELECT turn FROM run_leases WHERE worker=? AND cancelled=1", (worker,)
            )
        ]
