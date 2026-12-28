"""Registration and automatic selection are independent of edition and sharing grants."""

PREFIX = "galpi.skill.manual."
REMOVED = "galpi.skill.removed."


def modes(db, owner, keys):
    """Effective access for reviewed guides. Removing never clears the manual flag."""
    names = {prefix + key + "." + owner: key for key in keys for prefix in (PREFIX, REMOVED)}
    found = {r[0] for r in db.execute(
        "SELECT name FROM settings WHERE name=ANY(?::text[])", (list(names),))}
    return {key: "off" if REMOVED + key + "." + owner in found else "manual"
            for name, key in names.items() if name in found}


def _flag(db, name, enabled):
    if enabled:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (name, "1"))
    else:
        db.execute("DELETE FROM settings WHERE name=?", (name,))


def automatic(db, owner, key, enabled):
    _flag(db, PREFIX + key + "." + owner, not enabled)


def register(db, owner, key, enabled, *, shared_pin=None):
    _flag(db, REMOVED + key + "." + owner, not enabled)
    if shared_pin is not None:
        db.execute("DELETE FROM galpi_skill_additions WHERE owner=? AND skill=?", (owner, key))
        if enabled:
            db.execute("INSERT INTO galpi_skill_additions VALUES(?,?,?)", (owner, key, shared_pin))
