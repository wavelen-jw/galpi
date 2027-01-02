"""Operator-managed read-only sources. A selection grants no general tool access."""
import asyncio
from contextlib import asynccontextmanager, suppress
import json
import httpx
import os
import re
import secrets
import socket
import threading
from pathlib import Path

from starlette.exceptions import HTTPException

from . import connector_ca, shared, web_access, market_access, tool_market_store, connector_logins as logins
from .backend.postgres import StorageUnavailable
from .backend.request_models import MAX_CONNECTOR_PICKS
from .backend.store import digest, dump, now
from . import connector_aggregate as aggregate, connector_datagokr as portal, connector_kosis, institution_oidc, oauth_sessions
from .connector_projection import project
from . import connector_operations as operations
from .connector_adapter import fetch, request_bytes
from .connector_config import Configuration
from .model_usage import Settings
from .skills import Scope
from .workspace import label, require_workspace

BANK = "https://api.worldbank.org/v2/country/KOR/indicator/SP.POP.TOTL?format=json"
LEARN = "https://learn.microsoft.com/api/mcp"
PRESETS = {
    "openapi": dict(name="", endpoint=""),
    "get": dict(name="", endpoint=""),
    "json": dict(name="", endpoint=""),
    "mcp": dict(name="", endpoint="", search_param="query", read_param="key"),
}
IDENT = re.compile("[a-f0-9]{32}")
FIELD = re.compile(r"[A-Za-z0-9_.-]{1,80}")
MAX_QUERY = 500
MAX_AGE = 1800
CHECK_INTERVAL = 30
UNAVAILABLE = "이 자료원을 이용할 수 없습니다. 이용 대상과 연결 상태를 확인해 주세요."
STALE = "설정이 변경되었습니다. 목록을 새로 열어 주세요."
EXPIRED = "선택한 자료가 만료되었거나 이용 범위가 바뀌었습니다. 다시 검색해 주세요."
MESSAGES = {
    "file_unavailable": "인증 없이 내려받을 수 있는 포털 파일이 아닙니다. 원문에서 이용 조건을 확인하세요.",
    "file_format": "공개 파일의 형식이나 전체 행을 확인하지 못했습니다.",
    "file_limit": "파일 크기나 행 수가 분석 범위를 초과했습니다.",
    "table_format": "표에 중복된 열 이름이나 지원되지 않는 형식이 있습니다.",
    "table_options": "분석할 열 이름과 조건을 확인하세요. 개인정보가 포함된 항목은 분석할 수 없습니다.",
    "table_limit": "표 크기나 그룹 수가 분석 범위를 초과했습니다.",
    "public_offline": "외부 자료원에 연결할 수 없습니다. 복구되면 다시 이용할 수 있습니다.",
    "not_public": "공개 HTTPS 주소로 연결할 수 없습니다.",
    "remote_timeout": "자료원의 응답 시간이 초과되었습니다.",
    "remote_tool": "MCP 도구 호출에 실패했습니다. 도구 이름과 입력 변수를 확인하세요.",
    "remote_format": "자료원의 응답 형식을 확인하세요.",
    "remote_too_large": "자료원 응답이 너무 큽니다. 검색 범위를 좁히세요.",
    "read_unavailable": "이 결과는 원문 조회를 지원하지 않습니다.",
    "secret_missing": "서버에 인증정보가 없습니다. 관리자 화면에서 다시 등록하세요.",
    "mapping": "응답 필드와 실제 자료가 다릅니다. 시험 원본을 보고 경로를 수정하세요.",
    "invalid_path_input": "경로 입력은 한 구간의 문자, 숫자, 점, 밑줄, 하이픈만 사용할 수 있습니다.",
    "statistics_duplicate": "같은 대상·시점·지표의 중복 행이 있어 집계하지 않았습니다. 조건과 페이지 설정을 확인하세요.",
    "statistics_incomplete": "전체 건수·페이지·버전 또는 요청 범위가 일치하지 않아 집계하지 않았습니다.",
    "statistics_format": "대상·시점·숫자 형식과 단위 등 통계 항목을 확인하세요.",
    "statistics_size": "집계 범위나 요약표가 너무 큽니다. 조건을 좁히거나 집계 기준을 바꿔 주세요.",
    "busy": "현재 조회 요청이 많습니다. 잠시 뒤 다시 시도하세요.",
}
_LIMIT = threading.BoundedSemaphore(8)


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _text(value, limit, *, required=True):
    if not isinstance(value, str) or len(value) > limit or (value and not value.isprintable()):
        raise Problem("입력 형식과 길이를 확인하세요.")
    value = value.strip()
    if required and not value:
        raise Problem("필수 입력 항목을 확인하세요.")
    return value


def _selection(values, allowed):
    if (not isinstance(values, list) or len(values) > len(allowed)
            or any(not isinstance(x, str) or x not in allowed for x in values)):
        raise Problem("이용 대상과 허용 모델을 다시 선택해 주세요.")
    return sorted(set(values))


def _authentication(c, raw):
    c["auth"] = raw.get("auth", "none")
    if c["auth"] not in ("none", "bearer", "header"):
        raise Problem("인증 방식을 확인하세요.")
    if c["auth"] == "header":
        if (not re.fullmatch(r"(?:x-[a-z0-9-]+|api-key|apikey|ocp-apim-subscription-key)", c["header"], re.I)
                or c["header"].lower().startswith(("x-forwarded", "x-real-", "x-http-", "x-original-", "x-rewrite-"))):
            raise Problem("API 키 전용 헤더를 사용하세요. 예시 X-API-Key")
    else:
        c["header"] = ""


def _validate(raw, options, network, *, managed=False):
    c: dict = {key:_text(raw.get(key, ""), limit, required=key in ("name", "endpoint", "kind"))
         for key, limit in dict(name=60, description=180, endpoint=2048, kind=20, search_tool=80,
                                read_tool=80, search_param=80, read_param=80, header=80).items()}
    if c["kind"] not in PRESETS and c["kind"] not in ("worldbank", "learn"):
        raise Problem("지원하는 연결 유형을 선택하세요.")
    try:
        url = network.endpoint(c["endpoint"])
        c["_route"] = network.fingerprint(c["endpoint"])
    except ValueError:
        raise Problem("서버에서 허용한 HTTPS 주소를 입력하세요. 주소에 인증정보를 포함할 수 없습니다.") from None
    if c["kind"] == "worldbank" and (url.host != "api.worldbank.org" or
            not re.fullmatch(r"/v2/country/[A-Za-z0-9_-]+/indicator/[A-Za-z0-9_.-]+", url.path)
            or url.params.get("format") != "json"):
        raise Problem("세계은행의 국가별 지표 URL과 format=json을 확인하세요.")
    if c["kind"] == "learn" and c["endpoint"] != LEARN:
        raise Problem("Microsoft Learn 공식 MCP 주소를 사용하세요. 다른 서버는 일반 MCP로 등록하세요.")
    if c["kind"] == "mcp" and not c["search_tool"] and "operations" not in raw and "template" not in raw:
        raise Problem("읽기 전용 검색 도구 이름을 입력하세요.")
    for name in ("search_tool", "read_tool", "search_param", "read_param"):
        if c[name] and not FIELD.fullmatch(c[name]):
            raise Problem("도구와 변수에는 영문·숫자·밑줄·점·하이픈을 사용할 수 있습니다.")
    _authentication(c,raw)
    if type(raw.get("personal",False)) is not bool or (raw.get("personal") and c["auth"] == "none"):
        raise Problem("개인 인증에는 Bearer 토큰이나 API 키가 필요합니다.")
    if raw.get("personal"):
        c["personal"] = True
    if c["kind"] == "openapi" or "operations" in raw or "template" in raw:
        try:
            operations.validate(c,raw,network)
        except operations.InvalidInput as exc:
            raise Problem(str(exc)) from None
        except (ValueError, TypeError, KeyError, OverflowError, httpx.InvalidURL):
            raise Problem("작업 주소와 입력 이름·자료형·기본값, 응답 경로를 확인하세요.") from None
    if "oauth" in raw:
        profile = options.get("oauthProfiles",{}).get(_text(raw["oauth"],64))
        targets = {c["endpoint"],_read_endpoint(c)}-{""}
        if (not profile or not c.get("personal") or c["auth"]!="bearer"
                or not targets.issubset(profile["endpoints"])
                or (profile.get("protocol") == "works-clovanote") != (managed and "clovanote_workspace" in raw)):
            raise Problem("기관 OAuth 설정에 허용된 검색·원문 주소와 인증 방식을 확인하세요.")
        c.update(oauth=raw["oauth"],_oauth=profile["stamp"])
    c["models"] = _selection(raw.get("models"), options["models"])
    if not c["models"]:
        raise Problem("허용 모델을 선택하세요.")
    c["audience"] = raw.get("audience")
    if c["audience"] not in ("all", "selected"):
        raise Problem("이용 대상을 선택하세요.")
    c["users"] = _selection(raw.get("users", []), options["accounts"])
    c["orgs"] = _selection(raw.get("orgs", []), options["orgs"])
    if c["audience"] == "selected" and not (c["users"] or c["orgs"]):
        raise Problem("기관 또는 사용자를 선택하세요.")
    return c


def _one(db, key):
    if not isinstance(key, str) or not IDENT.fullmatch(key):
        return None
    row = db.execute("SELECT config FROM galpi_connectors WHERE id=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _read_endpoint(item):
    return item.get("operations", {}).get("read", {}).get("endpoint", "")


def _current(db, data):
    item = _one(db, data.get("id"))
    revision = data.get("revision")
    if not item or type(revision) is not int or revision != item["revision"]:
        raise Problem(STALE, 409)
    return item


def _save(db, item):
    db.execute("""INSERT INTO galpi_connectors(id,config) VALUES(?,?)
                  ON CONFLICT(id) DO UPDATE SET config=excluded.config""", (item["id"], dump(item)))


def _all(db):
    return [json.loads(r[0]) for r in db.execute("SELECT config FROM galpi_connectors ORDER BY id")]


def _query(data, item):
    default = {"worldbank":"2025", "learn":"Azure Functions"}.get(item["kind"], "")
    return _text(data.get("query", default), MAX_QUERY, required=item["kind"] not in ("worldbank", "get"))


def _arguments(item, action, raw, locator=None):
    try:
        return operations.values(item["operations"][action], raw, locator=locator)
    except operations.InvalidInput as exc:
        raise Problem(str(exc)) from None


def _probe_input(item, data):
    if "operations" not in item:
        return _query(data,item)
    read = data.get("read_values", {})
    if not isinstance(read, dict):
        raise Problem("원문 조회 조건을 확인하세요.")
    return dict(search=_arguments(item,"search",data.get("values", {})), read=read)


def _reference(result):
    return {key:result[key] for key in ("title","body","version","updated","url") if key in result}


def _snapshot(record):
    # A private copy for citation resolution only. Keep _reference an explicit
    # allowlist for the model, even when selecting multiple aggregate snapshots.
    result = _reference(record)
    if "_note" in record:
        result["_note"] = record["_note"]
    if "statistics" in record:
        result["statistics"] = record["statistics"]
    return result


def _selection_id(key, revision, record):
    # A query may mint many temporary tokens for the same visible edition.
    # Never use this public comparison key to authorize a read or a send.
    return digest(dump([key, revision, _reference(record)]).encode())


class Credentials:
    """Opaque handles in PG. Private files share the membership object root."""
    def __init__(self, root: Path, directory="connector-secrets"):
        self.root = root / directory

    def _path(self, key):
        if not isinstance(key, str) or not IDENT.fullmatch(key):
            raise ValueError("secret_missing")
        self.root.mkdir(mode=0o700, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_mode & 0o077:
            raise ValueError("secret_missing")
        return self.root / key

    def create(self, value):
        if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,4096}", value):
            raise Problem("인증값은 공백 없는 영문·숫자·기호로 입력하세요.")
        key = secrets.token_hex(16)
        try:
            fd = os.open(self._path(key), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                with os.fdopen(fd, "w") as stream:
                    stream.write(value)
                    stream.flush()
                    os.fsync(stream.fileno())
            except OSError:
                self.remove(key)
                raise
        except (ValueError, OSError):
            raise Problem("서버의 인증정보 저장 위치와 권한을 확인하세요.", 503) from None
        return key

    def headers(self, item):
        if item["auth"] == "none":
            return {}
        try:
            path = self._path(item["_secret"])
            if path.is_symlink() or path.stat().st_mode & 0o077:
                raise ValueError("secret_missing")
            secret = path.read_text()
            if not re.fullmatch(r"[!-~]{1,4096}", secret):
                raise ValueError("secret_missing")
        except (KeyError, OSError, ValueError):
            raise ValueError("secret_missing") from None
        if item["auth"] == "bearer":
            return {"Authorization":"Bearer " + secret}
        return {item["header"]:secret}

    def remove(self, key):
        if key:
            self._path(key).unlink(missing_ok=True)


class Sources(tuple):
    """The registry grants explicit selections and a separate opt-in public lookup."""
    registry: "Registry"


class Registry:
    def __init__(self, site):
        self.site = site
        self.store = site.work.state.store
        self.vault = Credentials(self.store.objects)
        self.personal_vault = Credentials(self.store.objects, "connector-personal")
        self.organizations = (site.usage.settings if site.usage else Settings(site.institution)).orgs
        self.configuration = Configuration()
        self.store.works_organizations = self.organizations
        self.store.works_origin = getattr(getattr(site, "config", None), "host", "")
        self.network = self.configuration.network
        self.provider = institution_oidc.configured(site,self.network)
        if self.provider:
            self.configuration.resources = self.provider.resources
        for profile in self.configuration.admin_profiles.values():
            if profile.public["kind"] == "clovanote":
                self.configuration.reserved.update(self.configuration.resources.get(
                    profile.public["oauth"], {}).get("endpoints", ()))
        if self.configuration.admin_profiles:
            from .connector_install import validate_profiles
            validate_profiles(self.configuration, self.provider)
        self.transport = self.network.transport
        with self.store.db() as db:
            db.require_tables("galpi_connectors", "galpi_connector_results", "galpi_connector_citations",
                              "galpi_connector_logins")
            if self.configuration.admin_profiles:
                db.require_tables("galpi_connector_history")
            if self.provider:
                db.require_tables("galpi_oauth")
            if self.configuration.entries:
                self.configuration.prepare(self.options(db))
        from .live import LiveSource
        sources = Sources(self.store.live_sources)
        self._live = [address for s in sources if isinstance(s, LiveSource)
                      and (address := s.bind_network(self.network))]
        self.explicit_only = frozenset(k for k, d in self.configuration.declarations.items()
                                       if d.item.get("_clovanote"))
        self.has_private = bool(self.explicit_only or any(
            p.public["kind"] == "clovanote" for p in self.configuration.admin_profiles.values()))
        self._provision()
        if self.configuration.internet_defaults:
            self._provision_defaults()
            self.network = self.configuration.runtime
            self.transport = self.network.transport
        sources.registry = self
        self.store.live_sources = sources

    def _active_addresses(self):
        with self.store.db() as db:
            return self._live + [item["endpoint"] for item in _all(db)
                                 if item["enabled"] and self.configuration.permitted(item)]

    async def _watch(self):
        while True:
            try:
                # Closed networks still need retries against the internal issuer.
                if self.network.allow_public:
                    addresses = await asyncio.to_thread(self._active_addresses)
                    await self.network.check(addresses)
                if self.provider:
                    await asyncio.to_thread(oauth_sessions.drain,self)
            except StorageUnavailable:
                # Retain the last state and retry after the database recovers.
                pass
            await asyncio.sleep(CHECK_INTERVAL)

    @asynccontextmanager
    async def monitor(self):
        if not self.network.allow_public and not self.provider:
            yield
            return
        task = asyncio.create_task(self._watch())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def _provision(self):
        if not self.configuration.has_file:
            # No routes are trusted. Preserve registrations for a later restart.
            return
        # Register as paused, invalidate earlier grants and commit before a probe.
        # Keep a revision counter even when a declaration disappears, so restoring
        # its stable ID cannot accidentally revive an old citation.
        declared = self.configuration.declarations
        probes = []
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = {row["id"]: row for row in _all(db)}
            for key, item in existing.items():
                if item.get("_builtin") or key in self.configuration.skipped:
                    continue
                if key in declared:
                    if "_managed" not in item:
                        raise ValueError("invalid_GALPI_CONNECTORS_FILE:conflict")
                    continue
                if item.get("_retired") or self.configuration.permitted(item):
                    continue
                if "_managed" in item:
                    item = dict(id=key, revision=item["revision"], _managed="", _retired=True)
                elif not (item["enabled"] or item["tested"]):
                    continue
                item.update(enabled=False, tested=False, revision=item["revision"]+1)
                _save(db, item)
                db.execute("DELETE FROM galpi_connector_results WHERE connector=?", (key,))
            for key, binding in declared.items():
                old = existing.get(key, {})
                if old.get("_managed") == binding.item["_managed"]:
                    continue  # Preserve operator pauses, errors and active editions.
                item = dict(binding.item, revision=old.get("revision", 0)+1,
                            enabled=bool(binding.item.get("_clovanote")), tested=False, error="", checked_at=0)
                _save(db, item)
                db.execute("DELETE FROM galpi_connector_results WHERE connector=?", (key,))
                if binding.query is not None:
                    probes.append((item, binding.query))
        if probes:
            # The server factory can itself run inside an event loop. MCP uses
            # an isolated loop just as in the administrator test route.
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=1) as executor:
                for item, query in probes:
                    _, error = executor.submit(self._probe, item, query).result()
                    with self.store.db() as db:
                        db.execute("BEGIN IMMEDIATE")
                        current = _one(db, item["id"])
                        if current != item:
                            continue
                        item.update(enabled=not error, tested=not error, error=error, checked_at=now(),
                                    revision=item["revision"]+1)
                        _save(db, item)

    def _provision_defaults(self):
        # Do not turn a missing deployment file into a switch to public services.
        # Keep operator decisions in the same store as all other registrations.
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = {row["id"]: row for row in _all(db)}
            custom = [c for c in existing.values() if not c.get("_builtin") and not c.get("_retired")]
            models = [m.id for m in self.site.models.profiles if m.id in shared.ACCOUNT_MODELS]
            if not models or (not self.configuration.has_file and any(
                    "_managed" in c or c.get("_route") for c in custom)):
                self.configuration.internet_defaults = False
                return
            self.configuration.prepare_defaults(models)
            defaults = []
            for key, binding in list(self.configuration.declarations.items()):
                if any(c.get("template") == binding.item["template"] for c in custom):
                    del self.configuration.declarations[key]
                    continue
                old = existing.get(key)
                if old and not old.get("_builtin"):
                    raise ValueError("invalid_GALPI_CONNECTORS_FILE:conflict")
                if old and self.configuration.permitted(old):
                    defaults.append(old)
                    continue
                # Activation of a shipped definition is not a successful network
                # test. Startup and catalog reads never submit sample queries.
                item = dict(binding.item, revision=old["revision"]+1 if old else 1,
                            enabled=old["enabled"] if old else True, tested=False, error="", checked_at=0)
                _save(db, item)
                if old:
                    db.execute("DELETE FROM galpi_connector_results WHERE connector=?", (key,))
                    tool_market_store.advance_default_connector(db, item)
                defaults.append(item)
            tool_market_store.ensure_default_connectors(db, defaults)

    def _require_route(self, item):
        if not self.configuration.permitted(item):
            raise Problem("서버에서 허용한 자료원 주소와 설정을 확인하세요.", 403)

    def options(self, db):
        accounts = {uid:(display or "사용자")+" · "+uid[:8] for uid, display in db.execute(
            "SELECT workspace,display_name FROM galpi_accounts WHERE first_login IS NOT NULL ORDER BY display_name,workspace")}
        models = {m.id:m.name for m in self.site.models.profiles if m.id in shared.ACCOUNT_MODELS and m.id != "offline"}
        orgs = sorted({self.organizations[u] for u in accounts if u in self.organizations})
        options: dict = dict(models=models,accounts=accounts,orgs=orgs)
        if self.provider:
            options["oauthProfiles"] = self.provider.resources
        return options

    def dashboard(self, db, result=None) -> dict:
        opts = self.options(db)
        if self.provider:
            opts["oauthProfiles"] = {k:v["label"] for k,v in self.provider.resources.items()}
        presets = {kind:dict(config, kind=kind, models=list(opts["models"]), audience="all", auth="none")
                   for kind, config in PRESETS.items()}
        items = []
        # Login counts, never per-user identifiers or credential handles.
        due = {key: count for key,count in db.execute("""SELECT connector,count(*)
            FROM galpi_connector_logins WHERE expires>? AND expires<=? GROUP BY connector""",
            (now(),now()+900))}
        for row in _all(db):
            if "_profile" in row or row.get("_retired") or (row.get("_builtin") and not self.configuration.permitted(row)):
                continue
            item = {k:v for k,v in row.items() if not k.startswith("_")}
            if portal.can_download(row):
                item["description"] = portal.FILE_DESCRIPTION
            item.update(managed="_managed" in row, builtin=bool(row.get("_builtin")),
                        internal=self.network.internal(row["endpoint"]),
                        supports_statistics=bool(aggregate.available(row, self.network)),
                        blocked=not self.configuration.permitted(row))
            if row["enabled"] and not item["blocked"] and self.network.offline(row["endpoint"]):
                item["offline"] = True
            if row["id"] in due:
                item["expiringLogins"] = due[row["id"]]
            items.append(item)
        return dict(items=sorted(items, key=lambda c:c["name"]), presets=presets, result=result or {},
                    templates=operations.template_options(self.network.allow_public or self.configuration.internet_defaults),
                    internet_defaults=self.configuration.internet_defaults,
                    allow_public=self.network.allow_public,
                    routes=[u for u in self.configuration.routes if u not in self.configuration.reserved], **opts)

    def _discover(self, data):
        """Credentials are scoped to the address explicitly entered for discovery."""
        from . import connector_discovery as discovery
        from .backend.mcp import list_tools

        kind = data.get("kind")
        local = kind == "openapi" and "document" in data
        address = _text(data.get("endpoint",""),2048,required=not local)
        if kind not in ("openapi","mcp"):
            raise Problem("OpenAPI 또는 MCP를 선택하세요.")
        headers = {}
        secret = ""
        if not local:
            if address in self.configuration.reserved:
                raise Problem("기관 연결 메뉴에서 시험하세요.",403)
            try:
                self.configuration.network.endpoint(address)
            except ValueError:
                raise Problem("서버에서 허용한 HTTPS 주소를 입력하세요.") from None
            auth = {"header": _text(data.get("header",""),80,required=False)}
            _authentication(auth,data)
            if auth["auth"] != "none":
                secret = data.get("secret","")
                if not isinstance(secret,str) or not re.fullmatch(r"[!-~]{1,4096}",secret):
                    raise Problem("명세 또는 도구를 불러올 인증값을 입력하세요.")
                headers = ({"Authorization":"Bearer "+secret} if auth["auth"]=="bearer"
                           else {auth["header"]:secret})
        if not _LIMIT.acquire(blocking=False):
            raise Problem(MESSAGES["busy"],503)
        try:
            if kind == "mcp":
                tools = asyncio.run(list_tools(address,transport=self.transport(address),auth_headers=headers))
                entries = discovery.mcp(tools,address)
            else:
                document = data.get("document") if local else request_bytes(
                    address,headers,self.transport(address),limit=discovery.MAX_DOCUMENT,
                    accept="application/json, application/yaml, text/yaml, */*").decode("utf-8-sig")
                entries = discovery.openapi(document,address,self.configuration.network)
            payload = dump(entries)
            if (secret and dump(secret)[1:-1] in payload) or len(payload.encode()) > 4_000_000:
                raise ValueError
            return entries
        except (ValueError, TypeError, AttributeError, KeyError, OSError, RuntimeError, OverflowError,
                httpx.HTTPError, httpx.InvalidURL):
            raise Problem("불러오지 못했습니다. 인증, 허용 주소와 OpenAPI 3 명세 또는 MCP 도구 목록을 확인하세요.") from None
        finally:
            _LIMIT.release()

    def _probe(self, item, probe, preview=None, *, operator=None):
        if "operations" not in item:
            return self._remote(item,"search",probe)
        records, error = self._remote(item,"search",probe["search"],preview=preview)
        if error or not records:
            return records, error or "시험할 자료가 없습니다. 조회 조건 또는 목록 경로를 확인하세요."
        if "read" in item["operations"]:
            supplied = dict(probe["read"])
            for arg in operations.public_inputs(item["operations"]["read"]):
                if arg["name"] in probe["search"]:
                    prior = probe["search"][arg["name"]]
                    supplied.setdefault(arg["name"],dump(prior) if "structure" in arg else prior)
            try:
                args = _arguments(item,"read",supplied,records[0]["locator"])
            except Problem as exc:
                return records, str(exc)
            # The original is a separate outbound request. A pause, edit or
            # permission change during search must stop it before dispatch.
            with self.store.db() as db:
                if operator is not None:
                    self._admin(db, *operator)
                    _current(db, item)
                elif _one(db, item["id"]) != item:
                    return [], STALE
            details, error = self._remote(item,"read",args,preview=preview,selected=records[0])
            if not error and preview is not None:
                preview["read_record"] = _reference(details[0])
        return records, error

    def _remote(self, item, action, value, scope=None, *, preview=None, check=None, selected=None):
        from . import connector_metrics
        if not scope and "_metrics_org" not in item:
            return self._fetch(item,action,value,scope,preview=preview,check=check,selected=selected)
        org=self.organizations.get(scope.owner.rsplit("-",1)[-1]) if scope else item["_metrics_org"]
        with connector_metrics.measure(self.store,org,item["id"]) as outcome:
            rows,error=self._fetch(item,action,value,scope,preview=preview,check=check,selected=selected)
            if error:
                match=re.fullmatch(r"자료원 응답 오류 \(HTTP ([0-9]{3})\)",error)
                outcome[0]=connector_metrics.reason(int(match[1])) if match else {
                    MESSAGES["remote_timeout"]:"시간 초과",MESSAGES["busy"]:"호출 제한",
                    MESSAGES["public_offline"]:"망 연결",MESSAGES["secret_missing"]:"인증"
                }.get(error,"연결·응답 오류")
            return rows,error

    def _fetch(self,item,action,value,scope,*,preview,check,selected):
        def transport_for(endpoint):
            from .connector_network import PublicTransport
            transport = self.transport(endpoint)
            if item.get("_builtin") and check and isinstance(transport, PublicTransport):
                transport.before_send = check
            return transport

        if not _LIMIT.acquire(blocking=False):
            return [], MESSAGES["busy"]
        try:
            self._require_route(item)
            if "_profile" in item and not self.configuration.permitted(item):
                raise Problem("기관 연결 설정이 변경되었습니다.",409)
            if item.get("_clovanote"):
                if scope is None or "_grant" not in item or item["_expires"] <= now():
                    raise Problem("클로바노트는 본인 계정으로만 조회할 수 있습니다.", 403)
                from .clovanote_source import fetch as fetch_notes
                return fetch_notes(self, item, scope, action, value, check), ""
            if "_profile" in item:
                headers = self.configuration.admin_profiles[item["_profile"]].headers
            elif scope is not None and item.get("personal"):
                if "_grant" not in item or item["_expires"] <= now():
                    raise Problem("개인 인증을 다시 확인하세요.", 403)
                headers = (oauth_sessions.headers(self,item) if item.get("oauth")
                           else self.personal_vault.headers(item))
            else:
                headers = (self.configuration.declarations[item["id"]].headers if "_managed" in item
                           else self.vault.headers(item))
            retried = False

            def read_once_more_if_interrupted(read):
                # At most one repeat per lookup, including all codebook pages.
                # A failed permission, malformed response or partial result is final.
                nonlocal retried
                try:
                    return read()
                except (httpx.ReadTimeout, httpx.RemoteProtocolError, httpx.HTTPStatusError) as exc:
                    if (retried or not check or not item.get("_builtin") or headers or item["auth"] != "none"
                            or item.get("template") not in ("kosis-search", "kosis-data")
                            or item["endpoint"] != operations.KOSIS_ENDPOINT
                            or isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code not in (502, 503, 504)):
                        raise
                    check()
                    retried = True
                    return read()

            if action == "aggregate":
                return read_once_more_if_interrupted(lambda: aggregate.collect(value, transport_for, headers, check)), ""
            law_plan = value if action == "consult_law" else None
            if (action == "search" and scope is not None and item.get("_builtin")
                    and item.get("template") in ("law-cases", "law-interpretations") and not value.get("full_text")):
                from .connector_law_links import reference_query
                law_plan = reference_query(item["template"], value["query"])
            if law_plan is not None:
                from . import connector_law_links, connector_openlaw
                if (not item.get("_builtin") or item["template"] != law_plan["template"]
                        or item["endpoint"] != connector_openlaw.ENDPOINT or item["auth"] != "none"
                        or headers or not check or item.get("personal")):
                    raise ValueError("invalid_endpoint")
                return connector_law_links.execute(law_plan, headers, transport_for(item["endpoint"]), check), ""
            if action == "analyze_file":
                if not portal.can_download(item) or headers or not check or not selected:
                    raise ValueError("invalid_endpoint")
                cache, options = value
                return [cache.analyze(selected, options, transport_for, check)], ""
            if action == "table_codes":
                # Only an admitted built-in can inspect the public table codebook.
                # Never use an operator-supplied endpoint, tool name or credentials.
                from . import connector_kosis_dimensions
                from .connector_adapter import tool_output
                endpoint = operations.KOSIS_ENDPOINT
                if (not item.get("_builtin") or item["template"] != "kosis-data" or item["endpoint"] != endpoint
                        or item["auth"] != "none" or headers or not check or scope is not None):
                    raise ValueError("invalid_endpoint")
                org, table = value
                connector_kosis._url(org, table)

                def request_page(page):
                    params = dict(orgId=org, tblId=table, type="ITM", pageSize=connector_kosis_dimensions.PAGE_SIZE)
                    if page > 1:
                        params["page"] = page
                    return read_once_more_if_interrupted(
                        lambda: tool_output(endpoint, "kosis_table_info", params, {}, transport_for(endpoint)))

                return [connector_kosis_dimensions.collect(table, request_page, check)], ""
            if "operations" in item:
                endpoint = item["operations"][action]["endpoint"]
                return read_once_more_if_interrupted(
                    lambda: operations.execute(item,action,value,headers,transport_for(endpoint),preview,selected=selected)), ""
            transport = connector_ca.transport(self, item, item["endpoint"])
            return fetch(item, action, value, headers=headers, transport=transport, scope=scope), ""
        except Problem:
            raise
        except Exception as exc:
            # Return only a bounded, recognized category. A remote exception
            # can contain a URL, credentials, a query or the entire response.
            code = str(exc) if isinstance(exc, ValueError) else ""
            if (item.get("enabled") and isinstance(exc, (socket.gaierror, httpx.ConnectError, httpx.ConnectTimeout))
                    and not self.network.internal(item["endpoint"])):
                self.network.disconnected(item["endpoint"])
                code = "public_offline"
            elif isinstance(exc, httpx.HTTPStatusError):
                code = "remote_http_" + str(exc.response.status_code)
            elif isinstance(exc, (httpx.TimeoutException, TimeoutError)):
                code = "remote_timeout"
            if re.fullmatch("remote_http_[0-9]{3}", code):
                return [], "자료원 응답 오류 (HTTP " + code[-3:] + ")"
            if item.get("_clovanote") and code == "empty_transcript":
                return [], "아직 확인할 수 있는 발언 기록이 없습니다."
            return [], MESSAGES.get(code, "자료원에 연결할 수 없습니다. 주소와 인증 설정을 확인하세요.")
        finally:
            _LIMIT.release()

    def market_admin(self, db, name, uid):
        duty = market_access.role(self, db, uid)
        if not duty or web_access.identify(db, name) != uid:
            raise Problem("담당자 권한을 확인하세요.", 403)
        return duty

    def admin_page(self, name, uid):
        with self.store.db() as db:
            if self.market_admin(db, name, uid) == "root":
                from . import connector_metrics, works_features
                result = self.dashboard(db)
                org=self.organizations.get(uid)
                labels={row["id"]:row["name"] for row in result["items"]}
                for row in _all(db):
                    profile=self.configuration.admin_profiles.get(row.get("_profile"))
                    if profile and profile.public["org"]==org:
                        labels[row["id"]]=row["name"]
                if org:
                    labels.update({"works/"+k:"네이버웍스 · "+v for k,v in works_features.LABELS.items()})
                result["metrics"]=connector_metrics.report(db,org,labels)
                result["worksAdmin"] = bool(self.organizations.get(uid) and not self.network.allow_public and not self.configuration.internet_defaults)
                result["office"] = any(p.public["org"] == self.organizations.get(uid)
                                       for p in self.configuration.admin_profiles.values())
                return result
            return dict(marketOnly=True, items=[], presets={}, accounts={}, models={}, orgs=[], allow_public=False)

    def admin(self, name, uid, data):
        action = data.get("action")
        if isinstance(action, str) and action.startswith("works."):
            from .works_admin import admin as works_admin
            return works_admin(self, name, uid, data)
        if isinstance(action, str) and action.startswith("office."):
            from . import connector_control
            result = connector_control.admin(self, name, uid, data)
            if self.provider and action in ("office.apply", "office.pause"):
                oauth_sessions.drain(self)
            return result
        if isinstance(action, str) and action.startswith("web."):
            from . import plugin_admin
            return plugin_admin.admin(self, name, uid, data)
        if isinstance(action, str) and action.startswith("market."):
            from . import tool_market
            with self.store.db() as db:
                db.execute("BEGIN" if action in ("market.list","market.history","market.formActivity") else "BEGIN IMMEDIATE")
                duty = self.market_admin(db, name, uid)
                if not market_access.allowed_action(duty, action):
                    raise Problem("이 작업은 담당 범위 밖입니다.", 403)
                return tool_market.admin(self, db, uid, data, name)
        if action == "discover":
            with self.store.db() as db:
                self._admin(db, name, uid)
            entries = self._discover(data)
            with self.store.db() as db:
                self._admin(db, name, uid)
            return dict(operations=entries)
        if action == "test":
            with self.store.db() as db:
                self._admin(db, name, uid)
                item = _current(db, data)
                if "_profile" in item:
                    raise Problem("기관 연결 메뉴에서 시험하세요.",403)
                self._require_route(item)
            preview = {}
            records, error = self._probe(item, _probe_input(item,data), preview, operator=(name,uid))
            with self.store.db() as db:
                db.execute("BEGIN IMMEDIATE")
                self._admin(db, name, uid)
                item = _current(db, data)
                if not self.network.offline(item["endpoint"]):
                    item.update(tested=not error, error=error, checked_at=now())
                    _save(db, item)
                return self.dashboard(db, dict(id=item["id"], message=error or f"연결 성공 · 검색 결과 {len(records)}건",
                                               records=[_reference(r) for r in records[:3]], **preview))
        retire_key = ""
        with self.store.db() as db:
            if action != "list":
                db.execute("BEGIN IMMEDIATE")
            self._admin(db, name, uid)
            if action == "list":
                return self.dashboard(db)
            if data.get("id") and "_profile" in _current(db, data):
                raise Problem("기관 연결 메뉴에서 변경하세요.",403)
            retired = []
            target = None
            if action in ("revokeLogins","revokeMember"):
                item = _current(db, data)
                if not item.get("personal"):
                    raise Problem("개인 인증 자료원을 선택하세요.")
                key = item["id"]
                if action == "revokeMember":
                    target = data.get("account")
                    if not isinstance(target,str) or target not in self.options(db)["accounts"]:
                        raise Problem("회수할 계정을 확인하세요.")
                message = "선택한 사용자 인증을 해제했습니다." if target else "모든 사용자 인증을 해제했습니다."
                tool_market_store.log_event(db,uid,"개인 인증 회수","connector",key,
                                              item["revision"],item["name"],target or "전체")
            elif action == "save":
                raw = data.get("config")
                if not isinstance(raw, dict):
                    raise Problem("등록할 설정을 확인하세요.")
                previous = _current(db, raw) if raw.get("id") else {}
                if "_managed" in previous or "_profile" in previous:
                    raise Problem("서버 설정 파일에서 수정하세요.", 403)
                item = _validate(raw, self.options(db), self.configuration.network)
                if item["endpoint"] in self.configuration.reserved or _read_endpoint(item) in self.configuration.reserved:
                    raise Problem("기관 연결 메뉴에서 등록하세요.",403)
                key = previous.get("id") or secrets.token_hex(16)
                item.update(id=key, revision=previous.get("revision", 0)+1, enabled=False,
                            checked_at=0, error="", tested=False, has_secret=item["auth"] != "none")
                retire_key = previous.get("_secret")
                if item["has_secret"]:
                    if data.get("secret"):
                        item["_secret"] = self.vault.create(data["secret"])
                    elif (retire_key and self.configuration.permitted(previous)
                          and bool(item.get("personal")) == bool(previous.get("personal"))
                          and item.get("oauth")==previous.get("oauth")
                          and all(item[k] == previous[k] for k in ("endpoint","kind","auth","header"))
                          and _read_endpoint(item) == _read_endpoint(previous)):
                        item["_secret"] = retire_key
                        retire_key = ""
                    else:
                        raise Problem("이 연결에 사용할 인증정보를 입력하세요.")
                _save(db, item)
                message = "저장했습니다. 연결 시험 후 활성화하세요."
            elif action in ("enable","pause","delete"):
                item = _current(db, data)
                key = item["id"]
                if item.get("_retired") or (action == "delete" and "_managed" in item):
                    raise Problem("서버 설정 파일에서 삭제하세요.", 403)
                if action == "enable":
                    self._require_route(item)
                if action == "delete":
                    tool_market_store.remove_source(db, "connector", key)
                    retired = logins.revoke(db,key)
                    db.execute("DELETE FROM galpi_connectors WHERE id=?", (key,))
                    retire_key = item.get("_secret")
                    message = "삭제했습니다."
                else:
                    if action == "enable" and (item["error"] or not (item["tested"] or item.get("_builtin") or item.get("_clovanote"))):
                        raise Problem("연결 시험에 성공한 뒤 활성화하세요.")
                    item.update(enabled=action == "enable", revision=item["revision"]+1)
                    _save(db, item)
                    if item.get("_builtin"):
                        tool_market_store.advance_default_connector(db, item)
                    message = "활성화했습니다." if item["enabled"] else "사용을 중지했습니다."
            else:
                raise Problem("요청을 확인하세요.")
            if target is None:
                db.execute("DELETE FROM galpi_connector_results WHERE connector=?", (key,))
            if action != "delete":
                retired = logins.revoke(db,key,target)
            response = self.dashboard(db, dict(id=key, message=message))
        logins.discard(self,retired)
        try:
            self.vault.remove(retire_key)
        except (ValueError, OSError):
            response["result"]["message"] += " 이전 인증 파일을 정리할 수 없습니다. 서버 권한을 확인하세요."
        return response

    def _admin(self, db, name, uid):
        if not self.site.ops.admin(uid) or web_access.identify(db,name) != uid:
            raise Problem("관리자만 이용할 수 있습니다.", 403)

    def allowed(self, item, uid, model):
        return bool(item and item["enabled"] and ("_org" not in item or item["_org"] == self.organizations.get(uid))
                    and model in item["models"] and self.configuration.permitted(item) and
                    (item["audience"] == "all" or uid in item["users"]
                     or self.organizations.get(uid) in item["orgs"]))

    def permitted(self, db, owner, destination, claims, *, history=False) -> set[str]:
        """Re-evaluate all relevant revisions with one registry read per check."""
        if not isinstance(owner, shared.Member):
            return set()
        model = owner.destinations.get(destination)
        uid = owner.rsplit("-", 1)[-1]
        if (not model or model not in self.site.models.for_workspace(db, uid) or market_access.recovering(db)
                or db.execute("SELECT 1 FROM settings WHERE name=? AND value='1'", ("work.suspended."+uid,)).fetchone()):
            return set()
        keys = {claim.split(".")[1] for claim in claims}
        rows = db.execute("""SELECT config FROM galpi_connectors
                             WHERE id IN (SELECT value FROM json_each(?))""", (dump(sorted(keys)),))
        items = (json.loads(row[0]) for row in rows)
        return {f"C.{item['id']}.{logins.claim(bound)}" for item in items
                if not (history and item.get("_clovanote")) and self.allowed(item, uid, model) and (bound := logins.current(self, db, uid, item))}

    def validate_reference(self, db, owner, key):
        """Editing a reference requires a personal grant. A shared id grants no access."""
        if not isinstance(owner, shared.Member):
            raise HTTPException(403, "editor_skill_connector")
        uid = owner.rsplit("-", 1)[-1]
        item = _one(db, key)
        if not any(self.allowed(item, uid, m) for m in self.site.models.for_workspace(db, uid)):
            raise HTTPException(403, "editor_skill_connector")

    def _scope(self, db, name, uid, model, workspace):
        if (web_access.identify(db, name) != uid or model not in shared.ACCOUNT_MODELS
                or db.execute("SELECT 1 FROM settings WHERE name=? AND value='1'", ("work.suspended."+uid,)).fetchone()
                or model not in self.site.models.for_workspace(db, uid)):
            raise Problem(UNAVAILABLE, 403)
        owner = shared.library(uid, model)
        row = db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()
        if not row:
            raise Problem(UNAVAILABLE, 403)
        require_workspace(db, owner, workspace)
        target = self.site.models.allowed[model].key.rsplit("/", 1)[0]
        return Scope(owner, workspace, target, row[0], False, False)

    def _source(self, db, data, uid, model):
        item = _current(db, data)
        if market_access.recovering(db) or not self.allowed(item, uid, model):
            raise Problem(UNAVAILABLE, 403)
        if self.network.offline(item["endpoint"]):
            raise Problem(MESSAGES["public_offline"], 503)
        bound = logins.current(self,db,uid,item)
        if not bound:
            raise Problem("개인 인증이 필요하거나 만료되었습니다. 자료원을 다시 선택하세요.", 403)
        return bound

    @staticmethod
    def _result(db, token, scope, model):
        if not isinstance(token, str) or not IDENT.fullmatch(token):
            raise Problem(EXPIRED, 409)
        row = db.execute("""SELECT connector,revision,payload FROM galpi_connector_results
                            WHERE token=? AND owner=? AND workspace=? AND model=? AND epoch=? AND expires>?""",
                         (token, scope.owner, scope.workspace, model, scope.epoch, now())).fetchone()
        if not row:
            raise Problem(EXPIRED, 409)
        return row[0], row[1], json.loads(row[2])

    def user(self, name, uid, data, *, cancelled=None, expected_claim=None, roster=False):
        model = _text(data.get("model"), 80)
        space = label(_text(data.get("workspace", ""), 200, required=False))
        action = data.get("action")
        if action in ("tools.list","tools.call"):
            from .connector_tools import dispatch
            return dispatch(self,name,uid,dict(data,model=model,workspace=space),cancelled)
        if self.provider and action in ("list","search","read","aggregate","select"):
            with self.store.db() as db:
                self._scope(db,name,uid,model,space)
                if action!="list" and not self.allowed(_current(db,data),uid,model):
                    raise Problem(UNAVAILABLE,403)
            oauth_sessions.prepare(self,uid,None if action=="list" else data.get("id"),strict=action!="list")
        if action in ("credential","disconnect"):
            return logins.change(self,name,uid,model,space,data)
        with self.store.db() as db:
            market = isinstance(action, str) and action.startswith("market.")
            if market:
                db.execute("BEGIN" if action in ("market.list", "market.shortcuts") else "BEGIN IMMEDIATE")
            if action in ("auto.get", "auto.set", "auto.chat"):
                db.execute("BEGIN" if action == "auto.get" else "BEGIN IMMEDIATE")
            scope = self._scope(db, name, uid, model, space)
            if market:
                from . import tool_market
                return tool_market.user(self, db, uid, model, data)
            if market_access.recovering(db):
                raise Problem("복구 후 관리자 확인이 필요합니다.", 503)
            if action in ("auto.get", "auto.set", "auto.chat"):
                from . import connector_preferences
                return connector_preferences.user(self, db, uid, model, dict(data, workspace=space))
            if action == "list":
                eligible = [c for c in _all(db) if self.allowed(c, uid, model)]
                result: dict = dict(items=[
                    dict(id=c["id"], revision=c["revision"], name=c["name"],
                         description=portal.FILE_DESCRIPTION if portal.can_download(c) else c["description"],
                         host=self.network.endpoint(c["endpoint"]).host,
                         kind=c["kind"], can_read=self._can_read(c),
                         **logins.state(self,db,uid,c), fixed=c["kind"]=="get" and not c["search_param"], **self._conditions(c))
                    for c in sorted(eligible, key=lambda c:c["name"]) if not self.network.offline(c["endpoint"])
                ])
                connector_kosis.link_tables(eligible, result["items"])
                if len(eligible) > len(result["items"]):
                    result["offline"] = True
                if "tokens" in data:
                    tokens = data["tokens"]
                    if (not isinstance(tokens, list) or len(tokens) > MAX_CONNECTOR_PICKS
                            or any(not isinstance(t, str) or not IDENT.fullmatch(t) for t in tokens)):
                        raise Problem("선택한 자료를 확인하세요.")
                    question = data.get("question", "")
                    if not isinstance(question, str) or len(question) > 12_000:
                        raise Problem("미리 볼 질문의 길이를 확인하세요.")
                    selected = self._selections(db, scope, model, tokens, preview=not question.strip())
                    result["valid"] = list(selected)
                    if question.strip():
                        result["previews"] = {
                            token:project(hit, question) for token, (_, payload) in selected.items()
                            if "statistics" in (hit := json.loads(payload))
                        }
                return result
            item = self._source(db, data, uid, model)
            if roster and (not item.get("_clovanote") or action!="read" or expected_claim is None):
                raise Problem(UNAVAILABLE,403)
            if expected_claim is not None and logins.claim(item) != expected_claim:
                raise Problem(EXPIRED,409)
            if action == "search":
                value = (_arguments(item,action,data.get("values",{})) if "operations" in item else _query(data, item))
                if item.get("_clovanote"):
                    cursor = ""
                    if data.get("cursor"):
                        key, revision, page = self._result(db, data["cursor"], scope, model)
                        if ((key, revision) != (item["id"], logins.claim(item)) or not page.get("page")
                                or page["page"][0] != digest(value.encode())):
                            raise Problem(EXPIRED, 409)
                        cursor = page["page"][1]
                    value = (value, cursor)
            elif action == "select" and item.get("_clovanote"):
                key, revision, hit = self._result(db, data.get("token"), scope, model)
                if ((key, revision) != (item["id"], logins.claim(item)) or hit.get("stage") != "read"):
                    raise Problem(EXPIRED, 409)
                value = hit["locator"]
            elif action == "aggregate":
                try:
                    value = aggregate.plan(item, self.network, data)
                except operations.InvalidInput as exc:
                    raise Problem(str(exc)) from None
            elif action in ("read", "analyze_file", "consult_law"):
                key, revision, hit = self._result(db, data.get("token"), scope, model)
                if (key,revision) != (item["id"],logins.claim(item)) or not self._can_read(item) or not hit.get("locator"):
                    raise Problem(EXPIRED, 409)
                if item.get("_clovanote") and hit.get("stage") != "search":
                    raise Problem(EXPIRED, 409)
                if action == "consult_law":
                    from .connector_law_links import manual_request
                    if not item.get("_builtin") or item.get("template") != "law":
                        raise Problem(UNAVAILABLE, 403)
                    try:
                        value = manual_request(data.get("values"), hit["locator"])
                    except ValueError:
                        raise Problem("조문은 제3조 또는 제3조의2처럼 입력하고, 두 기준일은 날짜순으로 지정하세요. 검색어는 2~40자로 입력하세요.") from None
                elif action == "analyze_file":
                    from .connector_auto_inputs import analysis_options
                    if not portal.can_download(item) or not portal.file_locator(hit):
                        raise Problem(UNAVAILABLE, 403)
                    try:
                        value = portal.TurnFile(), analysis_options(data.get("values", {}))
                    except ValueError:
                        raise Problem(MESSAGES["table_options"]) from None
                else:
                    value = (_arguments(item,action,data.get("values",{}),hit["locator"])
                             if "operations" in item else hit["locator"])
            else:
                raise Problem("요청을 확인하세요.")

        def recheck():
            if cancelled and cancelled.is_set():
                raise Problem("조회가 취소되었습니다.", 409)
            with self.store.db() as db:
                if self._scope(db, name, uid, model, space) != scope:
                    raise Problem(UNAVAILABLE, 403)
                if logins.claim(self._source(db, data, uid, model)) != logins.claim(item):
                    raise Problem(EXPIRED, 409)
                if action in ("analyze_file", "consult_law"):
                    self._result(db, data.get("token"), scope, model)

        # Never hold a database transaction open over a network call.
        operation = "attendees" if roster else "read" if action == "select" else action
        records, error = self._remote(item, operation, value, scope, check=recheck,
                                      selected=hit if action in ("read", "analyze_file") else None)
        if cancelled and cancelled.is_set():
            raise Problem("조회가 취소되었습니다.", 409)
        with self.store.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._scope(db, name, uid, model, space) != scope:
                raise Problem(UNAVAILABLE, 403)
            current = self._source(db, data, uid, model)
            if logins.claim(current) != logins.claim(item):
                raise Problem(EXPIRED, 409)
            if action in ("read", "select", "analyze_file", "consult_law"):
                self._result(db, data.get("token"), scope, model)
                if action == "select" and not error and (not records or _reference(records[0]) != _reference(hit)):
                    raise Problem("녹취록이 변경됐습니다. 다시 미리보기 후 선택하세요.", 409)
            if error == MESSAGES["public_offline"]:
                # Built-ins retry on demand, without a background health check.
                # A temporary outage must not turn into a failed operator test.
                raise Problem(error, 503)
            if error and action in ("analyze_file", "consult_law"):
                # A missing edition or unsupported file does not disable the source.
                raise Problem(error, 422)
            if error and current.get("personal"):
                if error in (MESSAGES["secret_missing"],"자료원 응답 오류 (HTTP 401)","자료원 응답 오류 (HTTP 403)"):
                    retired = logins.revoke(db,current["id"],uid)
                    error = "개인 인증이 거부됐습니다. 본인의 인증값과 자료원 권한을 확인하세요."
                else:
                    retired = []
            elif error:
                current.update(error=error, checked_at=now())
                _save(db, current)
            else:
                from .tool_market_store import record_use
                if "_profile" in current and current.get("_clovanote") and action == "search":
                    # Only mark that an authenticated lookup succeeded. Never store member handles here.
                    saved = _one(db,current["id"])
                    if saved and not saved.get("_verified_at"):
                        _save(db,dict(saved,_verified_at=now()))
                if roster:
                    record_use(db,uid,"connector",current["id"])
                    return records[0]
                result = self._remember(db, current, records, scope, model, action)
                if result["records"]:
                    record_use(db, uid, "connector", current["id"])
                if records and action=="search" and records[0].get("cursor"):
                    result["nextCursor"]=records[0]["cursor"]
                if records and action=="read" and records[0].get("file"):
                    result["file"]=records[0]["file"]
                return result
        if current.get("personal"):
            logins.discard(self, retired)
            raise Problem(error, 401 if retired else 502)
        raise Problem(error, 502)

    def _conditions(self,item):
        if item.get("_clovanote"):
            return dict(clovanote=True, cursorInput="cursor")
        info = {}
        if spec := aggregate.available(item, self.network):
            info["statistics"] = spec
        if "operations" not in item:
            return info
        ops = item["operations"]
        if item.get("_builtin") and item.get("template") == "law":
            info["lawTools"] = True
        info["inputs"] = operations.public_inputs(ops["search"])
        if ops.get("read", {}).get("profile", "").endswith("-detail"):
            info["guidance"] = True
        if ops["search"]["fields"].get("cursor"):
            info["cursorInput"]=operations.cursor_input(ops["search"])
        if "read" in ops:
            info.update(read_inputs=operations.public_inputs(ops["read"]),
                        read_host=self.network.endpoint(ops["read"]["endpoint"]).host)
        return info

    @staticmethod
    def _can_read(item):
        if "operations" in item:
            return "read" in item["operations"]
        return (item["kind"] in ("worldbank", "learn", "json")
                or bool(item["read_tool"] if item["kind"] == "mcp" else item["read_param"]))

    def _remember(self, db, item, records, scope, model, action):
        db.execute("DELETE FROM galpi_connector_results WHERE expires<=?", (now(),))
        response = []
        expires = now() + MAX_AGE
        if item.get("personal"):
            expires = min(expires, item["_expires"])
        for record in records:
            token = secrets.token_hex(16)
            readable = bool(action == "search" and self._can_read(item) and record.get("locator"))
            payload = dict(_snapshot(record), locator=record.get("locator") if readable else "")
            if item.get("_clovanote"):
                payload.update(stage=action, locator=record["locator"])
                if record.get("page"):
                    payload["page"] = record["page"]
            db.execute("""INSERT INTO galpi_connector_results
                       (token,connector,revision,owner,workspace,model,epoch,expires,payload)
                       VALUES(?,?,?,?,?,?,?,?,?)""",
                       (token, item["id"], logins.claim(item), scope.owner, scope.workspace, model,
                        scope.epoch, expires, dump(payload)))
            response.append(dict(_reference(record), token=token, can_read=readable, expires=expires,
                                 selection_id=_selection_id(item["id"], item["revision"], record)))
            if readable and portal.can_download(item) and portal.file_locator(record):
                response[-1]["can_analyze"] = True
            if action == "analyze_file":
                response[-1]["analysis_columns"] = record["analysis_columns"]
                response[-1]["analysis_groups"] = record.get("analysis_groups", [])
            if "statistics" in record:
                response[-1]["statistics"] = {k:v for k,v in record["statistics"].items()
                                              if k in ("count", "pages", "missing", "tables", "caption")}
        # Bound unused search previews even if a client never opens one.
        db.execute("""DELETE FROM galpi_connector_results WHERE token IN (
                      SELECT token FROM galpi_connector_results WHERE owner=?
                      ORDER BY expires DESC,ctid DESC OFFSET 200)""", (scope.owner,))
        result = dict(records=response)
        if item.get("_clovanote") and records and records[0].get("page"):
            result["nextCursor"] = response[0]["token"]
        return result

    def _selections(self, db, scope, model, tokens, *, preview=False):
        """Check the whole set against one DB snapshot. Never refresh expired grants."""
        if not tokens or market_access.recovering(db):
            return {}
        uid = scope.owner.rsplit("-", 1)[-1]
        rows = db.execute("""SELECT r.token, r.revision, c.config, CASE WHEN ?=1 THEN NULL ELSE r.payload END,
                           CASE WHEN (c.config::jsonb->>'_clovanote') IS NOT NULL THEN r.payload::jsonb->>'stage' END
                    FROM galpi_connector_results r JOIN galpi_connectors c ON c.id=r.connector
                    WHERE r.owner=? AND r.workspace=? AND r.model=? AND r.epoch=? AND r.expires>?
                    AND r.token IN (SELECT value FROM json_each(?))""",
                          (preview, scope.owner, scope.workspace, model, scope.epoch, now(), dump(tokens)))
        allowed = {}
        for token, revision, config, payload, stage in rows:
            item = json.loads(config)
            if item.get("_clovanote") and stage != "select":
                continue
            bound = logins.current(self,db,uid,item)
            if bound and logins.claim(bound) == revision and self.allowed(item, uid, model):
                allowed[token] = (bound, payload)
        return {t:allowed[t] for t in tokens if t in allowed}

    def bind(self, db, view, tokens, model, *, question="", verified=None):
        owner, _, epoch, destination, space = view.scope
        scope = Scope(owner, space, destination, epoch, False, False)
        selected = self._selections(db, scope, model, tokens)
        if any(token not in selected for token in tokens):
            raise HTTPException(409, "connector_selection_expired")
        records = {}
        for token, (item, payload) in selected.items():
            source = json.loads(payload)
            hit = _snapshot(source)
            if item.get("_clovanote"):
                if self.provider is None or (verified or {}).get(token) != (item["_grant"], hit["version"]):
                    raise HTTPException(409, "connector_selection_expired")
                hit["_note"] = self.provider.seal(hit["version"], source["locator"])
                view.private_transcript = True
                view.auto_memory = False
            key, revision = item["id"], logins.claim(item)
            identity = _selection_id(key, revision, hit)
            if identity not in records:
                # Freeze exactly what is shown in the question-specific preview.
                # The original table and rows remain in the private citation.
                if "statistics" in hit:
                    hit["body"] = project(hit, question)
                records[identity] = dict(hit, claim=f"C.{key}.{revision}", name=item["name"])
        view.connector_records = tuple(records.values())


def matches_source(view, connection):
    """A skill may constrain an explicit selection but can never initiate a search."""
    records = getattr(view, "connector_records", ())
    if not records:
        return not connection["required"]
    return all(r["claim"].split(".")[1] == connection["id"] for r in records)


def skill_use(view, connection):
    if not matches_source(view, connection):
        raise HTTPException(409, "skill_source_required")
    records = getattr(view, "connector_records", ())
    if not records:
        return dict(used=False)
    return dict(used=True, name=records[0]["name"], version=", ".join(dict.fromkeys(r["version"] for r in records)))


def _sources(turn, records):
    # Keep C.<connector>.<revision> as the grant and retain old single-result links.
    for slot, record in enumerate(records):
        # Automatic lookup can add another result after S numbers were issued.
        suffix = f"~{slot}" if len(records) > 1 or record.get("_automatic") else ""
        yield record["claim"] + "." + turn + suffix, record


def add_passages(run, frame, records):
    from .connector_openlaw import reference_detail

    for source, record in _sources(run.turn, records):
        title = record["name"] + " · " + record["title"]
        ref = run.evidence.cite(source, "자료원 조회", title)
        run.evidence.refs[int(ref[1:])-1].update(version=record["version"], **reference_detail(record))
        passage = dict(_reference(record), source_name=record["name"], ref=ref)
        if "statistics" in record:
            # The citation retains the complete query URL. Avoid repeating
            # potentially hundreds of query parameters and country codes.
            passage.pop("url", None)
        frame.records.append(passage)


def guard(db, run):
    """Revocation covers material derived from earlier turns and documents too."""
    view = run.store
    claims = {ref["source"].rsplit(".", 1)[0] for ref in run.evidence.refs if ref["source"].startswith("C.")}
    claims.update(r["claim"] for r in getattr(view, "connector_records", ()))
    if grants := getattr(view, "connector_grants", None):
        used = shared.used_records(run)
        claims.update(claim for claim, ids in grants.items() if not ids.isdisjoint(used))
    if claims:
        check(db, view.store, run.owner, run.provider.key, claims)


def check(db, store, owner, destination, claims):
    registry = getattr(store.live_sources, "registry", None)
    if not registry or not claims.issubset(registry.permitted(db, owner, destination, claims)):
        raise PermissionError("source_changed")


def citation(db, store, owner, turn, ref, checks=None):
    provider = turn["provider"].partition("/history=")[0]
    try:
        check(db, store, owner, provider, {ref["source"].rsplit(".", 1)[0]})
    except PermissionError:
        raise HTTPException(404, "reference_unavailable") from None
    _, key, revision, target = ref["source"].split(".")
    original, multiple, _ = target.partition("~")
    # One immutable snapshot per question. Resolve only the authorized source,
    # including its connector, revision and position, even on a copied citation.
    row = db.execute("""SELECT c.payload FROM galpi_connector_citations c JOIN turns t ON c.turn=t.id
                         WHERE c.turn=? AND c.connector=? AND c.revision=? AND t.owner=? AND t.epoch=?
                         AND t.status='completed' AND t.workspace=?""",
                     (original, "collection" if multiple else key, 1 if multiple else int(revision),
                      owner, turn["epoch"], turn["workspace"])).fetchone()
    if not row:
        raise HTTPException(404, "reference_unavailable")
    content = json.loads(row[0])
    if multiple:
        content = content.get(ref["source"])
        if not content:
            raise HTTPException(404, "reference_unavailable")
    if "_note" in content:
        if checks is None:
            raise HTTPException(404, "reference_unavailable")
        from .clovanote_source import verify_citation
        from functools import partial
        checks.append(partial(verify_citation, store.live_sources.registry, owner, key, int(revision),
                              turn["workspace"], turn["epoch"], content))
    result = dict(ref, excerpt=content["body"], url=content.get("url"), version=content["version"],
                  updated=content["updated"])
    if "statistics" in content:
        result["statistics"] = content["statistics"]
    return result


def persist(db, run, records):
    if len(records) == 1 and not records[0].get("_automatic"):
        _, key, revision = records[0]["claim"].split(".")
        payload = _snapshot(records[0])
    else:
        # Non-hex tag and format version distinguish bundles from legacy rows
        # without a schema migration. Every entry carries its own grant in its key.
        key, revision = "collection", 1
        payload = {source:_snapshot(record) for source, record in _sources(run.turn, records)}
    db.execute("INSERT INTO galpi_connector_citations VALUES(?,?,?,?)",
               (run.turn, key, int(revision), dump(payload)))
