"""Fence abandoned generations without interrupting another web process."""

from .store import now

TTL = 120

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


def heartbeat(store, worker):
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
        db.execute(
            "UPDATE run_leases SET expires=? WHERE worker=? AND expires<?",
            (stamp + TTL, worker, stamp + TTL // 2),
        )
        return [
            r[0]
            for r in db.execute(
                "SELECT turn FROM run_leases WHERE worker=? AND cancelled=1", (worker,)
            )
        ]
