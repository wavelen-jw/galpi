"""Server-only NAVER WORKS member credentials and HTTPS transport for Mail."""

from dataclasses import dataclass
from http.client import HTTPSConnection, HTTPException as ProtocolError
from importlib import import_module
import json
import re
import os
from pathlib import Path
import secrets
import ssl
import stat
import time
from urllib.parse import urlencode, urlsplit

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, Response

from .backend.extraction import MAX_UPLOAD
from .backend.store import now, dump, digest
from .collection_works import WorksError
from .web_access import identify

CALLBACK = "/work/collections/works/callback"
COOKIE = "__Host-galpi-works"
LOGIN = "네이버웍스에 다시 연결하세요. 이전 제출본은 유지됩니다."
LIMIT = "네이버웍스 요청 한도에 도달했습니다. 잠시 후 자동으로 다시 확인합니다."
UNAVAILABLE = "네이버웍스 연결이 중단됐습니다. 미확인 메일을 다시 확인합니다."


class Interrupted(WorksError):
    """Stop the current scan, keeping all pending mail."""


class Rejected(Interrupted):
    """The server rejected an authorization or refresh grant."""


class Limited(Interrupted):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(LIMIT)


@dataclass(frozen=True, repr=False)
class Settings:
    client_id: str
    client_secret: str
    key: str
    redirect_uri: str
    environment: str = "commercial"
    authorize_url: str = "https://auth.worksmobile.com/oauth2/v2.0/authorize"
    token_url: str = "https://auth.worksmobile.com/oauth2/v2.0/token"
    mail_url: str = "https://www.worksapis.com/v1.0/users/me/mail"
    bigfile_url: str = "https://bigfile.mail.worksmobile.com/download"
    revoke_url: str = ""
    ca: str | None = None

    @property
    def namespace(self):
        return digest(
            dump(
                [
                    self.environment,
                    self.client_id,
                    self.redirect_uri,
                    self.authorize_url,
                    self.token_url,
                    self.mail_url,
                    self.bigfile_url,
                    self.revoke_url,
                ]
            ).encode()
        )

    def cipher(self):
        return import_module("cryptography.fernet").Fernet(self.key.encode())

    def seal(self, owner, payload):
        return self.cipher().encrypt(dump([self.namespace, owner, payload]).encode()).decode()

    def unseal(self, owner, ciphertext):
        try:
            env, account, payload = json.loads(self.cipher().decrypt(ciphertext.encode()))
            if (self.namespace, owner) == (env, account):
                return payload
        except (AttributeError, TypeError, ValueError, import_module("cryptography.fernet").InvalidToken):
            pass
        raise Interrupted(LOGIN)


def settings(host=None):
    if "GALPI_WORKS_GOV_FILE" in os.environ:
        raise Interrupted(LOGIN)
    try:
        with Path(os.environ["GALPI_COLLECTION_WORKS_FILE"]).open("r", encoding="utf-8") as stream:
            mode = os.fstat(stream.fileno()).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise ValueError
            config = Settings(**json.load(stream))
        for url in (
            config.authorize_url,
            config.token_url,
            config.mail_url,
            config.bigfile_url,
            config.revoke_url or config.token_url,
            config.redirect_uri,
        ):
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.port == 0
                or parsed.netloc.endswith(":")
                or parsed.username is not None
                or parsed.query
                or parsed.fragment
                or not parsed.path.startswith("/")
                or "\\" in url
                or any(c.isspace() for c in url)
            ):
                raise ValueError
        if (
            not config.client_id
            or not config.client_secret
            or not config.environment
            or parsed.path != CALLBACK
            or (host and config.redirect_uri != host + CALLBACK)
        ):
            raise ValueError
        config.cipher()
        return config
    except (
        ImportError,
        KeyError,
        OSError,
        ValueError,
        TypeError,
        AttributeError,
        RecursionError,
    ):
        raise Interrupted(LOGIN) from None


def _retry_seconds(value: str) -> int:
    # Bound the persisted mailbox pause to one day, even for oversized
    # provider counters. Avoid converting arbitrary-length decimal strings.
    value = value.strip()
    if not value.isascii() or not value.isdecimal():
        return 60
    digits = value.lstrip("0") or "0"
    return 86400 if len(digits) > 5 else min(86400, max(1, int(digits)))


def request(config, url, *, params=None, form=None, token=None, binary=False, mail=None, payload=None, statuses=(200,),
            method=None, location=False, expect_json=False) -> dict | bytes:
    """Never forward Authorization, form secrets or file capabilities through a redirect or proxy."""
    parsed = urlsplit(url)
    path = parsed.path + ("?" + urlencode(params) if params else "")
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if mail is not None or payload is not None:
        headers["Content-Type"] = "application/json"
    if form:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    try:
        from . import works_government as gov
        conn = gov.connection(config, parsed) if isinstance(config, gov.Government) else HTTPSConnection(
            parsed.hostname,
            parsed.port,
            timeout=15,
            context=ssl.create_default_context(cafile=config.ca),
        )
        try:
            conn.request(
                method or ("POST" if form or mail is not None or payload is not None else "GET"),
                path,
                json.dumps(mail if mail is not None else payload).encode()
                if mail is not None or payload is not None else urlencode(form) if form else None,
                headers,
            )
            response = conn.getresponse()
            status = response.status
            if status == 429:
                delay = response.getheader("Retry-After") or response.getheader("RateLimit-Reset") or "60"
                raise Limited(_retry_seconds(delay))
            if (status == 403 and token and isinstance(config, gov.Government)):
                raise Interrupted(LOGIN)
            if (status == 401 and token) or (form and status in (400, 401, 403)):
                raise Rejected(LOGIN)
            if mail is not None:
                if status == 202:
                    return {}
                if 400 <= status < 500 and status != 408:
                    raise WorksError("발송 거절")
                raise Interrupted(UNAVAILABLE)
            if location:
                if status!=302 or not response.getheader("Location"):
                    raise Interrupted(UNAVAILABLE)
                return dict(location=response.getheader("Location"))
            if method and status in statuses:
                return {"accepted":True}
            if payload is not None and status in statuses and status != 200 and not expect_json:
                return {"accepted": True}
            if status == 204 and not method and not form and not binary and payload is None:
                return {"mails": []}
            if status not in statuses:
                if status >= 500 or form:
                    raise Interrupted(UNAVAILABLE)
                raise WorksError("메일이나 첨부를 불러오지 못했습니다.")
            limit = MAX_UPLOAD if binary else 2 * MAX_UPLOAD
            data = response.read(limit + 1)
            if len(data) > limit:
                raise WorksError("첨부 또는 메일의 크기를 확인하세요.")
            if binary:
                return data
            if form and "token_type_hint" in form:
                return {}
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError
            return result
        finally:
            conn.close()
    except (OSError, ProtocolError, ValueError, RecursionError, OverflowError):
        raise Interrupted(UNAVAILABLE) from None


def scopes(value):
    if not isinstance(value, str):
        raise Rejected(LOGIN)
    return set(value.replace(",", " ").split())


def exchange(config, expected="mail.read", **grant):
    from . import works_government as gov
    if isinstance(config, gov.Government):
        return gov.exchange(config, expected)
    answer = request(
        config,
        config.token_url,
        form=dict(client_id=config.client_id, client_secret=config.client_secret, **grant),
    )
    try:
        if not isinstance(answer, dict):
            raise ValueError
        lifetime = answer["expires_in"]
        if not isinstance(lifetime, (str, int)) or not str(lifetime).isdecimal():
            raise ValueError
        access = answer["access_token"]
        refresh = answer.get("refresh_token") or grant.get("refresh_token")
        if (
            scopes(answer.get("scope", expected)) != scopes(expected)
            or str(answer.get("token_type", "bearer")).lower() != "bearer"
            or not all(isinstance(s, str) and s and s.isprintable() for s in (access, refresh))
            or int(lifetime) <= 0
        ):
            raise ValueError
        return dict(access=access, refresh=refresh, scope=expected, expires=now() + int(lifetime))
    except (KeyError, TypeError, ValueError, OverflowError):
        raise Rejected(LOGIN) from None


def revoke(config, workspace, sealed):
    from .works_government import Government
    if isinstance(config, Government):
        return True  # Local grant destroyed. JWT tokens have no refresh grant.
    if not sealed:
        return True
    try:
        token = config.unseal(workspace, sealed)["refresh"]
        request(
            config,
            config.revoke_url or config.token_url.rsplit("/", 1)[0] + "/revoke",
            form=dict(
                client_id=config.client_id,
                client_secret=config.client_secret,
                token=token,
                token_type_hint="refresh_token",
            ),
        )
        return True
    except WorksError:
        return False


def grant_row(db, key):
    return db.execute(
        "SELECT * FROM collection_works_grants WHERE workspace=? AND environment=?", key
    ).fetchone()


def login_step(db, workspace, environment, login):
    if not login:
        return ""
    row = db.execute(
        """SELECT ticket, pending IS NOT NULL, expires FROM collection_works_state
        WHERE workspace=? AND environment=? AND login=?""",
        (workspace, environment, digest(login.encode())),
    ).fetchone()
    if not row:
        return ""
    ticket, received, expires = row
    remaining = expires - now()
    if remaining <= 0:
        return "expired" if remaining > -90 else ""
    # Only state and receipt hashes are redeemable. After consumption, a tagged
    # random claim tracks this attempt without retaining a usable credential.
    phase = ticket.partition(":")[0]
    if phase in ("exchange", "rejected", "failed"):
        return phase
    return "returned" if received else "waiting"


def status(store, workspace, host, login=""):
    from . import works_government as gov
    try:
        config = gov.resolve(store, workspace, host)
    except Interrupted:
        return dict(available=False, connected=False, generation="", reauth=False)
    with store.db() as db:
        row = grant_row(db, (workspace, config.namespace))
        step = login_step(db, workspace, config.namespace, login)
    connected = can_send = contacts = directory = False
    if row and row["sealed"]:
        try:
            rights = scopes(config.unseal(workspace, row["sealed"]).get("scope", "mail.read"))
            can_send = "mail" in rights
            contacts = "contact.read" in rights
            directory = "directory.read" in rights
            connected = True
        except Interrupted:
            pass
    return dict(
        available=True,
        **(dict(delegated=True, features=list(config.features), sync=config.sync_allowed,
                dispatch=config.dispatch_allowed, allowSend="mail" in config.allowed,
                allowContacts="contact.read" in config.allowed) if isinstance(config, gov.Government) else {}),
        connected=connected, canSend=can_send, canReadContacts=contacts, canReadDirectory=directory,
        generation=row["generation"] if row else "",
        reauth=bool(row and not connected),
        step=step,
    )


def disconnect(store, workspace, host):
    from .works_government import resolve
    config = resolve(store, workspace, host)
    key = workspace, config.namespace
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = grant_row(db, key)
        db.execute(
            "DELETE FROM collection_works_state WHERE workspace=? AND environment=?",
            key,
        )
        db.execute(
            "DELETE FROM collection_works_grants WHERE workspace=? AND environment=?",
            key,
        )
    return not row or revoke(config, workspace, row["sealed"])


SCOPES = {
    "directory": "mail.read contact.read directory.read", "directorysend": "mail contact.read directory.read",
    "read": "mail.read", "send": "mail",
    "contacts": "mail.read contact.read", "both": "mail contact.read",
}


def begin(store, workspace, login, host, send=False, contacts=False, directory=False, consent=False):
    from . import works_government as gov
    config = gov.resolve(store, workspace, host)
    if isinstance(config, gov.Government):
        if directory or not consent:
            raise Interrupted(LOGIN)
        return gov.connect(store, workspace, login, config, send, contacts)
    if send or contacts or directory:
        current = status(store, workspace, host)
        directory = directory or current.get("canReadDirectory", False)
        send = send or current.get("canSend", False)
        contacts = contacts or current.get("canReadContacts", False)
    mode = ("both" if send else "contacts") if contacts else ("send" if send else "read")
    if directory:
        mode="directorysend" if send else "directory"
    state = mode + "_" + secrets.token_urlsafe(32)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM collection_works_state WHERE expires<=? OR (workspace=? AND environment=?)",
            (now(), workspace, config.namespace),
        )
        db.execute(
            """INSERT INTO collection_works_state(ticket,workspace,environment,login,expires)
                   VALUES(?,?,?,?,?)""",
            (
                digest(state.encode()),
                workspace,
                config.namespace,
                digest(login.encode()),
                now() + 600,
            ),
        )
    return {
        "url": config.authorize_url
        + "?"
        + urlencode(
            dict(
                client_id=config.client_id,
                redirect_uri=config.redirect_uri,
                scope=SCOPES[mode],
                response_type="code",
                state=state,
            )
        )
    }


def land(store, host, query):
    # Strict session cookies do not accompany a cross-site navigation. Replace state immediately
    # with a fresh HttpOnly handle, then verify the initiating login on a same-origin POST.
    config = settings(host)
    ticket = digest(query["state"].encode())
    receipt = secrets.token_urlsafe(32)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT workspace FROM collection_works_state
            WHERE ticket=? AND environment=? AND expires>? AND pending IS NULL""",
            (ticket, config.namespace, now()),
        ).fetchone()
        if not row:
            raise HTTPException(403)
        if not query.get("code") or "error" in query:
            db.execute(
                "UPDATE collection_works_state SET ticket=?,expires=? WHERE ticket=?",
                ("rejected:" + secrets.token_hex(32), now() + 90, ticket),
            )
            return failed()
        db.execute(
            "UPDATE collection_works_state SET ticket=?,pending=?,expires=? WHERE ticket=?",
            (
                digest(receipt.encode()),
                config.seal(row[0], [query["code"], SCOPES.get(query["state"].partition("_")[0], "mail.read")]),
                now() + 90,
                ticket,
            ),
        )
    response = HTMLResponse(
        '<!doctype html><meta charset="utf-8"><title>네이버웍스 연결</title>'
        '<body>연결을 확인하고 있습니다.<script src="' + CALLBACK + '.js"></script></body>'
    )
    response.set_cookie(COOKIE, receipt, max_age=90, secure=True, httponly=True, samesite="strict")
    return response


def finish(store, host, login, receipt):
    config = settings(host)
    ticket = digest(receipt.encode())
    claim = "exchange:" + secrets.token_hex(32)
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT * FROM collection_works_state
            WHERE ticket=? AND environment=? AND login=? AND expires>? AND pending IS NOT NULL""",
            (ticket, config.namespace, digest(login.encode()), now()),
        ).fetchone()
        if not row or not login or identify(db, login) != row["workspace"]:
            raise HTTPException(403)
        workspace = row["workspace"]
        db.execute(
            "UPDATE collection_works_state SET ticket=?,pending=NULL WHERE ticket=?",
            (claim, ticket),
        )
    try:
        pending = config.unseal(workspace, row["pending"])
        code, expected = pending if isinstance(pending, list) else (pending, False)
        if isinstance(expected, bool):  # callbacks already in progress before the upgrade
            expected = "mail" if expected else "mail.read"
        token = exchange(
            config,
            grant_type="authorization_code",
            redirect_uri=config.redirect_uri,
            code=code, expected=expected,
        )
    except WorksError:
        with store.db() as db:
            db.execute(
                "UPDATE collection_works_state SET ticket=?,expires=? WHERE ticket=?",
                ("failed:" + secrets.token_hex(32), now() + 90, claim),
            )
        raise
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        ok = db.execute(
            "DELETE FROM collection_works_state WHERE ticket=? AND expires>?",
            (claim, now()),
        ).rowcount
        if ok and identify(db, login) == workspace:
            key = workspace, config.namespace
            old = grant_row(db, key)
            db.execute(
                "DELETE FROM collection_works_grants WHERE workspace=? AND environment=?",
                key,
            )
            db.execute(
                """INSERT INTO collection_works_grants(workspace,environment,generation,sealed)
                          VALUES(?,?,?,?)""",
                (*key, secrets.token_hex(16), config.seal(workspace, token)),
            )
        else:
            raise HTTPException(403)
    if old:
        revoke(config, workspace, old["sealed"])
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return response


def failed():
    return HTMLResponse(
        '<meta charset="utf-8"><body data-error>연결을 확인할 수 없습니다. 온편집에서 다시 연결하세요.'
        '<script src="' + CALLBACK + '.js"></script></body>',
        status_code=403,
    )


def callback(store, host, req, login):
    if req.method == "GET" and req.url.path == CALLBACK + ".js":
        return Response(
            """
history.replaceState(null,"",location.pathname);
if(!document.body.hasAttribute("data-error")) fetch(location.pathname,{method:"POST",credentials:"same-origin"}).then(r=>{
  if(!r.ok) throw Error();
  document.body.textContent="네이버웍스 연결을 마쳤습니다. 창을 닫아 주세요.";
  window.close();
}).catch(()=>{document.body.textContent="연결하지 못했습니다. 온편집에서 다시 연결하세요.";});
""",
            media_type="application/javascript",
        )
    if req.url.path != CALLBACK:
        raise HTTPException(404)
    try:
        if req.method == "GET":
            return land(store, host, req.scope.pop("galpi.works_query"))
        if req.method == "POST":
            return finish(store, host, login, req.cookies.get(COOKIE, ""))
    except (WorksError, KeyError, HTTPException):
        return failed()
    raise HTTPException(405)


class Session:
    """One authorization generation per operation, including every page and attachment."""

    def __init__(self, store, workspace):
        from .works_government import resolve
        self.config = resolve(store, workspace)
        self.store = store
        self.key = workspace, self.config.namespace
        with store.db() as db:
            row = grant_row(db, self.key)
        if not row or not row["sealed"]:
            raise Interrupted(LOGIN)
        self.generation = row["generation"]

    def check(self, db):
        from . import works_government as gov
        if (isinstance(self.config, gov.Government) or gov.enabled()) and gov.resolve(
                self.store, self.key[0], db=db) != self.config:
            raise Interrupted(LOGIN)
        row = grant_row(db, self.key)
        if not row or not row["sealed"] or row["generation"] != self.generation:
            raise Interrupted(LOGIN)
        return row

    def pause(self, seconds):
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            due = now() + seconds
            db.execute(
                """UPDATE collection_works_grants SET retry_at=? WHERE workspace=? AND environment=?
                AND generation=? AND retry_at<?""",
                (due, *self.key, self.generation, due),
            )

    def access(self, rejected=None):
        # Claim a short refresh lease before doing network I/O. Never hold the site's writer lock
        # across the token request. Other jobs, workers and open tabs reuse the rotated grant.
        renewal = secrets.token_hex(16)
        end = time.monotonic() + 20
        while True:
            with self.store.db() as db:
                row = self.check(db)
            if row["retry_at"] > now():
                raise Interrupted(LIMIT)
            value = self.config.unseal(self.key[0], row["sealed"])
            if value["access"] != rejected and value["expires"] > now() + 15:
                return value["access"]
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute(
                    """UPDATE collection_works_grants SET renewal=?,renew_by=?
                    WHERE workspace=? AND environment=? AND generation=? AND sealed=?
                    AND (renewal IS NULL OR renew_by<=?)""",
                    (
                        renewal,
                        now() + 30,
                        *self.key,
                        self.generation,
                        row["sealed"],
                        now(),
                    ),
                ).rowcount:
                    break
            if time.monotonic() > end:
                raise Interrupted(UNAVAILABLE)
            time.sleep(0.1)
        sealed = row["sealed"]
        try:
            value = exchange(self.config, expected=value.get("scope", "mail.read"), grant_type="refresh_token", refresh_token=value.get("refresh", ""))
            sealed = self.config.seal(self.key[0], value)
        except Rejected:
            sealed = None
            raise
        except Limited as exc:
            self.pause(exc.seconds)
            raise
        finally:
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                saved = db.execute(
                    """UPDATE collection_works_grants SET sealed=?,renewal=NULL,renew_by=NULL
                    WHERE workspace=? AND environment=? AND generation=? AND renewal=?""",
                    (sealed, *self.key, self.generation, renewal),
                ).rowcount
        if not saved:
            raise Interrupted(LOGIN)
        with self.store.db() as db:
            self.check(db)
        return value["access"]

    def get(self, path, params=None, *, directory=False):
        base = self.config.mail_url
        if directory:
            if not base.endswith("/mail") or not (path in ("/contacts", "/contact-tags","/users","/groups") or re.fullmatch(r"/groups/[A-Za-z0-9._-]+/members",path)):
                raise Interrupted(UNAVAILABLE)
            if path in ("/contacts", "/contact-tags"):
                base = base.removesuffix("/mail")
            elif base.endswith("/users/me/mail"):
                base = base.removesuffix("/users/me/mail")
            else:
                raise Interrupted(UNAVAILABLE)
        token = self.access()
        for attempt in range(2):
            try:
                data = request(self.config, base + path, params=params, token=token)
                with self.store.db() as db:
                    self.check(db)
                return data
            except Limited as exc:
                self.pause(exc.seconds)
                if attempt or exc.seconds > 2:
                    raise
                time.sleep(exc.seconds)
                token = self.access()
            except Rejected:
                if attempt:
                    raise
                token = self.access(rejected=token)
        raise Interrupted(UNAVAILABLE)

    def bigfile(self, fid):
        if not self.config.bigfile_url:
            raise Interrupted("대용량 링크 첨부는 지원하지 않습니다. 원본 파일을 직접 등록하세요.")
        self.access()
        try:
            data = request(self.config, self.config.bigfile_url, params={"fid": fid}, binary=True)
        except Limited as exc:
            self.pause(exc.seconds)
            raise
        with self.store.db() as db:
            self.check(db)
        return data
