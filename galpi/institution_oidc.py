"""Pinned confidential OIDC client. Portal and resource grants have separate audiences."""
from base64 import urlsafe_b64encode
from hashlib import sha256
import hmac
from importlib import import_module
import json
import os
from pathlib import Path
import re
import secrets
from urllib.parse import urlencode, urlsplit

import httpx

from .backend.store import now, dump, digest
from .connector_config import _credential, _unique
from .connector_network import NetworkPolicy

CALLBACK = "/work/account/oidc"
ENDPOINTS = ("authorize", "token", "jwks", "introspect", "revoke")


class Unavailable(Exception):
    """A network or client configuration error says nothing about the account."""


class Denied(Exception):
    """The portal rejected this grant, identity or set of permissions."""


def _text(value):
    if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,8192}", value):
        raise ValueError
    return value


def _scope(value):
    if not isinstance(value, str):
        raise Denied
    return value.split()


def _b64(value):
    return urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def configured(site, network):
    filename = os.getenv("GALPI_OIDC_FILE")
    if filename is None:
        return None
    try:
        path = Path(filename)
        if not site.institution or not path.is_absolute() or not path.is_file() or path.stat().st_mode & 0o022:
            raise ValueError
        return Provider(site, network, path.parent, json.loads(path.read_bytes(), object_pairs_hook=_unique))
    except (ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError, ImportError):
        raise ValueError("invalid_GALPI_OIDC_FILE") from None


class Provider:
    def __init__(self, site, network, directory, cfg):
        if cfg.keys() - {"issuer","ip","ca_file","client_id","client_secret_file","key_file",
                         "endpoints","resources","check_seconds","offline_access"}:
            raise ValueError
        self.issuer = cfg["issuer"]
        if self.issuer != site.institution.issuer or network.allow_public:
            raise ValueError
        self.links = site.institution.links
        self.callback = site.config.host + CALLBACK
        self.client = _text(cfg["client_id"])
        self.interval = cfg.get("check_seconds", 30)
        self.offline = cfg.get("offline_access", True)
        if (type(self.interval) is not int or not 1 <= self.interval <= 60 or type(self.offline) is not bool
                or not re.fullmatch(r"[A-Za-z0-9._~-]+", self.client)):
            raise ValueError
        self.urls = cfg["endpoints"]
        if set(self.urls) != set(ENDPOINTS) or len(set(self.urls.values())) != len(ENDPOINTS):
            raise ValueError
        routes = []
        for address in [self.issuer, *self.urls.values()]:
            if (not address.startswith("https://") or "?" in address or "#" in address
                    or urlsplit(address).netloc != urlsplit(self.issuer).netloc):
                raise ValueError
            routes.append(dict(endpoint=address, ip=cfg["ip"], ca_file=cfg["ca_file"]))
        self.network = NetworkPolicy(routes,False,directory)
        self.transport = self.network.transport

        def private(name):
            values, _ = _credential(directory, {"secret_file":cfg[name]}, {"auth":"bearer"})
            return values["Authorization"][7:]

        self.secret = private("client_secret_file")
        self.cipher = import_module("cryptography.fernet").Fernet(private("key_file").encode())
        self.jwt = import_module("jwt")
        self.fingerprint = digest(dump([self.issuer, self.callback, self.client,
            [self.network.fingerprint(self.urls[k]) for k in ENDPOINTS]]).encode())
        self.resources = {}
        for name, row in cfg.get("resources", {}).items():
            if row.get("protocol") == "works-clovanote":
                if (row.get("scope") != "ainote.read" or any(
                        self.urls[op] != self.issuer + "/oauth2/v2.0/" + op
                        for op in ("authorize", "token", "revoke"))):
                    raise ValueError
            elif "protocol" in row:
                raise ValueError
            if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}",name)
                    or set(row) - {"protocol"} != {"label","audience","scope","endpoints"}
                    or not isinstance(row["label"],str) or not 0 < len(row["label"]) <= 80
                    or not row["label"].isprintable() or not isinstance(row["endpoints"],list)
                    or not row["endpoints"] or not all(network.internal(s) for s in row["endpoints"])
                    or not re.fullmatch(r"[a-zA-Z0-9_.:/-]+(?: [a-zA-Z0-9_.:/-]+)*", row["scope"])
                    or {"openid","offline_access"}.intersection(row["scope"].split())
                    or _text(row["audience"]) == self.client):
                raise ValueError
            self.resources[name] = dict(row, stamp=digest(dump([self.fingerprint,row]).encode()))

    def seal(self, key, data):
        return self.cipher.encrypt(dump([self.fingerprint,key,data]).encode()).decode()

    def open(self, key, sealed):
        try:
            stamp, target, data = json.loads(self.cipher.decrypt(sealed.encode()))
        except (ValueError, import_module("cryptography.fernet").InvalidToken):
            raise Denied from None
        if stamp != self.fingerprint or target != key:
            raise Denied
        return data

    def clovanote(self, resource):
        return self.resources.get(resource, {}).get("protocol") == "works-clovanote"

    def request(self, operation, *, works=False, **fields):
        url = self.urls[operation]
        read = operation == "jwks"
        if works:
            if operation not in ("token", "revoke"):
                raise Denied
            fields.update(client_id=self.client, client_secret=self.secret)
        try:
            with httpx.Client(transport=self.transport(url), follow_redirects=False, trust_env=False,
                              timeout=5, auth=None if read or works else (self.client,self.secret)) as client:
                with client.stream("GET" if read else "POST", url, data=fields or None) as response:
                    if operation == "revoke" and response.status_code == 200:
                        return {}
                    if response.status_code not in (200,400) or response.headers.get("content-encoding","identity")!="identity":
                        raise Unavailable
                    blob = bytearray()
                    for part in response.iter_bytes():
                        if len(blob)+len(part)>131072:
                            raise Unavailable
                        blob.extend(part)
                    result = json.loads(blob, object_pairs_hook=_unique)
                    if not isinstance(result,dict):
                        raise Unavailable
                    if response.status_code == 400 or "error" in result:
                        if result.get("error") in ("invalid_grant","invalid_token","access_denied","invalid_scope"):
                            raise Denied
                        raise Unavailable
                    return result
        except (httpx.HTTPError,OSError,TypeError,ValueError,RecursionError):
            raise Unavailable from None

    def authorize(self, state, flow):
        flow.update(verifier=secrets.token_urlsafe(48), nonce=secrets.token_urlsafe(32))
        args = dict(client_id=self.client,redirect_uri=self.callback, response_type="code", state=state,
                    nonce=flow["nonce"], code_challenge_method="S256",
                    code_challenge=_b64(sha256(flow["verifier"].encode()).digest()))
        scopes = ["openid"]
        if self.clovanote(flow["resource"]):
            # Separate consent from institution sign-in. No administrative or write scope.
            return self.urls["authorize"] + "?" + urlencode(dict(args, scope="openid ainote.read"))
        if self.offline:
            scopes.append("offline_access")
        if flow["resource"]:
            profile = self.resources[flow["resource"]]
            args.update(resource=profile["audience"],prompt="consent")
            scopes.append(profile["scope"])
        return self.urls["authorize"]+"?"+urlencode(dict(args,scope=" ".join(scopes)))

    def identity(self, tokens, nonce):
        # Ignore token-supplied key URLs. A rotation is visible on the next login.
        jwt = self.jwt
        keys = self.request("jwks").get("keys")
        if not isinstance(keys,list):
            raise Unavailable
        try:
            token = tokens["id_token"]
            header = jwt.get_unverified_header(token)
            if header["alg"]!="RS256" or not header["kid"] or header.get("crit"):
                raise Denied
            key, = [k for k in keys if k.get("kid")==header["kid"] and k.get("use","sig")=="sig"
                    and k.get("alg","RS256")=="RS256" and k.get("kty")=="RSA"]
            public = jwt.PyJWK.from_dict(key,algorithm="RS256").key
            if public.key_size < 2048:
                raise Denied
            claims = jwt.decode(token,public,algorithms=["RS256"],audience=self.client,issuer=self.issuer,
                                options={"require":["sub","iat","exp","nonce","iss","aud"]})
            if (claims.get("azp",self.client)!=self.client or claims["iss"]!=self.issuer
                    or (isinstance(claims["aud"],list) and len(claims["aud"])>1 and "azp" not in claims)
                    or not hmac.compare_digest(claims["nonce"],nonce) or claims["sub"] not in self.links
                    or ("at_hash" in claims and not hmac.compare_digest(claims["at_hash"],
                        _b64(sha256(tokens["access_token"].encode("ascii")).digest()[:16])))):
                raise Denied
            return claims["sub"]
        except (KeyError,ValueError,TypeError,AttributeError,OverflowError,jwt.PyJWTError):
            raise Denied from None

    def exchange(self, flow, old=None):
        args = (dict(grant_type="refresh_token",refresh_token=old["refresh"]) if old else
                dict(grant_type="authorization_code", code=flow["code"], code_verifier=flow["verifier"],
                     redirect_uri=self.callback))
        works = self.clovanote(flow["resource"])
        if flow["resource"] and not works:
            args["resource"] = self.resources[flow["resource"]]["audience"]
        token = self.request("token", works=works, **args)
        try:
            access = _text(token["access_token"])
            seconds = token["expires_in"]
            if works:
                if set(_scope(token.get("scope"))) not in ({"ainote.read"}, {"openid", "ainote.read"}):
                    raise Denied
                if isinstance(seconds, str) and re.fullmatch(r"[0-9]{1,6}", seconds):
                    seconds = int(seconds)
                if type(seconds) is not int or seconds > 86400:
                    raise Denied
            if type(seconds) is not int or seconds <= 0 or token["token_type"].lower()!="bearer":
                raise Denied
            refresh = (_text(token["refresh_token"]) if "refresh_token" in token
                       else old["refresh"] if old else "")
            subject = old["sub"] if old else self.identity(token,flow["nonce"])
            return dict(sub=subject,resource=flow["resource"],access=access,refresh=refresh,
                        expiry=now()+seconds, lead=min(60,seconds//4))
        except (KeyError,ValueError,TypeError,AttributeError):
            raise Denied from None

    def inspect(self, grant):
        if self.clovanote(grant["resource"]):
            # WORKS has no assumed RFC 7662 service. This is only a local lease.
            # Fresh source access is mandatory on lookup, selection and admission.
            return min(now() + self.interval, grant["expiry"] - grant["lead"])
        status = self.request("introspect",token=grant["access"],token_type_hint="access_token")
        profile = self.resources.get(grant["resource"])
        audience = profile["audience"] if profile else self.client
        expected = set(profile["scope"].split()) if profile else {"openid"}
        aud = status.get("aud")
        scope = status.get("scope")
        expires = status.get("exp")
        if (status.get("active") is not True or status.get("sub")!=grant["sub"]
                or status.get("client_id")!=self.client or status.get("iss",self.issuer)!=self.issuer
                or (aud!=audience and not (isinstance(aud,list) and audience in aud))
                or not isinstance(scope,str) or not expected.issubset(scope.split())
                or type(expires) is not int or expires <= now()):
            raise Denied
        grant["expiry"] = min(grant["expiry"],expires)
        grant["lead"] = min(grant["lead"],max(0,(expires-now())//4))
        return min(now()+self.interval,grant["expiry"]-grant["lead"])

    def revoke(self, grant):
        for key in ("refresh","access"):
            if grant.get(key):
                self.request("revoke", works=self.clovanote(grant["resource"]),
                             token=grant[key], token_type_hint=key+"_token")
