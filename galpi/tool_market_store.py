"""Market joins are optional on existing member schemas until the SQL upgrade."""
from .backend.store import now


def ready(db):
    if not hasattr(db, "require_tables"):
        return False
    return bool(db.execute("SELECT to_regclass('galpi_market') IS NOT NULL").fetchone()[0])


def remove_source(db, kind, key):
    if ready(db):
        db.execute("DELETE FROM galpi_market WHERE kind=? AND source=?", (kind, key))
        db.execute("DELETE FROM galpi_market_activity WHERE kind=? AND source=?", (kind, key))


def day():
    return (now() + 9 * 3600) // 86400


def record_use(db, uid, kind, key):
    if not ready(db):
        return
    db.execute("""INSERT INTO galpi_market_activity(kind,source,account,day,uses)
        SELECT ?,?,?,?,1 WHERE EXISTS(SELECT 1 FROM galpi_accounts WHERE workspace=?)
        ON CONFLICT(kind,source,account,day) DO UPDATE SET uses=galpi_market_activity.uses+1""",
        (kind, key, uid, day(), uid))
