"""Short-lived PostgreSQL bridge state, excluded from snapshots and logical recovery."""

from dataclasses import fields
import json
from ..shared import Member
from .policy import Session, check, ms, validate_access, digest, matches


def encode(bridge, s):
    check(s.form is None, "editor_scan_local_only", 409)
    data = {f.name: getattr(s, f.name) for f in fields(s)}
    data["observed"] = sorted(s.observed)
    return json.dumps(
        dict(
            session=data,
            model=getattr(s.owner, "model", None),
            env=[bridge.release, bridge.config.host, bridge.config.editor],
        ),
        ensure_ascii=False,
    )


def decode(bridge, db, raw):
    data = json.loads(raw)
    check(
        data["env"] == [bridge.release, bridge.config.host, bridge.config.editor],
        "editor_release_changed",
        409,
    )
    d = data["session"]
    if data["model"]:
        providers = bridge.models.for_workspace(db, d["owner"].partition("-")[2])
        check(data["model"] in providers)
        d["owner"] = Member(d["owner"], data["model"], providers)
    d["observed"] = set(d["observed"])
    d["permissions"] = tuple(d["permissions"])
    d["operations"] = {k: tuple(v) for k, v in d["operations"].items()}
    s = Session(**d)
    check(
        s.expires > ms() and (s.connected or s.opened + 60000 > ms()), "editor_session"
    )
    validate_access(db, s)
    return s


def track(bridge, db, s, original=None):
    def publish():
        if getattr(s, "retired", False):
            db.execute("DELETE FROM editor_transient WHERE sid=?", (s.sid,))
            return
        data = encode(bridge, s)
        if data != original:
            db.execute(
                """INSERT INTO editor_transient VALUES(?,?,?,?,?)
                ON CONFLICT(sid) DO UPDATE SET ticket=excluded.ticket,cookie=excluded.cookie,
                expires=excluded.expires,data=excluded.data""",
                (s.sid, s.ticket or None, s.cookie or None, s.expires, data),
            )

    db.before_commit.append(publish)


def load(bridge, db, sid):
    db._write()
    row = db.execute(
        "SELECT data FROM editor_transient WHERE sid=? FOR UPDATE", (sid,)
    ).fetchone()
    check(row, "editor_session")
    s = decode(bridge, db, row[0])
    track(bridge, db, s, row[0])
    return s


def asset(bridge, db, cookie):
    if not isinstance(cookie, str) or not cookie:
        return False
    from fastapi import HTTPException

    for row in db.execute(
        "SELECT data FROM editor_transient WHERE cookie=? AND expires>?",
        (digest(cookie.encode()), ms()),
    ):
        try:
            if matches(cookie, decode(bridge, db, row[0]).cookie):
                return True
        except HTTPException:
            continue
    return False


def admit(bridge, ticket, cookie):
    import secrets

    check(isinstance(ticket, str) and ticket)
    with bridge.store.db() as db:
        db._write()
        row = db.execute(
            "SELECT sid FROM editor_transient WHERE ticket=?",
            (digest(ticket.encode()),),
        ).fetchone()
        check(row)
        s = load(bridge, db, row[0])
        check(matches(ticket, s.ticket))
        key = cookie if asset(bridge, db, cookie) else secrets.token_urlsafe(32)
        s.ticket = ""
        s.cookie = digest(key.encode())
        return key


def validate_selection(db, s):
    row = db.execute(
        "SELECT data FROM editor_transient WHERE sid=? AND expires>?", (s.sid, ms())
    ).fetchone()
    check(row, "editor_session")
    d = json.loads(row[0])["session"]
    check(
        d["current"] == s.current and d["active"] == s.active and d["edit"] == s.edit,
        "editor_changed",
        409,
    )


def working_result(db, s):
    db._write()
    row = db.execute(
        "SELECT data FROM editor_transient WHERE sid=? AND expires>?", (s.sid, ms())
    ).fetchone()
    check(row, "editor_session")
    data = json.loads(row[0])
    d = data["session"]
    check(
        d["current"] == s.current
        and d["active"] == s.active
        and d["edit"]
        and d["edit"]["turn"] == s.edit["turn"],
        "editor_changed",
        409,
    )
    d["edit"] = s.edit
    db.execute(
        "UPDATE editor_transient SET data=? WHERE sid=?", (json.dumps(data), s.sid)
    )
