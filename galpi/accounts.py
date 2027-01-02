"""Personal sign-in for the hosted Galpi site. Account details stay out of model libraries."""
import hashlib
import hmac
import re
import secrets
import string
import threading
import time
import unicodedata

from starlette.exceptions import HTTPException

from . import shared, web_access as access

from .account_mail import AccountError, address, MailDelivery as MailDelivery, MAIL_AGE

COOKIE = "__Host-galpi-account"
LIMITED_LOGIN_AGE = 8 * 3600  # Institution and trial credentials only.
REGISTERED_AGE = access.DEVICE_AGE
# Four groups of five unambiguous, independently random characters.
_ALPHABET = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1Il")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_HASH_SLOTS = threading.BoundedSemaphore(2)


def _display_name(value):
    if not isinstance(value, str):
        raise AccountError(400, "name")
    name = unicodedata.normalize("NFC", value.strip())
    if not name or len(name) > 80 or not name.isprintable():
        raise AccountError(400, "name")
    return name


def local_identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,31}", value.strip(" ")):
        raise AccountError(400, "identifier")
    return value.strip(" ").lower()


def generate_password():
    return "-".join("".join(secrets.choice(_ALPHABET) for _ in range(5)) for _ in range(4))


def _verifier(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    result = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, dklen=32, maxmem=64 << 20)
    return "scrypt$32768$8$3$" + salt.hex() + "$" + result.hex()


def _matches(value, password):
    # Spend the same work for unknown addresses. Keep the cost server-controlled.
    salt = bytes.fromhex(value.split("$")[4]) if value else None
    return hmac.compare_digest(_verifier(password, salt), value or "")


def login_age(now: int) -> int:
    """Seconds until 01:00 on the next calendar day in Korea (UTC+9)."""
    return 25 * 3600 - (now + 9 * 3600) % 86400


def _session(token, device, binding=""):
    if _TOKEN.fullmatch(token) and _TOKEN.fullmatch(device):
        return access.key("account-session", token + ":" + device + binding)
    return ""


def _previous(db, device):
    if not _TOKEN.fullmatch(device):
        return None
    uid = access.identify(db, access.key("browser", device))
    if uid and not db.execute("SELECT 1 FROM galpi_accounts WHERE workspace=?", (uid,)).fetchone():
        return uid


def _claim(db, device, expected):
    """Keep the original owner IDs and all associated content. Retire old sessions atomically."""
    uid = _previous(db, device)
    if not uid or not hmac.compare_digest(expected, access.key("claim", device + ":" + uid)):
        raise AccountError(409, "original_browser")
    db.execute("""UPDATE settings SET value=?||substr(value,33)
                  WHERE name GLOB 'work.session.*' AND substr(value,1,33)=?""", ("-" * 32, uid + ":"))
    db.execute("DELETE FROM settings WHERE name GLOB 'work.browser.*' AND substr(value,1,33)=?", (uid + ":",))
    return uid


class Accounts:
    """Use the existing work database. Model libraries are linked only after authentication."""
    def __init__(self, db, archive, models, *, mailer=None, institution=False):
        from . import daily
        self.otp = getattr(mailer, "otp", False) is True
        self.db, self.archive, self.models, self.mailer = db, archive, models, mailer
        with db() as conn:
            conn.executescript(shared.SCHEMA + daily.SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""CREATE TABLE IF NOT EXISTS galpi_accounts(
                email TEXT PRIMARY KEY, workspace TEXT NOT NULL UNIQUE, verifier TEXT NOT NULL,
                created INTEGER NOT NULL, signup_browser TEXT NOT NULL, first_login INTEGER,
                claim TEXT, temporary_until INTEGER,
                delivering INTEGER NOT NULL DEFAULT 0, display_name TEXT NOT NULL DEFAULT '')""")
            # Existing unclassified account uploads use the same automatic reference
            # policy as new files. Explicit denials and legacy provider bindings remain.
            conn.execute("""UPDATE sources SET approved=1 WHERE approved IS NULL AND owner IN
                         (SELECT '@account-'||workspace FROM galpi_accounts WHERE first_login IS NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS galpi_recovery(
                workspace TEXT PRIMARY KEY, verifier TEXT NOT NULL, created INTEGER NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS galpi_auth_limits(
                bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, until INTEGER NOT NULL)""")

            if self.otp:
                # An old login proves continuity only. It no longer grants data access.
                conn.execute("""INSERT OR REPLACE INTO settings(name,value) VALUES('work.gmail.required','1')""")
                conn.execute("""UPDATE settings SET name='work.legacy.'||name
                    WHERE name GLOB 'work.account-session.*' AND NOT EXISTS
                    (SELECT 1 FROM settings v WHERE v.name='work.verified.'||substr(settings.value,1,32))
                    AND NOT EXISTS (SELECT 1 FROM settings l
                        WHERE l.name='work.local-id.'||substr(settings.value,1,32) AND l.value='1')""")
            elif not institution and conn.execute("SELECT 1 FROM settings WHERE name='work.gmail.required'").fetchone():
                raise ValueError("email_login_configuration_required")
        # Only the schema is known after successful initialization. Each request
        # still reads the current account and its model permissions.
        if self.models is not None:  # Schema generation runs without model bindings.
            self.models.account_schema = True

    def session(self, token, device, binding=""):
        return _session(token, device, binding)

    def institution_session(self, uid, binding, expires_at, current):
        # A separate device marker prevents local signup's sliding expiry.
        token, device = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT email FROM galpi_accounts WHERE workspace=? AND first_login IS NOT NULL
                              AND delivering=0 AND claim IS NULL AND temporary_until IS NULL""", (uid,)).fetchone()
            if not row or db.execute("SELECT 1 FROM settings WHERE name=? AND value='1'", ("work.suspended."+uid,)).fetchone():
                raise AccountError(401, "institution_unavailable")
            shared.ensure(db, uid, self.models.for_workspace(db,uid))
            now = int(time.time())
            age = min(LIMITED_LOGIN_AGE, expires_at - now)
            if age <= 0:
                raise AccountError(401, "institution_unavailable")
            self._issue(db, current, token, device, uid, now, age, binding)
        return {"ok": True}, (token, device, age)

    def set_improvement(self, session, workspace, enabled):
        return self._save_preference(session, workspace, "work.improvement.", "1" if enabled else "0")

    def acknowledge_privacy_notice(self, session, workspace):
        # Acknowledging the explanation is independent of all three preferences.
        return self._save_preference(session, workspace, "work.privacy-notice.v1.", "1")

    def _save_preference(self, session, workspace, prefix, value):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if not workspace or access.identify(db, session) != workspace:
                return False
            db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)",
                       (prefix + workspace, value))
            return True

    def describe(self, name, device):
        renew = False
        allowed = None
        with self.db() as db:
            uid = access.identify(db, name) if name else None
            email = None
            from .email_login import policy, read
            signup_mode = policy(db)["mode"] if self.otp else None
            local_id = False
            verified = False
            improvement = True
            notice = False
            if uid:
                row = db.execute("""SELECT email,display_name,signup_browser,s.value,
                                           pref.value AS improvement, verified.name AS verified,
                                           notice.value AS notice
                                    FROM galpi_accounts
                                    JOIN settings s ON s.name=? AND substr(s.value,1,33)=workspace||':'
                                    LEFT JOIN settings pref ON pref.name=?
                                    LEFT JOIN settings verified ON verified.name=?
                                    LEFT JOIN settings notice ON notice.name=?
                                    WHERE workspace=? AND first_login IS NOT NULL""",
                                 (name, "work.improvement."+uid, "work.verified."+uid,
                                  "work.privacy-notice.v1."+uid, uid)).fetchone()
                if row:
                    email = row["email"]
                    local_id = self.otp and "@" not in email and read(db, "work.local-id." + uid) == "1"
                    verified = self.otp and row["verified"] is not None
                    improvement = row["improvement"] in (None, "1")
                    notice = row["notice"] != "1"
                    allowed = self.models.for_workspace(db, uid)
                    shared.ensure(db, uid, allowed)
                    now = int(time.time())
                    expires = int(row["value"].partition(":")[2])
                    if (not self.otp and row["signup_browser"] == access.key("signup", device)
                            and now < expires <= now + REGISTERED_AGE - 86400):
                        # Only a still-valid login can slide its own expiry. A device
                        # marker by itself must never restore a logged-out session.
                        renew = bool(db.execute(
                            "UPDATE settings SET value=? WHERE name=? AND value=?",
                            (f"{uid}:{now + REGISTERED_AGE}", name, row["value"])).rowcount)
            return dict(workspace=uid if email else None, email=email, emailLogin=self.otp, verified=verified,
                        modelImprovement=improvement,
                        **({"showPrivacyNotice": True} if notice else {}),
                        **({"idSignup": signup_mode, "localId": local_id} if self.otp else {}),
                        previous=not email and bool(_previous(db, device)),
                        delivery="email" if self.mailer else "screen",
                        **({"name":row["display_name"], "signupDevice":row["signup_browser"]==access.key("signup",device)}
                            if email else {})), renew, allowed

    def _reserve(self, action, email, peer):
        # Reserve before expensive work, including unknown emails. Fixed windows also
        # cover concurrent calls and multiple workers sharing the same Galpi store.
        now = int(time.time())
        buckets = (access.key("auth-" + action, email), access.key("peer-" + action, peer))
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM galpi_auth_limits WHERE until<=?", (now,))
            for bucket, limit in zip(buckets, (8, 60)):
                updated = db.execute("""INSERT INTO galpi_auth_limits VALUES (?,1,?)
                    ON CONFLICT(bucket) DO UPDATE SET count=galpi_auth_limits.count+1 WHERE galpi_auth_limits.count<?""",
                                     (bucket, now + 300, limit))
                if not updated.rowcount:
                    raise AccountError(429, "too_many")
        return buckets

    def handle(self, action, data, device, current, peer):
        if not isinstance(data, dict):
            raise AccountError(400, "request")
        # Screen delivery uses the same unique account key for local IDs and
        # existing email-shaped IDs. Never relax address validation for mail.
        identifier = data.get("email")
        local = self.otp and data.get("method") == "id"
        if local:
            if action not in ("register", "recover", "recovery-code") or "link" in data:
                raise AccountError(400, "request")
            data = {k: v for k, v in data.items() if k != "method"}
        if local or (self.mailer is None and isinstance(identifier, str) and "@" not in identifier):
            email = local_identifier(identifier)
        else:
            email = address(identifier)
        if action == "register":
            if set(data) - {"name", "email", "code", "link"} or not isinstance(data.get("link", False), bool):
                raise AccountError(400, "request")
            display_name = _display_name(data.get("name"))
            code = data.get("code")
            mode = "code"
            if local:
                from .email_login import policy
                with self.db() as db:
                    mode = policy(db)["mode"]
                if mode not in ("open", "code"):
                    raise AccountError(403, "enrollment")
                if mode == "open":
                    code = None
            if mode == "code" and (not isinstance(code, str) or not 1 <= len(code) <= 128 or re.search(r"[\ud800-\udfff]", code)):
                raise AccountError(400, "code")
        elif action == "recovery-code":
            if set(data)!={"email","workspace"} or not current:
                raise AccountError(403,"original_browser")
        elif action == "recover":
            if (set(data)!={"email","recovery"} or type(data["recovery"]) is not str
                    or not data["recovery"].isascii() or not 1<=len(data["recovery"])<=128):
                raise AccountError(401,"recovery")
        elif action == "login":
            password = data.get("password")
            if (set(data) != {"email", "password"} or not isinstance(password, str)
                    or not password.isascii() or not 1 <= len(password) <= 128):
                raise AccountError(401, "credentials")
        else:
            raise AccountError(404, "request")
        if not _HASH_SLOTS.acquire(blocking=False):
            raise AccountError(429, "too_many")
        try:
            buckets = self._reserve(action, email, peer)
            device = device if _TOKEN.fullmatch(device) else secrets.token_urlsafe(32)
            if action == "register":
                return self._register(email, display_name, code, device, data.get("link", False), current,
                                      buckets, peer)
            if action == "recovery-code":
                return self._provision(email,data["workspace"],device,current,buckets), None
            if action == "recover":
                return self._recover(email,data["recovery"],device,current,buckets)
            return self._login(email, password, device, current, buckets)
        finally:
            _HASH_SLOTS.release()

    @staticmethod
    def _success(db, buckets):
        # No extra DB round trip after commit can prevent delivery of the
        # one-time response. Failed attempts keep their short-lived reservations.
        db.execute("DELETE FROM galpi_auth_limits WHERE bucket=?", (buckets[0],))
        db.execute("UPDATE galpi_auth_limits SET count=max(0,count-1) WHERE bucket=?", (buckets[1],))

    def _register(self, email, display_name, code, device, link, current, buckets, peer):
        try:
            if code is not None and not (self.otp and code.strip().startswith("join-")):
                self.archive.invite(code.strip(), self.db, peer)
        except HTTPException as exc:
            if exc.status_code == 429:
                raise AccountError(429, "too_many") from None
            if exc.status_code == 503:
                raise AccountError(503, "invite_unavailable") from None
            raise AccountError(403, "code") from None
        password = generate_password()
        verifier = _verifier(password)
        uid, now = secrets.token_hex(16), int(time.time())
        claim = None
        deliver = bool(self.mailer) and not self.otp
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            from .closed_models import allow_signup
            allow_signup(db)
            db.execute("DELETE FROM galpi_accounts WHERE first_login IS NULL AND temporary_until<=?", (now,))
            if db.execute("SELECT 1 FROM galpi_accounts WHERE email=?", (email,)).fetchone():
                raise AccountError(409, "registered")
            if self.otp:
                from .email_login import policy, write
                if "@" in email or link or policy(db)["mode"] != ("open" if code is None else "code"):
                    raise AccountError(403, "enrollment")
                if code and code.strip().startswith("join-"):
                    from .email_login import consume_signup
                    consume_signup(db, code.strip())
                write(db, "work.local-id." + uid, "1")
            if link:
                previous = _previous(db, device)
                if not previous:
                    raise AccountError(409, "original_browser")
                claim = access.key("claim", device + ":" + previous)
                if db.execute("SELECT 1 FROM galpi_accounts WHERE claim=?", (claim,)).fetchone():
                    raise AccountError(409, "link_pending")
            db.execute("""INSERT INTO galpi_accounts(email,display_name,workspace,verifier,created,signup_browser,
                          claim,temporary_until,delivering) VALUES(?,?,?,?,?,?,?,?,?)""",
                       (email, display_name, uid, verifier, now, access.key("signup", device), claim,
                        now + MAIL_AGE if deliver else None, int(deliver)))
            if self.mailer is None or self.otp:
                # Creation, opt-in migration and login are one transaction. The
                # generated password is not submitted back to the login endpoint.
                session = self._activate(db, email, device, current, verifier, uid)
                self._success(db, buckets)
                return dict(delivery="screen", email=email, password=password), session
        # Keep SMTP outside the write transaction. Failure never reveals a password
        # on screen or grants an unverified caller access to the pinned workspace.
        try:
            self.mailer(email, password)
        except Exception:
            with self.db() as db:
                db.execute("DELETE FROM galpi_accounts WHERE workspace=? AND delivering=1", (uid,))
            raise AccountError(503, "delivery") from None
        with self.db() as db:
            db.execute("UPDATE galpi_accounts SET delivering=0 WHERE workspace=?", (uid,))
            self._success(db, buckets)
        # A device marker lets the eventual recipient verify on this browser.
        # It confers no session or access to the pending account.
        return dict(delivery="email", email=email), (None, device, 0)

    def _login(self, email, password, device, current, buckets):
        with self.db() as db:
            row = db.execute("SELECT * FROM galpi_accounts WHERE email=?", (email,)).fetchone()
        if not _matches(row["verifier"] if row else None, password) or not row or row["delivering"]:
            raise AccountError(401, "credentials")
        new_password = generate_password() if row["temporary_until"] else None
        replacement = _verifier(new_password) if new_password else None
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self._activate(db, email, device, current, row["verifier"], row["workspace"], replacement)
            self._success(db, buckets)
        reply = dict(email=email)
        if new_password:
            reply["password"] = new_password
            reply["persistent"] = session[2] == REGISTERED_AGE
        return reply, session

    def _activate(self, db, email, device, current, verifier, workspace, replacement=None):
        now = int(time.time())
        # Recheck the exact row inside the write transaction, including on OTP consumption.
        match = db.execute("""SELECT * FROM galpi_accounts WHERE email=? AND verifier=?
                              AND workspace=? AND delivering=0""", (email, verifier, workspace)).fetchone()
        if not match or (match["temporary_until"] and match["temporary_until"] <= now):
            raise AccountError(401, "credentials")
        if self.otp and "@" not in email:
            from .email_login import read
            if (read(db, "work.local-id." + workspace) != "1" or read(db, "work.suspended." + workspace)
                    or match["claim"] is not None or match["temporary_until"] is not None):
                raise AccountError(401, "credentials")
        elif self.otp:
            from .email_login import read, root, trial_remaining
            remaining = trial_remaining(email)
            if (not remaining or root(workspace) or match["claim"] or match["temporary_until"]
                    or not match["first_login"] or read(db, "work.suspended." + workspace)
                    or read(db, "work.verified." + workspace)):
                raise AccountError(401, "credentials")
            token = secrets.token_urlsafe(32)
            age = min(LIMITED_LOGIN_AGE, remaining)
            self._issue(db, current, token, device, workspace, now, age)
            return token, device, age
        uid = _claim(db, device, match["claim"]) if match["claim"] else workspace
        db.execute("""UPDATE galpi_accounts SET workspace=?, first_login=coalesce(first_login,?),
                      claim=NULL,temporary_until=NULL,verifier=? WHERE email=?""",
                   (uid, now, replacement or verifier, email))
        shared.ensure(db, uid, self.models.for_workspace(db,uid))
        token = secrets.token_urlsafe(32)
        if match["first_login"] is None:
            from .experience import provision
            provision(db, uid)
        age = REGISTERED_AGE if match["signup_browser"] == access.key("signup", device) else login_age(now)
        self._issue(db, current, token, device, uid, now, age)
        return token, device, age

    @staticmethod
    def _issue(db, current, token, device, uid, now, age, binding=""):
        db.execute("""DELETE FROM settings WHERE name GLOB 'work.account-session.*'
                      AND (name=? OR CAST(substr(value,34) AS INTEGER)<=?)""", (current, now))
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                   (_session(token, device, binding), f"{uid}:{now + age}"))

    def _provision(self, email, workspace, device, current, buckets):
        # A live session on the registration device is required. Possession
        # of an email, device cookie or invitation by itself is insufficient.
        code="RK-"+generate_password()
        value=_verifier(code)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            uid=access.identify(db,current)
            if not uid or uid!=workspace or not db.execute("""SELECT 1 FROM galpi_accounts
                    WHERE workspace=? AND email=? AND signup_browser=? AND first_login IS NOT NULL""",
                    (uid,email,access.key("signup",device))).fetchone():
                raise AccountError(403,"original_browser")
            db.execute("INSERT OR REPLACE INTO galpi_recovery VALUES(?,?,?)",
                       (uid,value,int(time.time())))
            self._success(db,buckets)
        return dict(recovery=code)

    def _recover(self, email, proof, device, current, buckets):
        with self.db() as db:
            row=db.execute("""SELECT r.verifier AS proof,a.workspace,a.verifier FROM galpi_accounts a
                JOIN galpi_recovery r ON a.workspace=r.workspace WHERE a.email=?
                AND a.first_login IS NOT NULL AND a.delivering=0""",(email,)).fetchone()
        if not _matches(row["proof"] if row else None, proof) or not row:
            raise AccountError(401,"recovery")
        pw=generate_password()
        replacement=_verifier(pw)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            uid=row["workspace"]
            if not db.execute("DELETE FROM galpi_recovery WHERE workspace=? AND verifier=?",
                              (uid,row["proof"])).rowcount:
                raise AccountError(401,"recovery")
            db.execute("""DELETE FROM settings WHERE name GLOB 'work.account-session.*'
                          AND substr(value,1,33)=?""",(uid+":",))
            # Recovery transfers the trusted browser, not the workspace or its
            # grants. The one-use key, former password and sessions expire together.
            db.execute("UPDATE galpi_accounts SET signup_browser=? WHERE workspace=?",
                       (access.key("signup",device),uid))
            session=self._activate(db,email,device,current,row["verifier"],uid,replacement)
            self._success(db,buckets)
        return dict(email=email,password=pw,persistent=True),session

    def logout(self, name):
        if name:
            with self.db() as db:
                db.execute("DELETE FROM settings WHERE name=? AND name GLOB 'work.account-session.*'", (name,))
