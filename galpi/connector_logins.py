"""Short-lived per-member connector grants. Secrets live outside database backups."""
import secrets
from contextlib import suppress

from .backend.store import now
from . import market_access

LIFETIME = 3600


def _login(registry, db, uid, item):
    return db.execute("""SELECT handle,grant_id,expires FROM galpi_connector_logins
        WHERE connector=? AND account=? AND org=? AND revision=? AND expires>?""",
        (item["id"],uid,registry.organizations.get(uid,""),item["revision"],now())).fetchone()


def current(registry, db, uid, item):
    if not item.get("personal"):
        return item
    row = _login(registry, db, uid, item)
    if row:
        if item.get("oauth") and not db.execute("""SELECT 1 FROM galpi_oauth WHERE id=? AND account=?
            AND connector=? AND expires>? AND checked_until>?""",(row[0],uid,item["id"],now(),now())).fetchone():
            return None
        return dict(item, _secret=row[0], _grant=row[1], _expires=row[2])
    return None


def renewal(registry, db, uid, item, grant):
    """Return only the handle for renewing this exact live grant, never read authority."""
    row = _login(registry, db, uid, item)
    if row and row[1] == grant and item.get("oauth"):
        return row[0]
    return None


def claim(item):
    # An effective revision is never accepted from the browser. Old selections,
    # answers and citations cannot be reauthorised by entering a different key.
    return item["_grant"] if item.get("personal") else item["revision"]


def state(registry, db, uid, item):
    if not item.get("personal"):
        return {}
    bound = current(registry, db, uid, item)
    return dict(personal=True, **({"oauth":registry.provider.resources[item["oauth"]]["label"]}
                if item.get("oauth") else {}), credentialExpires=bound["_expires"] if bound else 0,
                authLabel="Bearer 토큰" if item["auth"] == "bearer" else item["header"])


def revoke(db, key, uid=None):
    if uid is None:
        rows = db.execute("DELETE FROM galpi_connector_logins WHERE connector=? RETURNING handle,grant_id", (key,))
    else:
        rows = db.execute("""DELETE FROM galpi_connector_logins
                            WHERE connector=? AND account=? RETURNING handle,grant_id""", (key,uid))
    revoked = list(rows)
    keys = [row[0] for row in revoked]
    # Drop previews, opaque cursors and choices for the revoked grant immediately.
    if revoked:
        db.executemany("DELETE FROM galpi_connector_results WHERE connector=? AND revision=?",
                       [(key, grant_id) for _, grant_id in revoked])
    if db.execute("SELECT to_regclass('galpi_oauth') IS NOT NULL").fetchone()[0]:
        db.execute("""DELETE FROM galpi_oauth WHERE connector=? AND account=coalesce(?,account)
            AND (id LIKE 'flow:%' OR id LIKE 'receipt:%' OR id LIKE 'exchange:%')""",(key,uid))
        for handle in keys:
            if handle.startswith("oauth:"):
                from .oauth_sessions import retire
                retire(db,handle)
    return keys


def discard(registry, keys):
    if registry.provider and any(key.startswith("oauth:") for key in keys):
        from .oauth_sessions import drain
        drain(registry)
    for handle in keys:
        if handle.startswith("oauth:"):
            continue
        with suppress(ValueError, OSError):
            registry.personal_vault.remove(handle)


def change(registry, name, uid, model, space, data):
    from .connectors import Problem, _current
    new = None
    try:
        with registry.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            registry._scope(db,name,uid,model,space)
            item = _current(db,data)
            if (not item.get("personal") or not registry.allowed(item,uid,model)
                    or market_access.recovering(db)):
                raise Problem("개인 인증을 사용할 수 없습니다.", 403)
            key = item["id"]
            retired = revoke(db,key,uid)
            expires = 0
            if data["action"] == "credential":
                if item.get("oauth"):
                    raise Problem("기관 계정으로 연결하세요.",403)
                new = registry.personal_vault.create(data.get("secret"))
                expires = now()+LIFETIME
                db.execute("""INSERT INTO galpi_connector_logins
                        (connector,account,org,revision,expires,handle,grant_id) VALUES(?,?,?,?,?,?,?)""",
                    (key,uid,registry.organizations.get(uid,""),item["revision"],expires,new,
                     (1 << 60)+secrets.randbits(60)))
    except Exception:
        if new:
            discard(registry,[new])
        raise
    discard(registry, retired)
    return dict(credentialExpires=expires)


def purge(registry):
    with registry.store.db() as db:
        if registry.provider:
            db.execute("""DELETE FROM galpi_oauth WHERE expires<=?""",(now(),))
        retired = [row[0] for row in db.execute("""DELETE FROM galpi_connector_logins c WHERE expires<=?
                    OR NOT EXISTS(SELECT 1 FROM galpi_connectors s WHERE s.id=c.connector
                    AND (s.config::jsonb->>'revision')::bigint=c.revision)
                    OR EXISTS(SELECT 1 FROM settings WHERE name='work.suspended.'||c.account AND value='1')
                    RETURNING handle""", (now(),))]
    discard(registry,retired)
    # Recover files left by a crash or cascading account deletion.
    vault = registry.personal_vault
    if vault.root.is_dir() and not vault.root.is_symlink():
        for path in vault.root.iterdir():
            with suppress(ValueError, OSError):
                if path.stat().st_mtime < now()-LIFETIME-300:
                    vault.remove(path.name)
