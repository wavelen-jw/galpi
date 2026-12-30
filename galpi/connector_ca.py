"""Trust material for one approved office connection. Never change the process trust store."""

from hashlib import sha256
from importlib import import_module
import json
import re
import ssl
from typing import TypedDict

from .backend.store import dump, now

WARNING = 30 * 86400
LIMIT = 16384
LABELS = {"system": "기본 신뢰", "server": "설치 CA", "pem": "등록 CA"}


class Certificate(TypedDict):
    subject: str
    issuer: str
    start: int
    end: int
    fingerprint: str


def _details(cert, der) -> Certificate:
    return Certificate(
        subject=cert.subject.rfc4514_string(),
        issuer=cert.issuer.rfc4514_string(),
        start=int(cert.not_valid_before_utc.timestamp()),
        end=int(cert.not_valid_after_utc.timestamp()),
        fingerprint=sha256(der).hexdigest().upper(),
    )


def parse(pem):
    """Accept exactly one CA. Never retain the original envelope or log parser errors."""
    from .connectors import Problem

    if (
        not isinstance(pem, str)
        or len(pem) > LIMIT
        or not re.fullmatch(
            r"-----BEGIN CERTIFICATE-----\r?\n[A-Za-z0-9+/=\r\n]+\r?\n-----END CERTIFICATE-----", pem.strip()
        )
    ):
        raise Problem("개인키 없이 공개 CA 인증서 한 개만 PEM 형식으로 선택하세요.")
    x509 = import_module("cryptography.x509")
    try:
        der = ssl.PEM_cert_to_DER_cert(pem.strip())
        canonical = ssl.DER_cert_to_PEM_cert(der)
        if "".join(canonical.split()) != "".join(pem.split()):
            raise ValueError
        cert = x509.load_der_x509_certificate(der)
        ext = cert.extensions.get_extension_for_class
        if not ext(x509.BasicConstraints).value.ca:
            raise ValueError
        try:
            if not ext(x509.KeyUsage).value.key_cert_sign:
                raise ValueError
        except x509.ExtensionNotFound:
            pass
        info = _details(cert, der)
        _context(canonical)
    except (
        ValueError,
        TypeError,
        OverflowError,
        OSError,
        x509.ExtensionNotFound,
        x509.DuplicateExtension,
        x509.UnsupportedGeneralNameType,
    ):
        raise Problem("유효한 CA 인증서인지 확인하세요. 서버 인증서는 등록할 수 없습니다.") from None
    if not info["start"] <= now() < info["end"]:
        raise Problem("인증서가 만료됐거나 유효기간이 시작되지 않았습니다.")
    return dict(mode="pem", pem=canonical, certificates=[info])


def _context(pem):
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(cadata=pem)
    return tls


def installed(network, url):
    roots = network.installed_roots(url)
    if not roots:
        return []
    x509 = import_module("cryptography.x509")
    return [_details(x509.load_der_x509_certificate(der), der) for der in roots]


def selection(network, url, raw):
    from .connectors import Problem

    if raw is None:  # Compatibility with pre-CA office settings.
        raw = dict(mode=network.binding(url)[1])
    if isinstance(raw, dict):
        if raw.get("mode") == "pem" and raw.keys() == {"mode", "pem"}:
            return parse(raw["pem"])
        if raw == {"mode": "system"}:
            return dict(mode="system")
        if raw == {"mode": "server"} and network.binding(url)[1] == "server":
            return dict(mode="server")
    raise Problem("승인된 주소에서 사용할 서버 신뢰 방식을 선택하세요.")


def valid(item):
    trust = item.get("_ca")
    if trust is None:
        return True
    if trust["mode"] == "pem":
        info = trust["certificates"][0]
        return info["start"] <= now() < info["end"]
    return trust["mode"] in ("system", "server")


def transport(reg, item, address):
    """Each call creates a fresh pinned transport. OAuth and other items keep their own trust."""
    trust = item.get("_ca")
    if (
        not trust
        or trust["mode"] == "server"
        or (trust["mode"] == "system" and reg.network.binding(address)[1] == "system")
    ):
        return reg.transport(address)
    if (
        "_profile" not in item
        or not reg.configuration.permitted(item)
        or address not in (item.get("_paths") or {"api": item["endpoint"]}).values()
    ):
        raise ValueError("invalid_endpoint")
    tls = _context(trust["pem"]) if trust["mode"] == "pem" else None
    return reg.network.scoped_transport(address, tls)


def current(reg, item):
    ca = item.get("_ca")
    if not ca:
        mode = (
            reg.network.binding(item["endpoint"])[1] if reg.network.internal(item["endpoint"]) else "server"
        )
        ca = dict(mode=mode)
    return {k: ca[k] for k in ("mode", "pem") if k in ca}


def describe(reg, item):
    ca = current(reg, item)
    if ca["mode"] == "server" and reg.network.internal(item["endpoint"]):
        certs = installed(reg.network, item["endpoint"])
    else:
        certs = item.get("_ca", {}).get("certificates", [])
    return dict(trust=ca, certificates=certs)


def remember(db, reg, old):
    """Record only form fields and the public CA, never grants or secret file references."""
    if not old:
        return
    cfg = dict(
        name=old["name"],
        profile=old["_profile"],
        org=old["_org"],
        endpoint=old["endpoint"],
        workspaceId=old.get("_clovanote", ""),
        search_param="" if old.get("_clovanote") else old["search_param"],
        search_tool=old["search_tool"],
        models=old["models"],
        users=old["users"],
        trust=current(reg, old),
    )
    db.execute(
        """INSERT INTO galpi_connector_history(connector,org,revision,changed,config,route)
                  VALUES(?,?,?,?,?,?)""",
        (old["id"], old["_org"], old["revision"], now(), dump(cfg), old["_route"]),
    )


def history(db, org, item):
    rows = db.execute(
        """SELECT revision,changed,config FROM galpi_connector_history
                         WHERE connector=? AND org=? ORDER BY revision DESC LIMIT 20""",
        (item["id"], org),
    )
    result = []
    for revision, changed, raw in rows:
        cfg = json.loads(raw)
        trust = cfg["trust"]
        fp = sha256(ssl.PEM_cert_to_DER_cert(trust["pem"])).hexdigest().upper() if "pem" in trust else ""
        result.append(
            dict(
                revision=revision,
                changed=changed,
                name=cfg["name"],
                label=LABELS[trust["mode"]],
                fingerprint=fp,
            )
        )
    return result


def restore(db, reg, org, old, revision):
    from .connectors import Problem

    if type(revision) is not int or not 0 < revision < old["revision"]:
        raise Problem("복구할 판본을 확인하세요.")
    row = db.execute(
        """SELECT config,route FROM galpi_connector_history
                        WHERE connector=? AND org=? AND revision=?""",
        (old["id"], org, revision),
    ).fetchone()
    if not row:
        raise Problem("복구할 설정이 없습니다.", 404)
    cfg = json.loads(row[0])
    if not reg.network.internal(cfg["endpoint"]) or reg.network.fingerprint(cfg["endpoint"]) != row[1]:
        raise Problem("설치자가 승인한 경로 또는 인증서가 바뀌었습니다. 새 설정을 시험하세요.", 409)
    return cfg
