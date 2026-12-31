"""Government WORKS. Trust roots, application credentials and identity bindings stay on the server."""
from dataclasses import dataclass, replace
from http.client import HTTPSConnection, HTTPException
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
from urllib.parse import quote, urlsplit

from .backend.store import digest, dump, now
from . import works_auth as auth

FILE = "GALPI_WORKS_GOV_FILE"
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
INVALID = "정부용 네이버웍스 설정과 기관 계정 매핑을 확인하세요."
EMAIL = re.compile(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[a-zA-Z]{2,}")


def enabled():
    return FILE in os.environ


def _read(path):
    if path.is_symlink():
        raise ValueError
    with path.open("rb") as f:
        mode = os.fstat(f.fileno()).st_mode
        if not stat.S_ISREG(mode) or mode & 0o077:
            raise ValueError
        value = f.read(2**20 + 1)
        if not value or len(value) > 2**20:
            raise ValueError
        return value


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


@dataclass(frozen=True, repr=False)
class Government(auth.Settings):
    org: str = ""
    ref: str = ""
    stamp: str = ""
    service: str = ""
    signing: bytes = b""
    pins: tuple = ()
    members: tuple = ()
    allowed: tuple = ()
    member: str = ""
    trust: bytes = b""
    options: dict | None = None
    features: tuple = ()
    application: tuple = ()
    on_ids: tuple = ()

    @property
    def sync_allowed(self):
        return not self.options or "sync" in self.features

    @property
    def dispatch_allowed(self):
        return self.sync_allowed and (not self.options or "dispatch" in self.features)

    def seal(self, owner, payload):
        return super().seal(owner, dict(payload, binding=self.stamp))

    def unseal(self, owner, ciphertext):
        value = super().unseal(owner, ciphertext)
        if value.get("binding") != self.stamp:
            raise auth.Interrupted(auth.LOGIN)
        return value

    @property
    def namespace(self):
        return namespace_prefix(self.org) + digest(dump([self.org, self.ref, self.environment, self.client_id,
                                     self.token_url, self.mail_url, self.service]).encode())


def namespace_prefix(org):
    return "gov-" + digest(org.encode()) + "-"


def profiles(org, origin, organizations):
    """Return only the operator's approved profiles. No implicit commercial defaults."""
    try:
        if (not org or not origin.startswith("https://") or
                (os.getenv("GALPI_CONNECTORS_MODE") != "closed" and os.getenv("GALPI_AUTH_MODE") != "institution")):
            raise ValueError
        path = Path(os.environ[FILE])
        if not path.is_absolute():
            raise ValueError
        data = json.loads(_read(path), object_pairs_hook=_unique)
        if data["origin"] != origin or data.keys() != {"origin", "key", "profiles"}:
            raise ValueError
        if not isinstance(data["profiles"], list):
            raise ValueError
        result = {}
        identities = {}
        for row in data["profiles"]:
            for uid, email in row.get("members", {}).items():
                if identities.setdefault(email.lower(), (row["org"], uid)) != (row["org"], uid):
                    raise ValueError
            if row["org"] != org:
                continue
            ref = row["ref"]
            if (not re.fullmatch("[a-z][a-z0-9_-]{0,63}", ref) or ref in result
                    or row["environment"] not in ("alpha", "production")):
                raise ValueError
            def local(filename):
                if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,127}", filename):
                    raise ValueError
                return _read(path.parent / filename)

            signing = local(row["private_key_file"])
            secret = local(row["secret_file"]).decode().strip()
            trust = local(row["ca_file"]) if "ca_file" in row else b""
            if (not secret or not secret.isprintable() or not isinstance(row["client_id"],str)
                    or not row["client_id"].strip() or not EMAIL.fullmatch(row["service_account"])):
                raise ValueError
            for host in (row["auth_host"], row["api_host"]):
                if not re.fullmatch(r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", host):
                    raise ValueError
            pins = tuple(row["ips"])
            if (len(pins) != 3 or len(set(pins)) != 3
                    or not all(isinstance(ip, str) and any(IPv4Address(ip) in net for net in PRIVATE) for ip in pins)):
                raise ValueError
            allowed = row["permissions"]
            if (not isinstance(allowed, list) or "mail.read" not in allowed
                    or set(allowed) - {"mail.read", "mail", "contact.read"}):
                raise ValueError
            members = []
            for uid, email in row.get("members", {}).items():
                if not EMAIL.fullmatch(email) or organizations.get(uid) != org:
                    raise ValueError
                members.append((uid, email))
            from .works_features import validate
            options, application, on_ids = validate(row, organizations, org, local)
            if not members and not on_ids:
                raise ValueError
            if set(dict(on_ids)) & set(dict(members)):
                raise ValueError
            binding = [origin,row,digest(signing),digest(secret.encode()),digest(trust),data["key"]]
            if application:
                binding.append([digest(part if isinstance(part,bytes) else part.encode()) for part in application])
            stamp = digest(dump(binding).encode())
            profile = Government(row["client_id"], secret, data["key"], origin + auth.CALLBACK,
                environment=row["environment"], authorize_url="", bigfile_url="",
                token_url="https://" + row["auth_host"] + "/oauth2/v2.0/token",
                mail_url="https://" + row["api_host"] + "/v1.0/users/",
                org=org, ref=ref, stamp=stamp, service=row["service_account"], signing=signing,
                pins=pins, members=tuple(members), allowed=tuple(allowed), trust=trust,
                options=options, application=application, on_ids=on_ids)
            profile.cipher()
            result[ref] = profile
        return result
    except Exception:
        raise auth.Interrupted(INVALID) from None


def tls_context(trust):
    ctx = ssl.create_default_context(cadata=trust.decode("ascii") if trust else None)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def inspect_profiles(origin, organizations, mapped):
    try:
        source = json.loads(_read(Path(os.environ[FILE])), object_pairs_hook=_unique)
        groups = {row["org"] for row in source["profiles"]}
        if not groups or not groups <= mapped:
            raise ValueError
        approved = [p for org in groups for p in profiles(org, origin, organizations).values()]
        for profile in approved:
            assertion(profile)
            if profile.application:
                from .works_features import general
                assertion(general(profile))
            tls_context(profile.trust)
        return dict(worksProfiles=len(approved), worksAccounts=len({uid for p in approved for uid, _ in p.members+p.on_ids}))
    except Exception:
        raise ValueError("invalid_GALPI_WORKS_GOV_FILE") from None


class Pinned(HTTPSConnection):
    """Use the approved address while retaining the HTTPS host for SNI and validation."""
    def __init__(self, host, ip, trust):
        ctx = tls_context(trust)
        super().__init__(host, timeout=5, context=ctx)
        self.ip = ip
        self.tls = ctx

    def connect(self):
        with socket.create_connection((self.ip, 443), self.timeout) as raw:
            self.sock = self.tls.wrap_socket(raw, server_hostname=self.host)


def connection(config, parsed):
    if parsed.hostname not in (urlsplit(config.mail_url).hostname, urlsplit(config.token_url).hostname):
        raise auth.Interrupted(INVALID)
    # Only retry the TLS handshake. Never replay a message after writing any bytes.
    for ip in secrets.SystemRandom().sample(config.pins, len(config.pins)):
        conn = Pinned(parsed.hostname, ip, config.trust)
        try:
            conn.connect()
            return conn
        except OSError:
            conn.close()
    raise auth.Interrupted(auth.UNAVAILABLE)


def assertion(config):
    from importlib import import_module
    stamp = now()
    claims = dict(iss=config.client_id, sub=config.service, iat=stamp, exp=stamp+300)
    if config.member:
        claims["delegated_user"] = config.member
    try:
        return import_module("jwt").encode(claims, config.signing, algorithm="RS256")
    except Exception:
        raise auth.Interrupted("서비스 계정의 RSA 개인 키를 확인하세요.") from None


def diagnose(config):
    assertion(config)
    for name, url in [("인증", config.token_url), ("API", config.mail_url)]:
        for ip in config.pins:
            try:
                conn = Pinned(urlsplit(url).hostname, ip, config.trust)
                try:
                    conn.connect()
                finally:
                    conn.close()
            except (OSError, ValueError, HTTPException):
                raise auth.Interrupted(name + " 서버의 443 허용 경로와 TLS 인증서를 확인하세요.") from None


def current(db, org) -> dict:
    row = db.execute("SELECT value FROM settings WHERE name=?", ("works.gov."+digest(org.encode()),)).fetchone()
    return json.loads(row[0]) if row else dict(revision=0, enabled=False)


def resolve(store, uid, host=None, db=None):
    if not enabled():
        return auth.settings(host)
    orgs = getattr(store, "works_organizations", {})
    origin = getattr(store, "works_origin", "")
    org = orgs.get(uid)
    if not org or (host and host != origin):
        raise auth.Interrupted(INVALID)
    if db is None:
        with store.db() as reader:
            return resolve(store, uid, host, reader)
    state = current(db, org)
    if state["enabled"] and uid in state["users"]:
        p = profiles(org, origin, orgs).get(state["ref"])
        if p and p.stamp == state["stamp"]:
            mapping = dict(p.members)
            if state.get("mapping"):
                mapping.update(p.unseal(org, state["mapping"])["addresses"])
            if uid not in mapping:
                raise auth.Interrupted(INVALID)
            email = mapping[uid]
            readers = (p.options or {}).get("readers", {})
            rights = [f for f in state.get("features", ()) if uid in readers.get(f,[uid])]
            for feature, dependency in (("post_files","posts"),("body","inbox"), ("download","body"), ("dispatch","sync")):
                if feature in rights and dependency not in rights:
                    rights.remove(feature)
            from .works_extended import NEEDS
            rights=[op for op in rights if set(NEEDS.get(op,()))<=set(rights)]
            return replace(p, member=email, mail_url=p.mail_url + quote(email, safe="") + "/mail",
                           allowed=tuple(state["permissions"]), features=tuple(rights),
                           stamp=p.stamp + ":" + str(state["revision"]))
    raise auth.Interrupted(INVALID)


def exchange(config, expected):
    if not config.member or not auth.scopes(expected) <= set(config.allowed):
        raise auth.Rejected(auth.LOGIN)
    return issue(config, expected)


def issue(config, expected):
    answer = auth.request(config, config.token_url, form=dict(client_id=config.client_id,
        client_secret=config.client_secret, assertion=assertion(config), scope=expected,
        grant_type="urn:ietf:params:oauth:grant-type:jwt-bearer"))
    try:
        if not isinstance(answer,dict):
            raise ValueError
        lifetime = int(answer["expires_in"])
        token = answer["access_token"]
        if (not isinstance(token, str) or not token or not token.isprintable() or not 15 < lifetime <= 3600
                or auth.scopes(answer["scope"]) != auth.scopes(expected)
                or answer["token_type"].lower() != "bearer"):
            raise ValueError
        return dict(access=token, expires=now()+lifetime, scope=expected)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        raise auth.Rejected(auth.LOGIN) from None


def connect(store, uid, login, config, send, contacts):
    key = uid, config.namespace
    with store.db() as db:
        old = auth.grant_row(db, key)
        if old and old["sealed"]:
            rights = auth.scopes(config.unseal(uid, old["sealed"])["scope"])
            send = send or "mail" in rights
            contacts = contacts or "contact.read" in rights
        if auth.identify(db, login) != uid or resolve(store, uid, db=db) != config:
            raise auth.Interrupted(auth.LOGIN)
    expected = ("mail" if send else "mail.read") + (" contact.read" if contacts else "")
    token = exchange(config, expected)
    try:
        check = auth.request(config, config.mail_url+"/unread-count", token=token["access"])
        if not isinstance(check,dict) or type(check.get("count")) is not int or check["count"] < 0:
            raise auth.Interrupted(auth.LOGIN)
    except auth.WorksError:
        raise auth.Interrupted(auth.LOGIN) from None
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = auth.grant_row(db, key)
        if (auth.identify(db, login) != uid or resolve(store, uid, db=db) != config
                or (row and row["generation"]) != (old and old["generation"])):
            raise auth.Interrupted(auth.LOGIN)
        db.execute("DELETE FROM collection_works_grants WHERE workspace=? AND environment=?", key)
        db.execute("""INSERT INTO collection_works_grants(workspace,environment,generation,sealed)
                      VALUES(?,?,?,?)""", (*key, secrets.token_hex(16), config.seal(uid, token)))
    return dict(connected=True)
