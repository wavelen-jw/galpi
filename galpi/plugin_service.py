"""Private web-app routes and short-lived upstream sessions, scoped to one frame."""
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from http.cookies import CookieError, SimpleCookie
import json
import re
from time import monotonic, time
from urllib.parse import parse_qsl, urlsplit

import httpx
from starlette.exceptions import HTTPException

from .connector_network import NetworkPolicy

_FORBIDDEN = "허용된 내부 앱 주소와 요청 조건을 확인하세요."
_LOGIN = "내부 서비스의 로그인 정보를 다시 확인하세요."
_FAILED = "내부 서비스 응답을 확인할 수 없습니다. 관리자의 연결 설정을 확인하세요."
_FIELD = re.compile(r"[a-zA-Z0-9_.-]{1,128}")
_BAD_QUERY = re.compile(r"key|token|secret|password|signature|credential|authorization|auth|^sig$|cookie", re.I)
_MAX_REQUEST = 64 * 1024
_MAX_RESPONSE = 1024 * 1024


def _label(value):
    if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value) <= 128 or value != value.strip():
        raise ValueError
    return value


def _names(value):
    if not isinstance(value, list) or len({_label(v) for v in value}) != len(value):
        raise ValueError
    return value


def _login(raw, endpoint):
    if not isinstance(raw, dict):
        raise ValueError
    kind = raw.get("type")
    secret = "token_field" if kind == "bearer" else "cookie_name"
    if (kind not in ("cookie", "bearer")
            or raw.keys() - {"type", "endpoint", "encoding", "username_field", "password_field", secret}):
        raise ValueError
    login = dict(encoding="json", username_field="username", password_field="password")
    if kind == "bearer":
        login["token_field"] = "access_token"
    login.update(raw)
    endpoint(login["endpoint"])
    if (login["encoding"] not in ("json", "form") or login["username_field"] == login["password_field"]
            or not all(_FIELD.fullmatch(login[k]) for k in ("username_field", "password_field", secret))
            or (kind == "bearer" and "" in login[secret].split("."))):
        raise ValueError
    return login


def parse_apps(entries, network, *, standalone=False):
    if not isinstance(entries, list):
        raise ValueError
    apps = {}
    roles = {}
    for raw in entries:
        if not isinstance(raw, dict) or raw.keys() - {"url", "name", "login", "assets", "apis", "users", "orgs"}:
            raise ValueError
        url = raw["url"]

        def endpoint(address, role="login"):
            # Do not ask the public transport to resolve a URL omitted from routes.
            if (not network.internal(address) or len(address) > 2048 or "?" in address or "#" in address
                    or str(network.endpoint(address)) != address
                    or network.endpoint(address).netloc != network.endpoint(url).netloc):
                raise ValueError

            if roles.setdefault(address, role) != role:
                raise ValueError

        endpoint(url, "app")
        login = _login(raw["login"], endpoint) if "login" in raw else None
        users = _names(raw.get("users", []))
        orgs = _names(raw.get("orgs", []))
        assets = raw.get("assets", [])
        apis = raw.get("apis", [])
        if (url in apps or not all(re.fullmatch(r"[0-9a-f]{32}", u) for u in users)
                or (("users" in raw or "orgs" in raw) and not (users or orgs))
                or not isinstance(apis, list) or not (apis or login or standalone)
                or not isinstance(assets, list) or len(assets) != len(set(assets))):
            raise ValueError
        for asset in assets:
            endpoint(asset, "asset")
        operations = {}
        for op in apis:
            if not isinstance(op, dict) or op.keys() - {"label", "endpoint", "method", "query"}:
                raise ValueError
            endpoint(op["endpoint"], "api")
            key = (op["method"], op["endpoint"])
            query = _names(op.get("query", []))
            if (op["method"] not in ("GET", "POST") or key in operations
                    or any(not _FIELD.fullmatch(k) or _BAD_QUERY.search(k) for k in query)):
                raise ValueError
            operations[key] = {**op, "label": _label(op["label"]), "query": query}
        apps[url] = Service(_label(raw["name"]), url, login, assets, list(operations.values()), users, orgs, network)
    return apps


def _params(url, operation):
    query = url.partition("?")[2]
    if re.search(r"%(?![0-9a-fA-F]{2})", query):
        raise ValueError
    params = parse_qsl(query, keep_blank_values=True, errors="strict", strict_parsing=True, max_num_fields=100)
    if any(k not in operation["query"] or not v.isprintable() for k, v in params):
        raise ValueError
    return params


@dataclass(frozen=True)
class Service:
    name: str
    url: str
    login: dict | None
    assets: list[str]
    apis: list[dict]
    users: list[str]
    orgs: list[str]
    network: NetworkPolicy = field(repr=False)
    revision: str = ""

    @property
    def endpoints(self):
        bound = {self.url, *self.assets, *(op["endpoint"] for op in self.apis)}
        if self.login:
            bound.add(self.login["endpoint"])
        return frozenset(bound)

    def allowed(self, uid, org):
        return not (self.users or self.orgs) or uid in self.users or org in self.orgs

    def operation(self, method, url):
        if isinstance(url, str) and len(url) <= 8192 and "#" not in url and url.isprintable():
            for op in self.apis:
                if op["method"] == method and op["endpoint"] == url.partition("?")[0]:
                    try:
                        _params(url, op)
                        return op
                    except ValueError:
                        break
        raise HTTPException(403, _FORBIDDEN)

    def login_user(self, network, credentials):
        if network is not self.network:
            raise HTTPException(403, _FORBIDDEN)
        login = self.login
        if not login:
            if credentials not in (None, {}):
                raise HTTPException(400, _FORBIDDEN)
            return Session(self)
        if (not isinstance(credentials, dict) or credentials.keys() != {"username", "password"}
                or not all(isinstance(v, str) and 1 <= len(v) <= 2048 and v.isprintable()
                           for v in credentials.values())):
            raise HTTPException(401, _LOGIN)
        fields = {login[k+"_field"]:credentials[k] for k in ("username", "password")}
        encoding = "json" if login["encoding"] == "json" else "data"
        status, headers, data = _exchange(network, login["endpoint"], "POST", {}, _MAX_REQUEST, **{encoding:fields})
        if status in (400, 401, 403):
            raise HTTPException(401, _LOGIN)
        if not 200 <= status < 300:
            raise HTTPException(502, _FAILED)
        try:
            if login["type"] == "cookie":
                token, path, expires = _cookie(login, headers)
                return Session(self, token, path, expires)
            if not _json_type(_mime(headers)):
                raise ValueError
            token = json.loads(data.decode("utf-8"))
            for key in login["token_field"].split("."):
                token = token[key]
            if not isinstance(token, str) or not re.fullmatch(r"[a-zA-Z0-9._~+/\-=]{1,4096}", token):
                raise ValueError
            return Session(self, token)
        except (TypeError, ValueError, KeyError, CookieError, OverflowError, RecursionError):
            raise HTTPException(502, _FAILED) from None


def _cookie(login, headers):
    # The upstream cookie jar never crosses requests. Retain exactly the selected name.
    matches = []
    for line in headers.get_list("set-cookie"):
        cookies = SimpleCookie()
        cookies.load(line)
        if login["cookie_name"] in cookies:
            matches.append(cookies[login["cookie_name"]])
    cookie, = matches
    address = urlsplit(login["endpoint"])
    if ((cookie["domain"] and cookie["domain"].lower().lstrip(".") != address.hostname)
            or (cookie["path"] and not cookie["path"].startswith("/"))
            or not re.fullmatch(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}", cookie.value)):
        raise ValueError
    expires = None
    if cookie["max-age"]:
        expires = time() + int(cookie["max-age"])
    elif cookie["expires"]:
        expires = parsedate_to_datetime(cookie["expires"]).timestamp()
    return cookie.value, cookie["path"] or address.path.rpartition("/")[0] or "/", expires


def _mime(headers):
    return headers.get("content-type", "").split(";", 1)[0].strip().lower()


def _json_type(mime):
    return mime == "application/json" or mime.startswith("application/") and mime.endswith("+json")


def _exchange(network, endpoint, method, headers, limit, **kwargs):
    deadline = monotonic() + 10
    try:
        transport = network.app_transport(endpoint, cookie=headers.get("Cookie"))
        with httpx.Client(transport=transport, trust_env=False, timeout=5, follow_redirects=False) as client:
            with client.stream(method, endpoint, headers=headers, **kwargs) as response:
                status = response.status_code
                if 400 <= status < 600:
                    return status, response.headers, b""
                if (not 200 <= status < 300 or response.headers.get("content-encoding", "identity") != "identity"):
                    raise ValueError
                data = bytearray()
                for chunk in response.iter_bytes():
                    if len(data) + len(chunk) > limit or monotonic() > deadline:
                        raise ValueError
                    data.extend(chunk)
                return status, response.headers, bytes(data)
    except (ValueError, RuntimeError, OSError, httpx.HTTPError, httpx.InvalidURL, CookieError):
        raise HTTPException(502, _FAILED) from None


@dataclass(frozen=True, repr=False)
class Session:
    service: Service
    _token: str = field(default="", repr=False)
    _path: str = "/"
    _expires: float | None = None

    def headers(self, url):
        login = self.service.login
        if not login or url == login["endpoint"] or url not in self.service.endpoints:
            return {}
        if not self._token or (self._expires is not None and self._expires <= time()):
            raise HTTPException(401, _LOGIN)
        if login["type"] == "cookie":
            path = urlsplit(url).path or "/"
            if path != self._path and not path.startswith(self._path.rstrip("/") + "/"):
                raise HTTPException(403, _FORBIDDEN)
            return {"Cookie": login["cookie_name"] + "=" + self._token}
        return {"Authorization": "Bearer " + self._token}

    def check_body(self, raw):
        if self._token and self._token.encode("ascii") in raw:
            raise HTTPException(502, _FAILED)

    def request(self, network, method, url, body):
        if network is not self.service.network:
            raise HTTPException(403, _FORBIDDEN)
        op = self.service.operation(method, url)
        headers = self.headers(op["endpoint"])
        try:
            if method == "POST":
                if not isinstance(body, str) or len(body.encode("utf-8")) > _MAX_REQUEST:
                    raise ValueError
                # Validate, but send precisely the text displayed for approval.
                json.dumps(json.loads(body), ensure_ascii=False, allow_nan=False).encode("utf-8")
                content = body.encode("utf-8")
                headers["Content-Type"] = "application/json"
            else:
                if body is not None:
                    raise ValueError
                content = None
        except (ValueError, RecursionError):
            raise HTTPException(400, "앱에서 보낼 JSON 형식과 크기를 확인하세요.") from None
        status, metadata, data = _exchange(network, op["endpoint"], method, headers, _MAX_RESPONSE,
                                           params=_params(url, op), content=content)
        if status >= 400:
            # Keep the original status for the web app. Never reflect a service's error page or headers.
            message = _LOGIN if status == 401 else "내부 서비스에서 요청을 처리하지 않았습니다."
            return dict(status=status, body=json.dumps({"error":message}, ensure_ascii=False), contentType="application/json")
        if status in (204, 205):
            return dict(status=status, body="", contentType="text/plain")
        self.check_body(data)
        mime = _mime(metadata)
        try:
            text = data.decode("utf-8")
            if _json_type(mime):
                normal = json.dumps(json.loads(text), ensure_ascii=False, allow_nan=False).encode("utf-8")
                self.check_body(normal)
            elif mime != "text/plain":
                raise ValueError
        except (ValueError, RecursionError):
            raise HTTPException(502, _FAILED) from None
        return dict(status=status, body=text, contentType=mime)
