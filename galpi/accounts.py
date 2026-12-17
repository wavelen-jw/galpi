"""Personal sign-in for the hosted Galpi site. No password or email enters a model library."""
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl
import string
import threading
import time
from email.message import EmailMessage
from pathlib import Path

from starlette.exceptions import HTTPException

from . import shared, web_access as access

COOKIE = "__Host-galpi-account"
MAIL_AGE = 30 * 60
LOGIN_AGE = 8 * 3600
REGISTERED_AGE = access.DEVICE_AGE
# Four groups of five unambiguous, independently random characters.
_ALPHABET = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1Il")
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_LOCAL = re.compile(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_HASH_SLOTS = threading.BoundedSemaphore(2)


class AccountError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def address(value):
    if not isinstance(value, str) or not value.isascii():
        raise AccountError(400, "email")
    email = value.strip(" ").lower()
    local, _, domain = email.partition("@")
    if (len(email) > 254 or len(local) > 64 or not _LOCAL.fullmatch(local) or "." not in domain
            or not all(_LABEL.fullmatch(label) for label in domain.split("."))):
        raise AccountError(400, "email")
    return email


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


def _session(token, device):
    if _TOKEN.fullmatch(token) and _TOKEN.fullmatch(device):
        return access.key("account-session", token + ":" + device)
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


class MailDelivery:
    """Explicit opt-in only. Send a short-lived first-login password over authenticated TLS."""
    def __init__(self, host, port, sender, user, password_file):
        if not host or not sender or not (1 <= port <= 65535) or bool(user) != bool(password_file):
            raise ValueError("invalid_galpi_mail_configuration")
        try:
            self.sender = address(sender)
        except AccountError:
            raise ValueError("invalid_galpi_mail_configuration") from None
        self.host, self.port = host, port
        self.user, self.password_file = user, password_file

    @classmethod
    def configured(cls):
        mode = os.getenv("GALPI_ACCOUNT_DELIVERY", "screen")
        if mode == "screen":
            return None
        if mode != "smtp":
            raise ValueError("invalid_galpi_account_delivery")
        return cls(os.getenv("GALPI_SMTP_HOST"), int(os.getenv("GALPI_SMTP_PORT", "465")),
                   os.getenv("GALPI_SMTP_FROM"), os.getenv("GALPI_SMTP_USER"),
                   os.getenv("GALPI_SMTP_PASSWORD_FILE"))

    def __call__(self, email, password):
        message = EmailMessage()
        message["From"], message["To"] = self.sender, email
        message["Subject"] = "갈피 첫 로그인 안내"
        message.set_content(f"갈피 임시 비밀번호는 {password} 입니다.\n\n"
                            f"{MAIL_AGE // 60}분 안에 갈피에서 로그인해 주세요. "
                            "첫 로그인 화면에 새 비밀번호가 한 번 표시됩니다.\n"
                            "직접 가입하지 않으셨다면 이 메일을 무시해 주세요.")
        with smtplib.SMTP_SSL(self.host, self.port, context=ssl.create_default_context(), timeout=12) as smtp:
            if self.user:
                smtp.login(self.user, Path(self.password_file).read_text().rstrip("\r\n"))
            smtp.send_message(message, from_addr=self.sender, to_addrs=[email])


class Accounts:
    """Use the existing work database. Model libraries are linked only after authentication."""
    def __init__(self, db, archive, models, *, mailer=None):
        from . import daily
        self.db, self.archive, self.models, self.mailer = db, archive, models, mailer
        with db() as conn:
            conn.executescript(shared.SCHEMA + daily.SCHEMA)
            conn.execute("""CREATE TABLE IF NOT EXISTS galpi_accounts(
                email TEXT PRIMARY KEY, workspace TEXT NOT NULL UNIQUE, verifier TEXT NOT NULL,
                created INTEGER NOT NULL, signup_browser TEXT NOT NULL, first_login INTEGER,
                claim TEXT, temporary_until INTEGER,
                delivering INTEGER NOT NULL DEFAULT 0)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS galpi_recovery(
                workspace TEXT PRIMARY KEY, verifier TEXT NOT NULL, created INTEGER NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS galpi_auth_limits(
                bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, until INTEGER NOT NULL)""")

    def session(self, token, device):
        return _session(token, device)

    def describe(self, name, device):
        renew = False
        with self.db() as db:
            uid = access.identify(db, name) if name else None
            email = None
            if uid:
                row = db.execute("""SELECT email,signup_browser,value FROM galpi_accounts
                                    JOIN settings ON name=? AND substr(value,1,33)=workspace||':'
                                    WHERE workspace=? AND first_login IS NOT NULL""",
                                 (name, uid)).fetchone()
                if row:
                    email = row["email"]
                    shared.ensure(db, uid, self.models)
                    now = int(time.time())
                    expires = int(row["value"].partition(":")[2])
                    if (row["signup_browser"] == access.key("signup", device)
                            and now < expires <= now + REGISTERED_AGE - 86400):
                        # Only a still-valid login can slide its own expiry. A device
                        # marker by itself must never restore a logged-out session.
                        renew = bool(db.execute(
                            "UPDATE settings SET value=? WHERE name=? AND value=?",
                            (f"{uid}:{now + REGISTERED_AGE}", name, row["value"])).rowcount)
            return dict(workspace=uid if email else None, email=email,
                        previous=not email and bool(_previous(db, device)),
                        delivery="email" if self.mailer else "screen",
                        **({"signupDevice":row["signup_browser"]==access.key("signup",device)}
                            if email else {})), renew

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
                    ON CONFLICT(bucket) DO UPDATE SET count=count+1 WHERE count<?""",
                                     (bucket, now + 300, limit))
                if not updated.rowcount:
                    raise AccountError(429, "too_many")
        return buckets

    def handle(self, action, data, device, current, peer):
        if not isinstance(data, dict):
            raise AccountError(400, "request")
        email = address(data.get("email"))
        if action == "register":
            if set(data) - {"email", "code", "link"} or not isinstance(data.get("link", False), bool):
                raise AccountError(400, "request")
            code = data.get("code")
            if not isinstance(code, str) or not 1 <= len(code) <= 128 or re.search(r"[\ud800-\udfff]", code):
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
                return self._register(email, code, device, data.get("link", False), current, buckets)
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

    def _register(self, email, code, device, link, current, buckets):
        try:
            self.archive.grant(code.strip())  # Invitation only. No archive grant issued to the browser.
        except HTTPException:
            raise AccountError(403, "code") from None
        password = generate_password()
        verifier = _verifier(password)
        uid, now = secrets.token_hex(16), int(time.time())
        claim = None
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM galpi_accounts WHERE first_login IS NULL AND temporary_until<=?", (now,))
            if db.execute("SELECT 1 FROM galpi_accounts WHERE email=?", (email,)).fetchone():
                raise AccountError(409, "registered")
            if link:
                previous = _previous(db, device)
                if not previous:
                    raise AccountError(409, "original_browser")
                claim = access.key("claim", device + ":" + previous)
                if db.execute("SELECT 1 FROM galpi_accounts WHERE claim=?", (claim,)).fetchone():
                    raise AccountError(409, "link_pending")
            db.execute("""INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser,
                          claim,temporary_until,delivering) VALUES(?,?,?,?,?,?,?,?)""",
                       (email, uid, verifier, now, access.key("signup", device), claim,
                        now + MAIL_AGE if self.mailer else None, int(bool(self.mailer))))
            if not self.mailer:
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
        uid = _claim(db, device, match["claim"]) if match["claim"] else workspace
        db.execute("""UPDATE galpi_accounts SET workspace=?, first_login=coalesce(first_login,?),
                      claim=NULL,temporary_until=NULL,verifier=? WHERE email=?""",
                   (uid, now, replacement or verifier, email))
        shared.ensure(db, uid, self.models)
        db.execute("""DELETE FROM settings WHERE name GLOB 'work.account-session.*'
                      AND (name=? OR CAST(substr(value,34) AS INTEGER)<=?)""", (current, now))
        token = secrets.token_urlsafe(32)
        age = REGISTERED_AGE if match["signup_browser"] == access.key("signup", device) else LOGIN_AGE
        db.execute("INSERT INTO settings(name,value) VALUES(?,?)",
                   (_session(token, device), f"{uid}:{now + age}"))
        return token, device, age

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
