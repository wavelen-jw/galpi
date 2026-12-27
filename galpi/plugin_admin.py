"""Operator-managed web apps. Keep routes private to each service and never persist login inputs."""
from dataclasses import replace
from functools import lru_cache
import json
import secrets

import httpx
from starlette.exceptions import HTTPException

from . import plugin_package
from .backend.store import digest, dump
from .connectors import MESSAGES, Problem, STALE, _LIMIT, _selection
from .plugin_service import parse_apps

SETTING = "galpi.plugin.services.v1"
_INVALID = "내부 HTTPS 주소, 고정 사설 IP, 인증서와 로그인·리소스·API 설정을 확인하세요."
_CHANGED = "서버의 주소 또는 인증서 설정이 바뀌었습니다. 설정을 다시 저장하고 시험하세요."


def _rows(db):
    row = db.execute("SELECT value FROM settings WHERE name=?", (SETTING,)).fetchone()
    return json.loads(row[0]) if row else {}


def _addresses(config):
    addresses = [config["url"], *config.get("assets", []), *(op["endpoint"] for op in config.get("apis", []))]
    if "login" in config:
        addresses.append(config["login"]["endpoint"])
    return list(dict.fromkeys(addresses))


@lru_cache(maxsize=64)
def _compile(network, encoded):
    # Reuse validated TLS contexts, never user sessions. The cache key includes
    # the server policy instance so a restart or CA replacement cannot reuse a pin.
    raw = json.loads(encoded)
    try:
        ip = raw.pop("ip")
        trust = raw.pop("trust", "system")
        pem = raw.pop("ca_pem") if trust == "pem" else None
        addresses = _addresses(raw)
        policy = network.app_policy(addresses, ip, trust, pem)
        service = parse_apps([raw], policy, standalone=True)[raw["url"]]
        pin = digest(dump([encoded, policy.fingerprint(service.url)]).encode())
        return service, pin
    except (TypeError, KeyError, ValueError, OSError, AttributeError, OverflowError, httpx.InvalidURL):
        raise Problem(_INVALID) from None


def _checked(network, item):
    service, pin = _compile(network, dump(item["config"]))
    if item["_pin"] != pin:
        raise Problem(_CHANGED)
    # Admin writes use revision for optimistic concurrency. A diagnostic probe must
    # not change the runtime identity used by tickets, login challenges and drafts.
    revision = item.get("_activation", item["revision"]) if item["enabled"] else item["revision"]
    return replace(service, revision=f'{item["id"]}:{revision}')


def profiles(db, registry):
    """Read the committed settings on every grant check, even with multiple workers."""
    apps = {}
    reserved = set()
    for item in _rows(db).values():
        reserved.update(_addresses(item["config"]))
        if item["enabled"] and item["tested"]:
            try:
                app = _checked(registry.network, item)
            except Problem:
                # A missing CA or a new conflicting server route is never a fallback.
                continue
            apps[app.url] = app
    return apps, frozenset(reserved)


def _managed(app):
    ip, trust = app.network.binding(app.url)
    config = dict(name=app.name, url=app.url, ip=ip, trust=trust, assets=app.assets, apis=app.apis)
    if app.login:
        config["login"] = app.login
    if app.users or app.orgs:
        config.update(users=app.users, orgs=app.orgs)
    return dict(id="file-" + digest(app.url.encode())[:32], revision=0, managed=True,
                enabled=True, tested=False, error="", config=config)


def _dashboard(registry, db, rows, result=None):
    options = registry.options(db)
    options.pop("models")
    options["server_hosts"] = registry.network.server_hosts()
    items: list[dict] = [_managed(app) for app in registry.configuration.web_apps.values()]
    for item in rows.values():
        visible: dict = dict(item, managed=False)
        del visible["_pin"]
        visible.pop("_activation", None)
        try:
            _checked(registry.network, item)
        except Problem:
            visible.update(enabled=False, tested=False, error=_CHANGED)
        items.append(visible)
    return dict(items=sorted(items, key=lambda i: i["config"]["name"]), options=options, result=result or {})


def _current(rows, data):
    key = data.get("id")
    if isinstance(key, str) and key.startswith("file-"):
        raise Problem("서버 설정 파일에서 관리하는 앱입니다.", 403)
    if (not isinstance(key, str) or key not in rows or type(data.get("revision")) is not int
            or rows[key]["revision"] != data["revision"]):
        raise Problem(STALE, 409)
    return rows[key]


def _audience(registry, db, config):
    options = registry.options(db)
    _selection(config.get("orgs", []), options["orgs"])
    _selection(config.get("users", []), options["accounts"])


def _save(registry, db, rows, data):
    previous = _current(rows, data) if "id" in data or "revision" in data else {}
    config = data.get("config")
    if not isinstance(config, dict):
        raise Problem(_INVALID)
    _audience(registry, db, config)
    service, pin = _compile(registry.network, dump(config))
    key = previous.get("id") or secrets.token_hex(16)
    for other, item in rows.items():
        if key != other and service.endpoints.intersection(_addresses(item["config"])):
            raise Problem("다른 내부 앱에 등록한 주소와 겹칩니다.")
    rows[key] = dict(id=key, config=config, revision=previous.get("revision", 0) + 1,
                     _pin=pin, enabled=False, tested=False, error="")
    return key


def _probe(service, data):
    probe = data.get("probe_url", "")
    if probe != "":
        try:
            service.operation("GET", probe)
        except HTTPException:
            raise Problem("시험할 GET 주소와 허용된 조회 변수를 확인하세요.") from None
    if not _LIMIT.acquire(blocking=False):
        raise Problem(MESSAGES["busy"], 503)
    try:
        session = service.login_user(service.network, data.get("credentials"))
        files = plugin_package.files(service.network, "url", service.url.encode(), session=session)
        message = f"연결 성공 · 화면 및 리소스 {len(files)}개"
        if probe:
            result = session.request(service.network, "GET", probe, None)
            if not 200 <= result["status"] < 300:
                return "", "GET 조회에 실패했습니다. 권한과 조건을 확인하세요."
            message += " · GET 조회 성공"
        return message, ""
    except HTTPException as exc:
        if exc.status_code == 401:
            return "", "로그인에 실패했습니다. 시험 계정과 인증 방식을 확인하세요."
        return "", "연결에 실패했습니다. 내부 주소, 인증서와 응답 형식을 확인하세요."
    except (ValueError, OSError, RuntimeError, httpx.HTTPError):
        return "", "화면이나 리소스를 불러오지 못했습니다. 허용 주소와 파일 형식을 확인하세요."
    finally:
        _LIMIT.release()


def admin(registry, name, uid, data):
    action = data["action"]
    message = error = ""
    if action == "web.test":
        # Do not hold a database connection or the PostgreSQL write lock during I/O.
        with registry.store.db() as db:
            registry._admin(db, name, uid)
            item = _current(_rows(db), data)
            _audience(registry, db, item["config"])
            service = _checked(registry.network, item)
        message, error = _probe(service, data)
    with registry.store.db() as db:
        if action != "web.list":
            db.execute("BEGIN IMMEDIATE")
        registry._admin(db, name, uid)
        rows = _rows(db)
        if action == "web.list":
            return _dashboard(registry, db, rows)
        if action == "web.save":
            key = _save(registry, db, rows, data)
            message = "중지 상태로 저장했습니다. 연결 시험 후 활성화하세요."
        elif action in ("web.test", "web.enable", "web.pause", "web.delete"):
            item = _current(rows, data)
            key = item["id"]
            if action == "web.test" and item["enabled"]:
                # Older active rows use their current revision until their first retest.
                item.setdefault("_activation", item["revision"])
            else:
                item.pop("_activation", None)
            item["revision"] += 1
            if action == "web.delete":
                del rows[key]
                message = "삭제했습니다."
            elif action == "web.test":
                # An operator's trial login can fail while ordinary users are still
                # working. The last error blocks re-enabling after a real pause.
                if not item["enabled"]:
                    item["tested"] = not error
                item["error"] = error
            else:
                if action == "web.enable":
                    _audience(registry, db, item["config"])
                    _checked(registry.network, item)
                    if not item["tested"] or item["error"]:
                        raise Problem("연결 시험에 성공한 뒤 활성화하세요.")
                elif item["error"]:
                    item["tested"] = False
                item["enabled"] = action == "web.enable"
                message = "활성화했습니다." if item["enabled"] else "사용을 중지했습니다."
        else:
            raise Problem("요청을 확인하세요.")
        db.execute("""INSERT INTO settings(name,value) VALUES(?,?)
                      ON CONFLICT(name) DO UPDATE SET value=excluded.value""", (SETTING, dump(rows)))
        return _dashboard(registry, db, rows, dict(id=key, message=error or message))
