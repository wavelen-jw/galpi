"""Read-only protocol adapters for administrator-approved, explicitly selected sources.

The caller resolves permissions, supplies secret headers and pins the connection.
Only a locator from an earlier search may be used for a read. No response URL
is treated as the address of an HTTP request.
"""
import asyncio
from datetime import date, datetime, timezone
import hashlib
import json
import re
from urllib.parse import parse_qsl, urlsplit

import httpx

from .backend.mcp import read_tool
from .connector_discovery import DIMENSIONS, dimension_label
from .live import LiveSource
from .skills import KEY, Scope

MAX_RESPONSE = 1_500_000
MAX_BODY = 100_000
MAX_RESULTS = 20
_TRUNCATED = "\n\n[본문이 길어 일부만 표시합니다.]"


class _Failure(ValueError):
    pass


def _safe_url(raw, host):
    if (not isinstance(raw, str) or not 0 < len(raw) <= 2048 or "\\" in raw
            or not raw.isprintable() or any(c.isspace() for c in raw)):
        return ""
    try:
        url = urlsplit(raw)
        if url.scheme != "https" or url.netloc.lower() != host:
            return ""
        if url.query:
            # Learn uses versioned URLs (e.g. ?view=azure-dotnet) for
            # API references. Do not forward arbitrary query strings.
            options = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
            if host != "learn.microsoft.com" or not options or not all(
                k in {"view", "tabs", "pivots", "preserve-view"} and re.fullmatch(r"[a-zA-Z0-9_,.:-]+", v)
                for k, v in options
            ):
                return ""
        return raw
    except ValueError:
        pass
    return ""


def _row(title, body, url, *, locator="", version="", updated=0):
    if not isinstance(body, str) or not body.strip():
        raise _Failure("remote_format")
    if not isinstance(title, str) or not title.strip():
        title = urlsplit(url).hostname or "자료"
    if not isinstance(version, str) or not version.strip():
        version = hashlib.sha256(body.encode()).hexdigest()[:16]
    if len(body) > MAX_BODY:
        body = body[:MAX_BODY-len(_TRUNCATED)] + _TRUNCATED
    if not isinstance(locator, str) or len(locator) > 2048 or not locator.isprintable():
        locator = ""
    if any("\x00" in text or re.search(r"[\ud800-\udfff]", text) for text in (title, body, version)):
        raise _Failure("remote_format")
    return dict(title=title.strip()[:200], body=body, url=url, locator=locator,
                version=version.strip()[:120], updated=updated if type(updated) is int and 0 <= updated < 253402300800 else 0)


def request_bytes(url, headers, transport, *, method="GET", body=None, limit=MAX_RESPONSE, accept="application/json", media=None):
    with httpx.Client(headers=headers, transport=transport, timeout=12,
                      follow_redirects=False, trust_env=False) as api:
        with api.stream(method, url, headers={"Accept":accept}, json=body) as response:
            response.raise_for_status()
            if media is not None:
                media.append(response.headers.get("content-type","").split(";")[0].strip().lower())
                media.append(response.charset_encoding or "utf-8")
            raw = bytearray()
            for chunk in response.iter_bytes():
                if len(raw) + len(chunk) > limit:
                    raise _Failure("remote_too_large")
                raw.extend(chunk)
    return bytes(raw)


def _get(url, headers, transport):
    return json.loads(request_bytes(url, headers, transport))


def _worldbank(endpoint, operation, value, headers, transport):
    url = httpx.URL(endpoint)
    years = re.findall(r"(?<!\d)[0-9]{4}(?!\d)", value)
    if operation == "read" and years != [value]:
        raise _Failure("invalid_locator")
    if years and "date" not in url.params:
        period = years[0] if len(years) == 1 else min(years) + ":" + max(years)
        url = url.copy_set_param("date", period)
    data = _get(url, headers, transport)
    meta, records = data
    revision = meta["lastupdated"]
    updated = int(datetime.combine(date.fromisoformat(revision), datetime.min.time(), timezone.utc).timestamp())
    if records is None and not meta["total"]:
        return []
    if not isinstance(records, list):
        raise _Failure("remote_format")
    rows = []
    for item in records:
        year, number = item["date"], item["value"]
        if number is None or (years and not min(years) <= year <= max(years)):
            continue
        country, indicator = item["country"]["value"], item["indicator"]["value"]
        code, iso = item["indicator"]["id"], item["countryiso3code"]
        if iso == "KOR":
            country = "대한민국"
        unit = item.get("unit") or ""
        if code == "SP.POP.TOTL":
            indicator, unit = "총인구", "명"
        title = f"{country} · {indicator} · {year}년"
        body = (f"{title}\n{number:,}{unit}\n\n세계은행 · {iso} / {code}\n"
                f"갱신일 {revision}")
        rows.append(_row(title, body, str(url.copy_set_param("date", year)),
                         locator=year, version=revision, updated=updated))
        if len(rows) == MAX_RESULTS:
            break
    return rows


def _post(config, operation, value, headers, transport, scope):
    # Keep the original Galpi JSON POST contract, including exact key matching.
    scope = scope or Scope("probe", "", "probe", 0, False, False)
    source = LiveSource(name="registered", description="Registered API", owner=scope.owner,
                        workspace=scope.workspace, destination=scope.destination,
                        endpoint=config["endpoint"], headers=headers, transport=transport)
    if operation == "read":
        entry = source.read(scope, value)
        records = [entry] if entry else []
    else:
        records = source.search(scope, value)
    url = str(httpx.URL(config["endpoint"]).copy_with(query=None))
    if any(not isinstance(r.key, str) or not KEY.fullmatch(r.key) for r in records):
        raise _Failure("remote_format")
    return [_row(r.title, r.body, url, locator=r.key, version=r.version, updated=r.updated)
            for r in records[:MAX_RESULTS]]


def _tool(config, operation, value, headers, transport):
    if config["kind"] == "learn":
        if operation == "read" and not _safe_url(value, "learn.microsoft.com"):
            raise _Failure("invalid_locator")
        tool, param = (("microsoft_docs_search", "query") if operation == "search"
                       else ("microsoft_docs_fetch", "url"))
    else:
        tool = config.get(operation + "_tool")
        if not tool:
            raise _Failure("read_unavailable")
        param = config.get(operation + "_param") or ("query" if operation == "search" else "key")
    return tool_output(config["endpoint"], tool, {param:value}, headers, transport)


def tool_output(endpoint, tool, arguments, headers, transport, *, parse_float=None, document_list=False):
    result = asyncio.run(read_tool(endpoint, tool, arguments,
                                   transport=transport, auth_headers=headers, parse_float=parse_float))
    if not isinstance(result, dict) or result.get("isError"):
        raise _Failure("remote_tool")
    data = result.get("structuredContent")
    if data is not None:
        return data
    parts = [p["text"] for p in result["content"] if p.get("type") == "text"]
    if not parts:
        raise _Failure("remote_format")
    text = "\n\n".join(parts)
    try:
        return json.loads(text, parse_float=parse_float)
    except json.JSONDecodeError:
        # Some search tools return a separate JSON text block per hit.
        # Keep prose, mixed content and multi-part original documents intact.
        if document_list and len(parts) > 1:
            try:
                records = [json.loads(part, parse_float=parse_float) for part in parts]
            except json.JSONDecodeError:
                return text
            if all(isinstance(r, dict) for r in records):
                return records
        return text


def _learn(data, operation, value):
    if operation == "read":
        if not isinstance(data, str):
            data = data["content"]
        title = data.strip().splitlines()[0].lstrip("# ")
        return [_row(title, data, value, locator=value)]
    rows = []
    for item in data["results"][:MAX_RESULTS]:
        url = _safe_url(item["contentUrl"], "learn.microsoft.com")
        if url:
            rows.append(_row(item["title"], item["content"], url, locator=url))
    if not rows and data["results"]:
        raise _Failure("remote_format")
    return rows


def _number(value):
    return type(value) in (int,float) or (
        isinstance(value,str) and len(value) < 128 and
        bool(re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?%?",
                          value.strip())))


def _dimensions(record):
    # Old registrations may have mapped only the measure. Keep known, short
    # labels from that same record, never arbitrary nested data or other rows.
    selected = {}
    for key, value in record.items():
        if not isinstance(key,str) or len(key)>80 or "." in key or not (label := dimension_label(key)):
            continue
        if isinstance(value,dict):
            key = next((k for k in ("name","label","value") if k in value),None)
            if key is None:
                continue
            value = value[key]
        if (isinstance(value,(dict,list)) or len(str(value)) > 240 or not str(value).isprintable()
                or "://" in str(value)):
            continue
        selected.setdefault(label,value)
    return [(key,selected[key]) for key in DIMENSIONS if key in selected]


def format_columns(columns):
    lines = []
    for label, value in columns:
        text = str(value).strip() if value is not None else ""
        if isinstance(value,bool):
            text = text.lower()
        lines.append(label + " | " + (text or "자료에 없음"))
    return "\n".join(lines)


def numeric_body(record, value):
    columns = _dimensions(record) if isinstance(record,dict) else []
    return format_columns([*columns, ("값",value)])


def _generic(data, config, operation, value):
    endpoint = httpx.URL(config["endpoint"])
    base = str(endpoint.copy_with(query=None))
    read = config.get("read_param") if config["kind"] == "get" else config.get("read_tool")
    if isinstance(data, dict):
        for name in ("records", "results", "items"):
            if isinstance(data.get(name), list):
                data = data[name]
                break
    if data is None:
        return []
    items = data if isinstance(data, list) else [data]
    rows = []
    for item in items[:MAX_RESULTS]:
        fields = item if isinstance(item, dict) else {}
        raw_key = fields.get("key", fields.get("id"))
        key = str(raw_key) if type(raw_key) in (str, int) else ""
        if operation == "read" and ((key and key != value) or len(items) != 1):
            raise _Failure("invalid_locator")
        url = _safe_url(fields.get("url", fields.get("contentUrl")), endpoint.host) or base
        title = fields.get("title", fields.get("name"))
        body = fields.get("body", fields.get("content", fields.get("text", item)))
        if _number(body):
            body = numeric_body(item,body)
        elif not isinstance(body, str):
            body = json.dumps(item, ensure_ascii=False, indent=2, allow_nan=False)
        rows.append(_row(title, body, url, locator=key if read else "",
                         version=fields.get("version", ""), updated=fields.get("updated", 0)))
    return rows


def fetch(config: dict, operation: str, value: str, *, headers: dict, transport, scope=None) -> list[dict]:
    """Blocking. Call in a worker thread, after checking the current grant."""
    try:
        if operation not in ("search", "read") or not isinstance(value, str):
            raise _Failure("invalid_locator")
        kind = config["kind"]
        if kind == "worldbank":
            rows = _worldbank(config["endpoint"], operation, value, headers, transport)
        elif kind == "json":
            rows = _post(config, operation, value, headers, transport, scope)
        elif kind == "get":
            param = config.get(operation + "_param")
            if operation == "read" and not param:
                raise _Failure("read_unavailable")
            url = httpx.URL(config["endpoint"])
            data = _get(url.copy_set_param(param, value) if param else url, headers, transport)
            rows = _generic(data, config, operation, value)
        elif kind in ("mcp", "learn"):
            data = _tool(config, operation, value, headers, transport)
            rows = _learn(data, operation, value) if kind == "learn" else _generic(data, config, operation, value)
        else:
            raise _Failure("remote_format")
        if headers:
            for raw in headers.values():
                secret = raw.removeprefix("Bearer ")
                if secret and any(secret in part for row in rows for part in row.values() if isinstance(part, str)):
                    raise _Failure("remote_format")
        return rows
    except _Failure:
        raise
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, OSError, RuntimeError,
            OverflowError, httpx.HTTPError, httpx.InvalidURL) as exc:
        # LiveSource normalizes remote exceptions. Classify its cause only;
        # response bodies, exception messages, URLs and headers stay private.
        cause = exc.__context__ if str(exc) == "live_source_unavailable" else exc
        if isinstance(cause, httpx.HTTPStatusError):
            code = "remote_http_" + str(cause.response.status_code)
        elif isinstance(cause, (httpx.TimeoutException, TimeoutError)):
            code = "remote_timeout"
        elif isinstance(cause, (httpx.HTTPError, OSError)):
            code = "remote_unavailable"
        elif str(cause) == "mcp_size_limit":
            code = "remote_too_large"
        elif str(cause) == "mcp_remote_error":
            code = "remote_tool"
        else:
            code = "remote_format"
        raise ValueError(code) from None
