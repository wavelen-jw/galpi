"""One-time email login. No provider credentials, codes or emails in diagnostics."""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from starlette.exceptions import HTTPException
from . import web_access as access, shared
from .account_mail import AccountError, address
from .accounts import (
    _matches,
    _HASH_SLOTS,
    generate_password,
    local_identifier,
    _display_name,
    _TOKEN,
    _verifier,
    REGISTERED_AGE,
    login_age,
)


def read(db, key, default=""):
    row = db.execute("SELECT value FROM settings WHERE name=?", (key,)).fetchone()
    return row[0] if row else default


def write(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)", (key, value))


def revoke(db, uid):
    db.execute(
        "DELETE FROM settings WHERE name GLOB 'work.legacy.work.account-session.*' AND substr(value,1,33)=?",
        (uid + ":",),
    )
    db.execute(
        "DELETE FROM settings WHERE name GLOB 'work.account-session.*' AND substr(value,1,33)=?",
        (uid + ":",),
    )


def policy(db):
    return json.loads(read(db, "work.enrollment", '{"mode":"code","domains":[]}'))


def consume_signup(db, code):
    # Only the digest is persisted. Consume in the account creation transaction.
    name = access.key("enroll", code)
    raw = read(db, name)
    if not raw:
        raise AccountError(403, "code")
    item = json.loads(raw)
    if item["expires"] <= time.time() or item["remaining"] <= 0:
        raise AccountError(403, "code")
    item["remaining"] -= 1
    if not db.execute("UPDATE settings SET value=? WHERE name=? AND value=?",
                      (json.dumps(item), name, raw)).rowcount:
        raise AccountError(403, "code")


def enrollment_codes(db):
    for name, raw in db.execute("SELECT name,value FROM settings WHERE name GLOB 'work.enroll.*'"):
        item = json.loads(raw)
        if item["expires"] > time.time() and item["remaining"]:
            yield dict(id=name.split(".")[-1], **item)


def invited(db, email):
    return int(read(db, access.key("invited", email), "0")) > time.time()


def eligibility(db, email):
    if invited(db, email):
        return "invited"
    rule = policy(db)
    if rule["mode"] == "invite" or (
        rule["mode"] == "domain" and email.split("@")[1] not in rule["domains"]
    ):
        return "blocked"
    return rule["mode"]


def deliver(accounts, email, code=None):
    try:
        accounts.mailer.notify(email, code)
    except Exception:
        raise AccountError(503, "delivery") from None


def prune(db, now):
    # Sweep expired challenges periodically, including unused registrations.
    if int(read(db, "work.mail-prune", "0")) >= now:
        return
    write(db, "work.mail-prune", str(now + 600))
    for name, value in db.execute(
        "SELECT name,value FROM settings WHERE name GLOB 'work.email-otp.*' OR name GLOB 'work.invited.*'"
    ).fetchall():
        if name.startswith("work.email-otp."):
            r = json.loads(value)
            until = r.get("until", r["sent"] + 300)
        else:
            until = int(value)
        if until <= now:
            db.execute("DELETE FROM settings WHERE name=?", (name,))
    db.execute(
        """DELETE FROM settings WHERE name GLOB 'work.legacy.work.account-session.*'
                   AND CAST(substr(value,34) AS INTEGER)<=?""",
        (now,),
    )
    db.execute("""DELETE FROM settings WHERE name GLOB 'work.device-info.*' AND NOT EXISTS
                   (SELECT 1 FROM settings s WHERE s.name=substr(settings.name,18))""")


def trial_remaining(email):
    # Only pre-existing synthetic accounts, with a fixed deployment deadline.
    allowed = os.getenv("GALPI_TRIAL_EMAILS", "").split(",")
    deadline = os.getenv("GALPI_TRIAL_UNTIL", "")
    if (len(allowed) > 2 or email not in allowed or not re.fullmatch(r"[0-9]{10}", deadline)
            or not all(re.fullmatch(r"galpi-qa-[a-f0-9]{14}@example[.]org", item) for item in allowed)):
        return 0
    now = int(time.time())
    remaining = int(deadline) - now
    # Longer trials must have a fixed start. A restart cannot extend the window.
    start = os.getenv("GALPI_TRIAL_FROM")
    if start is not None:
        if not re.fullmatch(r"[0-9]{10}", start):
            return 0
        return remaining if int(start) <= now < int(deadline) <= int(start) + 7 * 86400 else 0
    return remaining if 0 < remaining <= 86400 else 0


def _start(accounts, db, current, token, device, uid, now, age, agent):
    shared.ensure(db, uid, accounts.models.for_workspace(db, uid))
    accounts._issue(db, current, token, device, uid, now, age)
    browser = next(
        (
            label
            for key, label in (
                ("Edg/", "Edge"),
                ("Firefox/", "Firefox"),
                ("Chrome/", "Chrome"),
                ("Safari/", "Safari"),
            )
            if key in agent
        ),
        "브라우저",
    )
    platform = next(
        (
            k
            for k in ("Android", "iPhone", "iPad", "Windows", "Mac", "Linux")
            if k in agent
        ),
        "",
    )
    write(
        db,
        "work.device-info." + accounts.session(token, device),
        platform + " " + browser,
    )
    write(db, "work.last-login." + uid, str(now))


def _password_login(accounts, email, data, device, current, peer, agent):
    password = data.get("password")
    if (set(data) - {"method", "email", "password", "remember"}
            or not isinstance(password, str) or not password.isascii() or not 1 <= len(password) <= 128):
        raise AccountError(401, "credentials")
    buckets = accounts._reserve("login", email, peer)
    if not _HASH_SLOTS.acquire(blocking=False):
        raise AccountError(429, "too_many")
    try:
        with accounts.db() as db:
            row = db.execute("SELECT workspace,verifier FROM galpi_accounts WHERE email=?", (email,)).fetchone()
        if not _matches(row[1] if row else None, password) or not row:
            raise AccountError(401, "credentials")
    finally:
        _HASH_SLOTS.release()
    uid, verifier = row
    token = secrets.token_urlsafe(32)
    device = device if _TOKEN.fullmatch(device) else secrets.token_urlsafe(32)
    with accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Recheck the same permanent credential after the expensive password check.
        match = db.execute("""SELECT signup_browser FROM galpi_accounts WHERE email=? AND workspace=? AND verifier=?
            AND delivering=0 AND first_login IS NOT NULL AND temporary_until IS NULL AND claim IS NULL""",
                           (email, uid, verifier)).fetchone()
        if not match or read(db, "work.suspended." + uid):
            raise AccountError(401, "credentials")
        if "@" in email:
            # Before OTP, registration always issued a password. OTP-only accounts
            # instead store a random verifier and the literal signup marker "otp".
            flag = db.execute("SELECT value FROM settings WHERE name=?", ("work.password-enabled." + uid,)).fetchone()
            enabled = flag[0] if flag else None
            legacy = enabled is None and re.fullmatch(r"work[.]signup[.][a-f0-9]{64}", match[0])
            if read(db, "work.verified." + uid) != "1" or not (enabled == "1" or legacy):
                raise AccountError(401, "credentials")
        elif read(db, "work.local-id." + uid) != "1":
            raise AccountError(401, "credentials")
        now = int(time.time())
        age = REGISTERED_AGE if data.get("remember") is True else login_age(now)
        _start(accounts, db, current, token, device, uid, now, age, agent)
        accounts._success(db, buckets)
    return {"ok": True}, (token, device, age)


def login(accounts, action, data, device, current, peer, agent="", *, audit=None):
    if not isinstance(data, dict):
        raise AccountError(400, "request")
    identifier = data.get("email")
    if action == "login" and data.get("method") == "password" and isinstance(identifier, str) and "@" not in identifier:
        return _password_login(accounts, local_identifier(identifier), data, device, current, peer, agent)
    email = address(identifier)
    if action == "login":
        if data.get("method") == "password":
            return _password_login(accounts, email, data, device, current, peer, agent)
        if not trial_remaining(email):
            raise HTTPException(403)
        return accounts.handle(action, data, device, current, peer)
    key = access.key("email-otp", email)
    now = int(time.time())
    accounts._reserve(action, email, peer)
    nonce = data.get("challenge")
    if action == "send-code":
        if trial_remaining(email):
            return {"step": "trial"}, None
        nonce = secrets.token_urlsafe(32)
        code = f"{secrets.randbelow(1000000):06d}"
        record = dict(
            sent=now,
            attempts=0,
            challenge=access.key("browser-proof", nonce),
            proof=hmac.new(nonce.encode(), code.encode(), hashlib.sha256).hexdigest(),
        )
        with accounts.db() as db:
            db.execute("BEGIN IMMEDIATE")
            prune(db, now)
            old = json.loads(read(db, key, "{}"))
            if old.get("sent", 0) + 60 > now:
                raise AccountError(429, "too_many")
            known = db.execute(
                "SELECT 1 FROM galpi_accounts WHERE email=?", (email,)
            ).fetchone()
            from .closed_models import signup_open
            allowed = known or (signup_open(db) and eligibility(db, email) != "blocked")
            write(db, key, json.dumps(record if allowed else {"sent": now}))
        if audit is not None:
            audit["result"] = "member" if known else "new" if allowed else "blocked"
        if allowed:
            try:
                deliver(accounts, email, code)
            except AccountError:
                with accounts.db() as db:
                    db.execute(
                        "DELETE FROM settings WHERE name=? AND value=?",
                        (key, json.dumps(record)),
                    )
                raise
        return {"challenge": nonce}, None
    if not isinstance(nonce, str) or not _TOKEN.fullmatch(nonce):
        raise AccountError(400, "request")
    if action == "verify-code":
        code = data.get("otp")
        if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code):
            raise AccountError(400, "otp")
        with accounts.db() as db:
            db.execute("BEGIN IMMEDIATE")
            r = json.loads(read(db, key, "{}"))
            if (
                r.get("sent", 0) + 300 <= now
                or r.get("challenge") != access.key("browser-proof", nonce)
                or "proof" not in r
            ):
                raise AccountError(401, "otp")
            if hmac.compare_digest(
                r["proof"],
                hmac.new(nonce.encode(), code.encode(), hashlib.sha256).hexdigest(),
            ):
                ticket = secrets.token_urlsafe(32)
                write(
                    db,
                    key,
                    json.dumps(
                        dict(
                            sent=r["sent"],
                            until=now + 300,
                            ticket=access.key("ticket", ticket),
                        )
                    ),
                )
                row = db.execute(
                    "SELECT workspace FROM galpi_accounts WHERE email=?", (email,)
                ).fetchone()
                step = "signup"
                if row:
                    step = (
                        "login"
                        if read(db, "work.verified." + row[0])
                        or access.identify(db, "work.legacy." + current) == row[0]
                        else "legacy"
                    )
                return dict(
                    step=step,
                    challenge=ticket,
                    requiresCode=eligibility(db, email) == "code",
                ), None
            r["attempts"] += 1
            if r["attempts"] >= 5:
                del r["proof"]
            write(db, key, json.dumps(r))
        raise AccountError(401, "otp")

    def check(db):
        r = json.loads(read(db, key, "{}"))
        if r.get("until", 0) <= time.time() or r.get("ticket") != access.key(
            "ticket", nonce
        ):
            raise AccountError(401, "otp")

    with accounts.db() as db:
        check(db)
        row = db.execute(
            "SELECT workspace,verifier FROM galpi_accounts WHERE email=?", (email,)
        ).fetchone()
        mode = eligibility(db, email)
        password_needed = (
            row
            and not read(db, "work.verified." + row[0])
            and access.identify(db, "work.legacy." + current) != row[0]
        )
    if row:
        password = data.get("password")
        if password_needed and (
            not isinstance(password, str)
            or not 1 <= len(password) <= 128
            or not password.isascii()
            or not _matches(row[1], password)
        ):
            raise AccountError(401, "legacy")
        uid = row[0]
    else:
        uid = secrets.token_hex(16)
        display = _display_name(data.get("name"))
        if mode == "blocked":
            raise AccountError(403, "enrollment")
        signup_code = str(data.get("code", "")).strip()
        if mode == "code" and not signup_code.startswith("join-"):
            try:
                accounts.archive.invite(
                    str(data.get("code", "")).strip(), accounts.db, peer
                )
            except HTTPException as exc:
                raise AccountError(exc.status_code, "code") from None
    issued = generate_password() if data.get("issuePassword") is True else None
    if issued or not row:
        if not _HASH_SLOTS.acquire(blocking=False):
            raise AccountError(429, "too_many")
        try:
            verifier = _verifier(issued or secrets.token_urlsafe(32))
        finally:
            _HASH_SLOTS.release()
    else:
        verifier = row[1]
    token = secrets.token_urlsafe(32)
    device = device if _TOKEN.fullmatch(device) else secrets.token_urlsafe(32)
    with accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        check(db)
        if row:
            fresh = db.execute(
                "SELECT workspace FROM galpi_accounts WHERE email=? AND verifier=? AND delivering=0 AND first_login IS NOT NULL",
                (email, row[1]),
            ).fetchone()
            if not fresh or fresh[0] != uid or read(db, "work.suspended." + uid):
                raise AccountError(403, "unavailable")
            if not read(db, "work.verified." + uid):
                if (
                    not password_needed
                    and access.identify(db, "work.legacy." + current) != uid
                ):
                    raise AccountError(401, "legacy")
                revoke(db, uid)
        else:
            if (
                mode != eligibility(db, email)
                or db.execute(
                    "SELECT 1 FROM galpi_accounts WHERE email=?", (email,)
                ).fetchone()
            ):
                raise AccountError(409, "enrollment")
            from .closed_models import allow_signup
            allow_signup(db)
            if mode == "code" and signup_code.startswith("join-"):
                consume_signup(db, signup_code)
            db.execute(
                """INSERT INTO galpi_accounts(email,display_name,workspace,verifier,created,signup_browser,first_login)
                          VALUES(?,?,?,?,?,?,?)""",
                (email, display, uid, verifier, now, "otp", now),
            )
            db.execute(
                "DELETE FROM settings WHERE name=?", (access.key("invited", email),)
            )
            from .experience import provision
            provision(db, uid)
        write(db, "work.verified." + uid, "1")
        write(db, key, json.dumps(dict(sent=json.loads(read(db, key))["sent"])))
        if issued:
            if row:
                revoke(db, uid)
                db.execute("UPDATE galpi_accounts SET verifier=? WHERE workspace=?", (verifier, uid))
            write(db, "work.password-enabled." + uid, "1")
        now = int(time.time())
        age = REGISTERED_AGE if data.get("remember") is True else login_age(now)
        _start(accounts, db, current, token, device, uid, now, age, agent)
    if audit is not None:
        audit["result"] = "login" if row else "signup"
    return ({"ok": True, "password": issued} if issued else {"ok": True}), (token, device, age)


def root(uid):
    return bool(uid and uid in os.getenv("GALPI_OPS_ADMINS", "").split(","))


def manage(accounts, session, data, peer, workspace):
    if not isinstance(data, dict):
        raise AccountError(400, "request")
    action = data.get("action")
    send = None
    with accounts.db() as db:
        db.execute("BEGIN IMMEDIATE")
        uid = access.identify(db, session)
        if not uid or uid != workspace or not read(db, "work.verified." + uid):
            raise AccountError(403, "credentials")
        if action == "devices":
            items = []
            for key, value in db.execute(
                "SELECT name,value FROM settings WHERE name GLOB 'work.account-session.*' AND substr(value,1,33)=?",
                (uid + ":",),
            ):
                if access.session_owner(value):
                    meta = read(db, "work.device-info." + key)
                    items.append(
                        dict(
                            id=access.key("session-label", key),
                            current=key == session,
                            expires=int(value[33:]),
                            label=meta,
                        )
                    )
            return dict(devices=items)
        if action == "revoke":
            for row in db.execute(
                "SELECT name FROM settings WHERE name GLOB 'work.account-session.*' AND substr(value,1,33)=?",
                (uid + ":",),
            ).fetchall():
                if row[0] != session and data.get("id") in (
                    "others",
                    access.key("session-label", row[0]),
                ):
                    db.execute("DELETE FROM settings WHERE name=?", (row[0],))
            return {}
        if not root(uid):
            raise AccountError(403, "credentials")
        if action == "members":
            items = []
            for r in db.execute(
                "SELECT workspace,email,display_name,created FROM galpi_accounts WHERE first_login IS NOT NULL ORDER BY created DESC"
            ):
                member = r[0]
                items.append(
                    dict(
                        id=member,
                        email=r[1],
                        name=r[2],
                        created=r[3],
                        admin=root(member),
                        last=read(db, "work.last-login." + member),
                        verified=bool(read(db, "work.verified." + member)),
                        suspended=bool(read(db, "work.suspended." + member)),
                        models=accounts.models.assigned(db, member),
                    )
                )
            return dict(
                members=items, models=[k for k in accounts.models.allowed if k != "offline"],
                **(dict(internalModels={m.id:m.name for m in accounts.models.profiles if m.id != "offline"})
                   if accounts.models.closed else {}),
                codes=list(enrollment_codes(db)), **policy(db)
            )
        if action == "issue-code":
            days, uses = data.get("days"), data.get("uses")
            if (policy(db)["mode"] != "code" or type(days) is not int or type(uses) is not int
                    or not 1 <= days <= 90 or not 1 <= uses <= 500):
                raise AccountError(400, "request")
            code = "join-" + secrets.token_urlsafe(32)
            write(db, access.key("enroll", code), json.dumps(dict(
                expires=int(time.time()) + days * 86400, remaining=uses, label=code[-6:])))
            return dict(issued=code)
        if action == "discard-code":
            ident = data.get("id")
            if not isinstance(ident, str) or not re.fullmatch("[0-9a-f]{64}", ident):
                raise AccountError(400, "request")
            db.execute("DELETE FROM settings WHERE name=?", ("work.enroll." + ident,))
            return {}
        if action == "invite":
            send = address(data.get("email"))
            if db.execute(
                "SELECT 1 FROM galpi_accounts WHERE email=?", (send,)
            ).fetchone():
                raise AccountError(409, "registered")
        elif action == "policy":
            mode = data.get("mode")
            if mode not in ("code", "invite", "domain", "open") or not isinstance(
                data.get("domains"), str
            ):
                raise AccountError(400, "request")
            domains = [
                address("x@" + d.strip()).split("@")[1]
                for d in data["domains"].split(",")
                if d.strip()
            ]
            if mode == "domain" and not domains:
                raise AccountError(400, "email")
            write(db, "work.enrollment", json.dumps(dict(mode=mode, domains=domains)))
        elif action in ("suspend", "models"):
            member = data.get("id")
            if (
                not isinstance(member, str)
                or not db.execute(
                    "SELECT 1 FROM galpi_accounts WHERE workspace=?", (member,)
                ).fetchone()
            ):
                raise AccountError(400, "request")
            if action == "suspend":
                if root(member) or type(data.get("enabled")) is not bool:
                    raise AccountError(403, "request")
                write(db, "work.suspended." + member, "1" if data["enabled"] else "")
                if data["enabled"]:
                    revoke(db, member)
                    if db.execute("SELECT to_regclass('galpi_market_delegates') IS NOT NULL").fetchone()[0]:
                        db.execute("DELETE FROM galpi_market_delegates WHERE account=?", (member,))
                    if db.execute("SELECT to_regclass('galpi_connector_logins') IS NOT NULL").fetchone()[0]:
                        db.execute("UPDATE galpi_connector_logins SET expires=0 WHERE account=?", (member,))
                    if db.execute("SELECT to_regclass('galpi_oauth') IS NOT NULL").fetchone()[0]:
                        db.execute("""DELETE FROM galpi_oauth WHERE account=? AND
                            (id LIKE 'flow:%' OR id LIKE 'receipt:%' OR id LIKE 'exchange:%')""",(member,))
                        db.execute("UPDATE galpi_oauth SET checked_until=-1,busy_until=0 WHERE account=?", (member,))
            else:
                models = data.get("models")
                if (
                    not isinstance(models, list)
                    or not models and not accounts.models.closed
                    or not all(
                        isinstance(m, str) and m in accounts.models.allowed and m != "offline"
                        for m in models
                    )
                ):
                    raise AccountError(400, "request")
                prefix = "work.closed.models." if accounts.models.closed else "work.models."
                if accounts.models.closed:
                    # Preserve a temporarily uninstalled slot when updating another one.
                    models += [m for m in accounts.models.assigned(db,member) if m not in accounts.models.allowed]
                write(db, prefix + member, ",".join(dict.fromkeys(models)))
                shared.ensure(db, member, accounts.models.for_workspace(db, member))
        else:
            raise AccountError(400, "request")
    if send:
        accounts._reserve("invite", send, peer)
        deliver(accounts, send)
        with accounts.db() as db:
            write(db, access.key("invited", send), str(int(time.time()) + 86400))
    return {}
