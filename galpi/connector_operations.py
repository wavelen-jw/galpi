"""Reviewed operation bindings used by admin tests, deployments and member queries."""
from datetime import date, datetime, timezone
import csv
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
from io import StringIO
import json
import math
import re
from urllib.parse import urlsplit

import httpx

from . import connector_datagokr, connector_evidence, connector_kosis, connector_law, connector_openlaw
from .connector_adapter import (
    MAX_RESULTS, _number, _row, _safe_url, format_columns, numeric_body, request_bytes, tool_output,
)
from .connector_discovery import SECRET, structure, write_operation
from .connector_network import operation_url


NAME = re.compile(r"[a-zA-Z0-9_.-]{1,80}")
PRIVATE = re.compile(r"pass(word|wd)|credential|secret|authorization|api[-_]?key|access[-_]?token|^token$|^cookie$", re.I)
FIELDS = {"list", "id", "title", "body", "url", "version", "updated", "cursor"}
STATISTICS_KEYS = {"subject", "period", "value", "indicator", "unit", "source", "fixed_unit",
                   "total", "pages", "page", "page_size"}


# Only these server-owned templates can enable response transformations. Neither
# discovered schemas nor manually submitted operations can select a profile.
_TEMPLATES = {**connector_law.templates(), **connector_evidence.templates(), **connector_kosis.templates()}


KOSIS_ENDPOINT = "https://kosismcp2026.vercel.app/api/mcp"


_INTERNET = {
    **{key: (connector_openlaw.ENDPOINT, spec) for key, spec in connector_openlaw.templates().items()},
    "public-data": (connector_datagokr.ENDPOINT, connector_datagokr.template()),
    **{key: (KOSIS_ENDPOINT, _TEMPLATES[key]) for key in ("kosis-search", "kosis-data")},
}


def internet_endpoints():
    return ({endpoint for endpoint, _ in _INTERNET.values()} |
            {connector_datagokr.DETAIL_ENDPOINT, *connector_datagokr.DOWNLOAD_ENDPOINTS})


def supported_template(key):
    return isinstance(key, str) and key in _TEMPLATES


def template_options(allow_public):
    options = {}
    internet = _INTERNET if allow_public else {}
    for key, internal in _TEMPLATES.items():
        endpoint, spec = internet.get(key, ("", internal))
        operations = spec["operations"]
        options[key] = dict(name=spec["name"], description=spec["description"],
                            kind="mcp" if operations["search"]["method"] == "MCP" else "openapi",
                            endpoint=endpoint,
                            tools=[op.get("tool") or op["name"] for op in operations.values()],
                            guidance=key in connector_evidence.DETAILS)
    return options


class InvalidInput(ValueError):
    """Safe display messages only. Never interpolate submitted data."""


def _string(value, limit=80):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip()


def _scalar(kind, value, limit=500):
    if isinstance(value, str):
        value = value.strip()
        if not _string(value, limit):
            raise ValueError
    if kind == "string" and isinstance(value, str):
        return value
    if kind == "date" and isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return date.fromisoformat(value).isoformat()
    if kind == "boolean":
        if type(value) is bool:
            return value
        if value in ("true", "false"):
            return value == "true"
    if kind == "integer" and type(value) in (int, str) and re.fullmatch(r"-?[0-9]{1,16}", str(value)):
        if abs(int(value)) < 2**53:
            return int(value)
    if kind == "number" and type(value) in (float, int, str):
        if re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", str(value)) and math.isfinite(float(value)):
            return float(value)
    raise ValueError


def _structured(schema, value):
    kind = schema["type"]
    if kind == "object":
        props = schema["properties"]
        if not isinstance(value,dict) or value.keys()-props.keys() or set(schema["required"])-value.keys():
            raise ValueError
        return {key:_structured(props[key],child) for key,child in value.items()}
    if kind == "array":
        if not isinstance(value,list) or len(value)>100:
            raise ValueError
        return [_structured(schema["items"],child) for child in value]
    return _scalar(kind,value)


def _inputs(rows, method, url):
    if not isinstance(rows, list) or len(rows) > 32:
        raise ValueError
    inputs = []
    allowed = {"GET":{"path","query"}, "POST":{"path","query","body"}, "MCP":{"argument"}}
    names = set()
    for raw in rows:
        if not isinstance(raw, dict) or raw.keys() - {"name","label","in","type","required","default","choices","structure"}:
            raise ValueError
        key, kind = raw["name"], raw["type"]
        if (not NAME.fullmatch(key) or key in names or key in {"__proto__", "constructor", "prototype"}
                or SECRET.search(key) or raw["in"] not in allowed[method]
                or kind not in {"string","date","integer","number","boolean","array","object"} or type(raw["required"]) is not bool
                or (raw["in"] == "path" and not raw["required"])
                or (raw["in"] == "query" and key in url.params)):
            raise ValueError
        names.add(key)
        entry = dict(raw, label=raw.get("label") or key)
        if not _string(entry["label"]):
            raise ValueError
        if kind in ("array","object"):
            if raw["in"] not in ("argument","body") or "default" in raw or "choices" in raw:
                raise InvalidInput("배열·객체 입력은 JSON 본문 또는 MCP 인수에서 기본값과 선택지를 비워 두세요.")
            shape = structure({},raw.get("structure"))
            if shape["type"] != kind or shape != raw["structure"]:
                raise ValueError
        elif "structure" in raw:
            raise ValueError
        if "choices" in raw:
            if not isinstance(raw["choices"], list) or len(raw["choices"]) > 64:
                raise ValueError
            entry["choices"] = [_scalar(kind, v) for v in raw["choices"]]
        if "default" in raw:
            entry["default"] = _scalar(kind, raw["default"])
            if entry.get("choices") and entry["default"] not in entry["choices"]:
                raise ValueError
        inputs.append(entry)
    return inputs


def cursor_input(op):
    return next((i["name"] for i in op["inputs"] if i["type"]=="string" and not i["required"]
                 and not i.get("choices") and "default" not in i and i["in"]!="path"
                 and i["name"].lower().replace("_","") in ("cursor","after")),None)


def _path(path):
    if (not _string(path,240) or len(path.split(".")) > 24 or "" in path.split(".")
            or re.search(r"[\[\]*]", path)):
        raise InvalidInput("필드 경로는 점으로 구분하세요. 배열 위치에는 0부터 시작하는 숫자를 씁니다.")
    return path


def _attributes(rows):
    if not isinstance(rows,list) or len(rows) > 32:
        raise InvalidInput("표시 항목은 작업별로 32개까지 지정할 수 있습니다.")
    attributes = []
    labels, paths = set(), set()
    for row in rows:
        if not isinstance(row,dict) or row.keys() != {"label","path"} or not _string(row["label"]):
            raise InvalidInput("표시할 항목 이름과 경로를 확인하세요.")
        label, path = row["label"], _path(row["path"]).removeprefix("$.")
        if label in labels or path in paths:
            raise InvalidInput("항목 이름과 경로를 중복 없이 지정하세요.")
        if any(SECRET.search(key) for key in path.split(".")):
            raise InvalidInput("인증정보는 표시 항목에 포함할 수 없습니다.")
        labels.add(label)
        paths.add(path)
        attributes.append(dict(label=label,path=path))
    return attributes


def _statistics(op, raw):
    """Only reviewed paths and existing integer parameters can drive a full query."""
    required = {"subject", "period", "value", "total"}
    if (not isinstance(raw, dict) or raw.keys() - STATISTICS_KEYS or not required <= raw.keys()
            or "list" not in op["fields"]):
        raise InvalidInput("전체 집계에는 목록 경로와 대상·시점·값·전체 건수 경로가 필요합니다.")
    if any(SECRET.search(part) for part in op["fields"]["list"].split(".")):
        raise InvalidInput("인증정보를 포함하는 목록은 집계할 수 없습니다.")
    result = {}
    for key, value in raw.items():
        if key == "fixed_unit":
            if not _string(value):
                raise InvalidInput("기본 단위는 80자 이내로 지정하세요.")
        elif key in ("page", "page_size"):
            arg = next((i for i in op["inputs"] if i["name"] == value), None)
            if (not arg or arg["type"] != "integer" or raw.get("page") == raw.get("page_size")
                    or (key == "page" and (arg.get("choices") or arg.get("default",1) < 1))
                    or (key == "page_size" and arg.get("default",0) < 1)):
                raise InvalidInput("페이지 번호는 선택값 제한이 없는 정수, 페이지 크기는 양수 기본값이 있는 별도 정수 입력을 선택하세요.")
        else:
            value = _path(value).removeprefix("$.")
            if key in ("total", "pages"):
                value = value.removeprefix("@.")
            if value in ("$", "@") or any(SECRET.search(part) for part in value.split(".")):
                raise InvalidInput("인증정보를 제외한 개별 통계 필드의 경로를 지정하세요.")
        result[key] = value
    if len({result[k] for k in ("subject", "period", "value")}) != 3:
        raise InvalidInput("대상·시점·값은 서로 다른 필드를 지정하세요.")
    return result


def validate(config, raw, network):
    """Store only the fields we execute. The discovery document is never saved."""
    ops = raw.get("operations")
    profiles = {}
    if "template" in raw:
        key = raw["template"]
        if (not supported_template(key) or "operations" in raw
                or any(raw.get(k) for k in ("search_tool", "read_tool", "search_param", "read_param"))):
            raise InvalidInput("행정자료 서식과 직접 입력한 작업은 함께 사용할 수 없습니다.")
        config["template"] = key
        spec = _TEMPLATES[key]
        # Only the exact public endpoint uses the internet adapter. A private
        # registration retains its own MCP contract, even on mixed networks.
        if not network.internal(config["endpoint"]):
            official, public_spec = _INTERNET[key]
            if httpx.URL(config["endpoint"]).host.rstrip(".") == httpx.URL(official).host:
                if config["endpoint"] != official:
                    raise InvalidInput("공개 자료원의 기본 연결 주소를 확인하세요.")
                if config.get("auth", "none") != "none":
                    raise InvalidInput("이 공개 자료원은 인증 없이 이용합니다. 기관 인증값은 전송할 수 없습니다.")
                spec = public_spec
        config["description"] = config.get("description") or spec["description"]
        ops = {}
        for role, operation in spec["operations"].items():
            op = {"endpoint":config["endpoint"], **operation}
            profiles[role] = op.pop("profile")
            ops[role] = op
    if (not isinstance(ops, dict) or ops.keys() - {"search","read"} or "search" not in ops
            or config["kind"] not in ("openapi","mcp") or raw.get("read_only") is not True):
        raise InvalidInput("검색 기능을 지정하고 읽기 전용 여부를 확인하세요.")
    saved = {}
    base = network.endpoint(config["endpoint"])
    for role, op in ops.items():
        if not isinstance(op, dict) or op.keys() - {
            "method","endpoint","name","tool","inputs","id_input","fields","attributes","statistics",
        }:
            raise ValueError
        ep, method = op["endpoint"], op["method"]
        if not _string(ep, 2048) or role == "search" and ep != config["endpoint"]:
            raise ValueError
        url = network.endpoint(ep)
        if url.netloc != base.netloc or network.internal(ep) != network.internal(config["endpoint"]):
            raise InvalidInput("검색과 원문 조회는 같은 호스트·포트와 접속 정책을 사용해야 합니다.")
        name = op.get("name") or op.get("tool") or method
        if not _string(name, 160) or write_operation(name):
            raise InvalidInput("조회 전용 작업만 등록하세요.")
        out = dict(method=method, name=name, endpoint=ep)
        if config["kind"] == "mcp":
            if (ep != config["endpoint"] or method != "MCP"
                    or not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", op["tool"]) or write_operation(op["tool"])):
                raise InvalidInput("읽기 전용 MCP 도구 이름과 서버 주소를 확인하세요.")
            out["tool"] = op["tool"]
        elif profiles.get(role) == "datagokr-search":
            # The portal calls its read-only list selectDataSetList. Use the
            # exact reviewed GET here. Generic write checks stay unchanged.
            if method != "GET" or ep != connector_datagokr.ENDPOINT:
                raise ValueError
        elif method not in ("GET", "POST") or write_operation(url.path):
            raise InvalidInput("조회 전용 GET 또는 POST 작업을 선택하세요.")
        inputs = out["inputs"] = _inputs(op["inputs"], method, url)
        segments = {i["name"]:"sample" for i in inputs if i["in"]=="path"}
        if profiles.get(role) == "datagokr-detail":
            segments["resource"] = "fileData.json"
        operation_url(ep, segments)
        if role == "read":
            if not any(i["name"] == op.get("id_input") and "structure" not in i for i in inputs):
                raise InvalidInput("검색 결과의 식별자를 전달할 원문 입력 항목을 지정하세요.")
            out["id_input"] = op["id_input"]
            config["_read_route"] = network.fingerprint(ep)
        fields = op.get("fields", {})
        if not isinstance(fields, dict) or fields.keys() - FIELDS:
            raise ValueError
        out["fields"] = {}
        for key, path in fields.items():
            if path == "":
                continue
            if key=="cursor" and (role!="search" or not cursor_input(out)):
                raise InvalidInput("검색 조건에 선택 입력 문자열 cursor 또는 after을 지정하세요.")
            out["fields"][key] = _path(path)
        if attributes := _attributes(op.get("attributes", [])):
            out["attributes"] = attributes
        if "statistics" in op:
            if role != "search":
                raise InvalidInput("전체 집계는 검색 기능에만 지정할 수 있습니다.")
            out["statistics"] = _statistics(out, op["statistics"])
        if role in profiles:
            out["profile"] = profiles[role]
        saved[role] = out
    config.update(operations=saved, read_only=True)


def public_inputs(op):
    return [{k:v for k,v in arg.items() if k != "in"} for arg in op["inputs"] if arg["name"] != op.get("id_input")]


def values(op, raw, *, locator=None):
    """An original can be selected only with an ID from a server-held search hit."""
    inputs = op["inputs"]
    key = op.get("id_input")
    if not isinstance(raw, dict) or raw.keys() - {i["name"] for i in inputs if i["name"] != key}:
        raise InvalidInput("등록된 조회 조건만 입력하세요.")
    result = {}
    for arg in inputs:
        name = arg["name"]
        value = locator if name == key else raw.get(name, arg.get("default"))
        if value is None or value == "":
            if name == key or arg["required"]:
                raise InvalidInput("필수 조회 조건을 모두 입력하세요.")
            continue
        try:
            if "structure" in arg:
                if not isinstance(value,str) or len(value)>4096:
                    raise ValueError
                try:
                    value = _structured(arg["structure"],json.loads(value))
                except (ValueError,RecursionError,TypeError):
                    raise InvalidInput(arg["label"]+"의 JSON 구조와 필수 항목을 확인하세요.") from None
            else:
                value = _scalar(arg["type"], value, 2048 if name == key else 500)
            if arg.get("choices") and value not in arg["choices"]:
                raise ValueError
        except InvalidInput:
            raise
        except (ValueError, OverflowError):
            raise InvalidInput("조회 조건의 자료형과 허용값을 확인하세요.") from None
        result[name] = value
    if op.get("profile") == "kosis-data":
        try:
            connector_kosis.validate_args(result)
        except ValueError:
            raise InvalidInput("통계표·분류 코드와 조회 주기, 시작·종료 시점을 확인하세요.") from None
    if op.get("profile", "").startswith("openlaw-"):
        try:
            connector_openlaw.arguments(op["profile"], result)
        except (ValueError, TypeError, KeyError):
            raise InvalidInput("법령 검색어와 조회할 조문 번호를 확인하세요.") from None
    if op.get("profile", "").startswith("law-") and len(result.get("query", "")) > 200:
        raise InvalidInput("법령 검색어는 200자까지 입력하세요.")
    return result


def _find(record, path):
    if not path or path == "$":
        return record
    for part in path.removeprefix("$.").split("."):
        if isinstance(record, dict) and part in record:
            record = record[part]
        elif isinstance(record, list) and re.fullmatch("[0-9]{1,6}", part) and int(part) < len(record):
            record = record[int(part)]
        else:
            raise ValueError("mapping")
    return record


def _text(value):
    if isinstance(value, (dict,list)):
        return json.dumps(value,ensure_ascii=False,allow_nan=False)
    return str(value) if value is not None else ""


def _field(data, record, path):
    # Keep "$" and "$.field" relative to each record for legacy mappings.
    # "@." explicitly addresses shared metadata outside the results list.
    return _find(data,path[2:]) if path.startswith("@.") else _find(record,path)


def _body(data, record, op, value):
    attributes = op.get("attributes")
    if not attributes:
        return numeric_body(record,value) if _number(value) else _text(value)
    columns = []
    main = op["fields"].get("body","").removeprefix("$.")
    for item in attributes:
        path = item["path"]
        cell = _field(data,record,path)
        if isinstance(cell,(dict,list)):
            raise ValueError("mapping")
        columns.append((item["label"],cell))
        if path == main:
            main = ""  # The administrator's label replaces the default.
    if not main:
        return format_columns(columns)
    if _number(value) or value is None or (isinstance(value,str) and not value.strip()):
        return format_columns([*columns, ("값",value)])
    return format_columns(columns) + "\n\n" + _text(value)


def _timestamp(value):
    if type(value) is int:
        return value
    if isinstance(value, str):
        try:
            when = datetime.fromisoformat(value)
            return int((when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp())
        except (ValueError, OverflowError, OSError):
            pass
    return 0


def _map(data, op, address, locator, need_id, *, selected=None):
    fields = op["fields"]
    records = _field(data,data,fields.get("list",""))
    if fields.get("list") and not isinstance(records,list) and fields["list"]!="$":
        raise ValueError("mapping")
    records = records if isinstance(records,list) else [records]
    if locator is not None and len(records) != 1:
        raise ValueError("mapping")
    rows = []
    for record in records[:MAX_RESULTS]:
        def get(name, *keys, default=None):
            if name in fields:
                return _field(data,record,fields[name])
            if isinstance(record,dict):
                for key in keys:
                    if key in record:
                        return record[key]
            return default
        raw_id = get("id","id","key","contentUrl","url")
        key = str(raw_id) if type(raw_id) in (str,int) else ""
        explicit_id = "id" in fields or (isinstance(record,dict) and ("id" in record or "key" in record))
        if (need_id and not _string(key,2048)) or (locator is not None and explicit_id and key != locator):
            raise ValueError("mapping")
        host = urlsplit(str(address)).netloc.lower()
        if need_id and "://" in key and not _safe_url(key,host):
            raise ValueError("mapping")
        raw_url = get("url","url","contentUrl")
        # A citation URL is display-only. Never pass it to operation_url or
        # reuse it as a read locator, even if the official source is recognized.
        profile = op.get("profile", "")
        if profile.startswith(("openlaw-", "datagokr-")):
            url = (connector_openlaw.citation(profile, raw_url) if profile.startswith("openlaw-")
                   else connector_evidence.citation("data-v1", raw_url))
            if not url:
                raise ValueError("remote_format")
        else:
            url = connector_evidence.citation(profile, raw_url) or _safe_url(raw_url,host) or _safe_url(locator,host)
        body = _body(data,record,op,get("body","body","content","text",default=record))
        if not body.strip():
            raise ValueError("mapping")
        title = _text(get("title","title","name"))
        if not title and isinstance(record,str) and body.lstrip().startswith("#"):
            title = body.lstrip().splitlines()[0].lstrip("# ")
        if locator is not None and selected:
            # A body-only read can use the verified search result's display
            # metadata. Never inherit its excerpt, revision or timestamp.
            if not title.strip():
                title = selected["title"]
            url = url or _safe_url(selected.get("url"), host)
        url = url or str(address.copy_with(query=None))
        rows.append(_row(title,body,url,locator=key if need_id else "",
                         version=_text(get("version","version")),updated=_timestamp(get("updated","updated"))))
    return rows


def _sample(data, budget):
    # Small structural sample only, kept out of persisted config and user responses.
    if budget[0] <= 0:
        return "…"
    budget[0] -= 1
    if isinstance(data, list):
        return [_sample(v,budget) for v in data[:3] if budget[0] > 0]
    if isinstance(data, dict):
        return {k[:128]:_sample(v,budget) for k,v in data.items() if budget[0] > 0}
    return data[:512] if isinstance(data,str) else data


def _scrub(data, headers):
    secrets = [v.removeprefix("Bearer ") for v in headers.values()]
    def clean(value, depth):
        if depth > 48:
            raise ValueError("remote_format")
        if isinstance(value, dict):
            return {k:clean(v,depth+1) for k,v in value.items() if not PRIVATE.search(k)}
        if isinstance(value, list):
            return [clean(v,depth+1) for v in value]
        if isinstance(value,str):
            if any(s in value for s in secrets) or "\0" in value:
                raise ValueError("remote_format")
            value.encode("utf-8")
        if isinstance(value,float) and not math.isfinite(value):
            raise ValueError("remote_format")
        return value
    result = clean(data,0)
    # Field names are also untrusted strings.
    text = json.dumps(result,ensure_ascii=False,allow_nan=False)
    text.encode()
    if any(json.dumps(s)[1:-1] in text for s in secrets):
        raise ValueError("remote_format")
    return result


class Original:
    # Bytes never enter search results, stored citations, model context or admin preview.
    def __init__(self, raw, media):
        if media=="application/pdf" and raw.startswith(b"%PDF-") and b"%%EOF" in raw[-1024:]:
            self.ext="pdf"
        elif media in ("application/hwp+zip","application/vnd.hancom.hwpx","application/vnd.hancom.hwpx+zip"):
            with ZipFile(BytesIO(raw)) as archive:
                if (len(archive.infolist())>512 or sum(i.file_size for i in archive.infolist())>24000000
                        or not {"Contents/content.hpf","Contents/section0.xml"}<=set(archive.namelist())):
                    raise ValueError("remote_format")
            self.ext="hwpx"
        else:
            raise ValueError("remote_format")
        self.raw=raw


def response(op, args, headers, transport, *, parse_float=None, document_list=False):
    """Run one approved operation. Statistics retain decimal literals before mapping."""
    address = httpx.URL(op["endpoint"])
    profile = op.get("profile", "")
    if profile.startswith("datagokr-"):
        result, address = connector_datagokr.response(op, args, headers, transport)
        return _scrub(result, headers), address
    if op["method"] == "MCP":
        arguments = args
        if profile.startswith("openlaw-"):
            arguments = connector_openlaw.arguments(profile,args)
        data = tool_output(op["endpoint"],op["tool"],arguments,headers,transport,
                           parse_float=parse_float, document_list=document_list)
    else:
        def group(place):
            return {i["name"]:args[i["name"]] for i in op["inputs"] if i["in"]==place and i["name"] in args}
        address = operation_url(op["endpoint"], group("path"), transport)
        url = address.copy_merge_params(group("query"))
        body = group("body") if op["method"]=="POST" else None
        media = []
        raw = request_bytes(url,headers,transport,method=op["method"],body=body,media=media,
                            accept="application/json, text/plain, text/markdown, text/csv"+(
                                "" if document_list or parse_float else ", application/pdf, application/hwp+zip"))
        encoding="cp949" if media[1].lower() in ("euc-kr","ks_c_5601-1987","cp949","windows-949") else "utf-8-sig"
        if media[0] in ("application/pdf","application/hwp+zip","application/vnd.hancom.hwpx","application/vnd.hancom.hwpx+zip") and not document_list and not parse_float:
            if any(v.removeprefix("Bearer ").encode() in raw for v in headers.values()):
                raise ValueError("remote_format")
            return Original(raw,media[0]),address
        if media[0] in ("text/plain","text/markdown") and not document_list:
            data = raw.decode(encoding)
        elif media[0]=="text/csv" and document_list:
            reader = csv.reader(StringIO(raw.decode(encoding)),strict=True)
            try:
                keys = next(reader,[])
                if not keys or len(keys)>100 or len(set(keys))!=len(keys) or not all(keys):
                    raise ValueError("mapping")
                data = []
                for row in reader:
                    if len(row)!=len(keys):
                        raise ValueError("mapping")
                    data.append(dict(zip(keys,row)))
                    if len(data)>=MAX_RESULTS:
                        break
            except csv.Error:
                raise ValueError("mapping") from None
        else:
            data = json.loads(raw,parse_float=parse_float)
    data = _scrub(data, headers)
    if profile:
        if profile.startswith("openlaw-"):
            data = connector_openlaw.normalize(profile, data, args)
        elif profile.startswith("law-"):
            data = connector_law.normalize(profile, data, args)
        elif profile.startswith("kosis-"):
            data = connector_kosis.normalize(profile, data, args, aggregate=parse_float is not None)
        else:
            data = connector_evidence.normalize(profile, data, args)
    return data, address


def execute(item, action, args, headers, transport, sample, *, selected=None):
    op = item["operations"][action]
    data, address = response(op,args,headers,transport,document_list=action=="search")
    if isinstance(data,Original):
        name=(selected or {}).get("title") or "문서"
        row=_row(name,f"{data.ext.upper()} 원본 · {len(data.raw):,}바이트", (selected or {}).get("url",""),
                 version=sha256(data.raw).hexdigest()[:16])
        if sample is None:
            return [dict(row, file=dict(ext=data.ext, base64=b64encode(data.raw).decode("ascii")))]
        return [row]
    if sample is not None:
        sample["sample" if action=="search" else "read_sample"] = _sample(data,[160])
    locator = str(args[op["id_input"]]) if action=="read" else None
    if selected and selected.get("url") == str(httpx.URL(item["endpoint"]).copy_with(query=None)):
        # A generic search endpoint is less specific than the read request.
        selected = {"title":selected["title"]}
    rows=_map(data,op,address,locator,action=="search" and "read" in item["operations"],selected=selected)
    if rows and (path:=op["fields"].get("cursor")):
        try:
            cursor=_find(data,path)
        except ValueError:
            cursor=None  # A final page may omit the cursor.
        if cursor and cursor!=args.get(cursor_input(op)):
            if not _string(cursor,500) or "://" in cursor:
                raise ValueError("mapping")
            rows[0]["cursor"]=cursor
    return rows
