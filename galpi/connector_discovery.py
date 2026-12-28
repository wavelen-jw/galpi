"""Translate untrusted OpenAPI and MCP catalogues into reviewable, inert suggestions."""
from datetime import date
import json
import math
import re
from urllib.parse import unquote, urljoin, urlsplit

import yaml

from .connector_network import operation_url

MAX_DOCUMENT = 2 * 1024 * 1024
MAX_OPERATIONS = 256
NAME = re.compile(r"[A-Za-z0-9_.-]{1,80}")
SECRET = re.compile(r"password|passwd|credential|secret|authorization|token|api[-_.]?key|signature|^auth$|^cookie$", re.I)
WRITE = {"create", "delete", "remove", "insert", "upload", "update", "modify", "edit", "replace",
         "submit", "publish", "patch", "send", "set", "put", "write", "append", "upsert", "drop", "erase", "save", "add"}
INPUT_ERROR = "입력 구조를 확인하세요. 배열·객체는 명시된 구조의 JSON 본문·MCP 인수만 지원합니다."
ADDRESS_ERROR = "허용된 HTTPS 서버와 경로를 확인하세요."
WRITE_ERROR = "조회용 작업만 등록할 수 있습니다."
REF_ERROR = "명세에 포함된 순환하지 않는 로컬 참조만 지원합니다."


def write_operation(name: str) -> bool:
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return bool(WRITE.intersection(re.findall(r"[a-z]+", words.lower())))


def _text(value, limit=180):
    if isinstance(value, str):
        value = " ".join(value.split())[:limit].strip()
        if value.isprintable():
            return value
    return ""


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


class _Loader(yaml.SafeLoader):
    """Deny aliases, explicit tags, duplicate keys and deep or very large node trees."""
    depth = nodes = 0

    def compose_node(self, parent, index):
        self.depth += 1
        self.nodes += 1
        if (self.depth > 48 or self.nodes > 100_000 or self.check_event(yaml.AliasEvent)
                or self.peek_event().tag is not None):
            raise ValueError
        node = super().compose_node(parent, index)
        self.depth -= 1
        return node

    def construct_mapping(self, node, deep=False):
        pairs = []
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode) or key.value == "<<":
                raise ValueError
            pairs.append((key.value, self.construct_object(value, deep=deep)))
        return _unique(pairs)


def _document(document):
    if not isinstance(document, str):
        raise ValueError("invalid_spec")
    if len(document) > MAX_DOCUMENT or len(document.encode(errors="replace")) > MAX_DOCUMENT:
        raise ValueError("spec_size_limit")
    try:
        try:
            data = json.loads(document, object_pairs_hook=_unique)
        except json.JSONDecodeError:
            loader = _Loader(document)
            try:
                data = loader.get_single_data()
            finally:
                loader.dispose()
        if (not isinstance(data, dict) or not re.fullmatch(r"3\.\d+\.\d+", str(data.get("openapi")))
                or not isinstance(data.get("paths"), dict)):
            raise ValueError
        return data
    except (TypeError, ValueError, RecursionError, OverflowError, AttributeError, yaml.YAMLError):
        raise ValueError("invalid_spec") from None


def _resolve(root, node):
    """Follow bounded JSON Pointers within this one document. Never open a URI."""
    seen = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if (not isinstance(ref, str) or not ref.startswith("#/") or len(ref) > 1024
                or len(seen) >= 16 or ref in seen):
            raise ValueError(REF_ERROR)
        seen.add(ref)
        node = root
        for part in unquote(ref[2:]).split("/"):
            if not isinstance(node, dict):
                raise ValueError(REF_ERROR)
            node = node.get(part.replace("~1", "/").replace("~0", "~"))
        if not isinstance(node, dict):
            raise ValueError(REF_ERROR)
    if not isinstance(node, dict):
        raise ValueError(INPUT_ERROR)
    return node


def _type(schema):
    kind = schema.get("type")
    if isinstance(kind, list):
        types = [t for t in kind if t != "null"]
        kind = types[0] if len(types) == 1 else "union"
    if kind == "string" and schema.get("format") == "date":
        return "date"
    if not kind:
        return "object" if "properties" in schema else "array" if "items" in schema else "string"
    return kind


def _value(value, kind):
    if isinstance(value, date):
        value = value.isoformat()
    if kind in ("string", "date"):
        if isinstance(value,str) and value.strip() and len(value) <= 500 and value.isprintable():
            if kind == "date":
                try:
                    return date.fromisoformat(value).isoformat()
                except ValueError:
                    return None
            return value.strip()
    elif kind == "boolean" and type(value) is bool:
        return value
    elif isinstance(value,(int,float)) and not isinstance(value,bool) and abs(value) < 2**53 and math.isfinite(value):
        if kind == "number" or type(value) is int:
            return value
    return None


def structure(root, node, depth=0, budget=None):
    """Bounded subset for JSON inputs. Do not retain descriptions, examples or credentials."""
    if budget is None:
        budget = [64]
    budget[0] -= 1
    schema = _resolve(root, node)
    if (depth > 5 or budget[0] < 0 or schema.get("format") == "password"
            or schema.get("writeOnly") or any(k in schema for k in ("anyOf","oneOf","allOf"))):
        raise ValueError(INPUT_ERROR)
    kind = _type(schema)
    if kind == "object":
        props = schema.get("properties")
        required = schema.get("required", [])
        if (not isinstance(props,dict) or not props or not isinstance(required,list)
                or any(not isinstance(k,str) or k not in props for k in required)):
            raise ValueError(INPUT_ERROR)
        fields = {}
        for k, child in props.items():
            if (not isinstance(k,str) or not NAME.fullmatch(k) or SECRET.search(k)
                    or k in ("__proto__", "prototype", "constructor") or _resolve(root,child).get("readOnly")):
                raise ValueError(INPUT_ERROR)
            fields[k] = structure(root,child,depth+1,budget)
        return dict(type=kind, properties=fields, required=list(dict.fromkeys(required)))
    if kind == "array" and isinstance(schema.get("items"),dict):
        return dict(type=kind, items=structure(root,schema["items"],depth+1,budget))
    if kind in ("string","integer","number","boolean","date"):
        return dict(type=kind)
    raise ValueError(INPUT_ERROR)


def _input(inputs, root, name, location, required, schema, label=""):
    schema = _resolve(root, schema)
    if (not isinstance(name, str) or not NAME.fullmatch(name)
            or name in {"__proto__", "prototype", "constructor"}
            or len(inputs) >= 32 or any(i["name"] == name for i in inputs)):
        raise ValueError("입력 항목 수나 이름이 지원 범위를 벗어났거나 중복됩니다.")
    if SECRET.search(name) or schema.get("format") == "password" or schema.get("writeOnly"):
        raise ValueError("인증정보는 입력 항목 대신 서버의 인증 설정으로 지정하세요.")
    if "anyOf" in schema or "oneOf" in schema:
        options = schema.get("anyOf", schema.get("oneOf", []))
        if not isinstance(options, list) or len(options)>4:
            raise ValueError(INPUT_ERROR)
        variants = [_resolve(root, s) for s in options]
        nonnull = [s for s in variants if s.get("type") != "null"]
        if len(nonnull) != 1:
            raise ValueError(INPUT_ERROR)
        schema = {**schema, **nonnull[0]}
    kind = _type(schema)
    if kind in ("object","array") and location in ("body","argument"):
        title = _text(schema.get("title"),80) or _text(label,80)
        inputs.append({"name":name,"label":title or name,"in":location,"type":kind,
                       "required":bool(required),"structure":structure(root,schema)})
        return
    if kind not in ("string","integer","number","boolean","date") or "allOf" in schema:
        raise ValueError(INPUT_ERROR)
    title = _text(schema.get("title"), 80) or _text(label, 80) or _text(schema.get("description"), 80)
    item = {"name":name, "label":title or name, "in":location, "type":kind, "required":bool(required)}
    if (default := _value(schema.get("default"),kind)) is not None:
        item["default"] = default
    choices = schema.get("enum", [])
    if isinstance(choices, list) and 0 < len(choices) <= 64:
        values = [_value(v,kind) for v in choices if v is not None]
        if values and None not in values:
            item["choices"] = values
            if item.get("default") not in values:
                item.pop("default",None)
    inputs.append(item)


def _object_inputs(inputs, root, node, location):
    schema = _resolve(root, node)
    if (schema.get("type","object") != "object"
            or any(k in schema for k in ("allOf","oneOf","anyOf"))):
        raise ValueError(INPUT_ERROR)
    required, props = schema.get("required", []), schema.get("properties", {})
    if (not isinstance(required, list) or not isinstance(props, dict)
            or len(props) > 32 or len(required) > 32 or any(k not in props for k in required)):
        raise ValueError(INPUT_ERROR)
    for name, prop in props.items():
        if not _resolve(root, prop).get("readOnly"):
            _input(inputs, root, name, location, name in required, prop)


def _api_inputs(root, path_item, operation, endpoint, method):
    inputs, params = [], {}
    for source in (path_item, operation):
        rows = source.get("parameters", [])
        if not isinstance(rows,list) or len(rows) > 64:
            raise ValueError(INPUT_ERROR)
        for row in rows:
            p = _resolve(root, row)
            params[p.get("in"),p.get("name")] = p
    for (location, name), p in params.items():
        if location not in ("query", "path"):
            # Authentication comes only from the server-side credential store.
            if location == "header" and isinstance(name, str) and name.lower() in {
                "authorization", "x-api-key", "api-key", "apikey", "ocp-apim-subscription-key",
            }:
                continue
            if p.get("required"):
                raise ValueError("필수 일반 헤더·쿠키 항목은 지원하지 않습니다.")
            continue
        _input(inputs, root, name, location, location=="path" or p.get("required"),
               p.get("schema", {}), p.get("description"))
    try:
        operation_url(endpoint, {i["name"]:"sample" for i in inputs if i["in"] == "path"})
    except ValueError:
        raise ValueError("경로 변수와 명세의 입력 항목이 일치하지 않습니다.") from None
    if "requestBody" in operation:
        body = _resolve(root, operation["requestBody"])
        content = body.get("content", {})
        if method != "POST" or "application/json" not in content:
            raise ValueError("JSON 형식의 POST 요청 본문만 지원합니다.")
        _object_inputs(inputs, root, content["application/json"]["schema"], "body")
    return inputs


def _response(root, operation):
    responses = operation.get("responses", {})
    # Prefer a declared success response even when a generic error appears first.
    success = (v for k,v in responses.items() if str(k).startswith("2"))
    response = next(success,responses.get("default", {}))
    content = _resolve(root, response).get("content", {})
    for media, definition in content.items():
        if media == "application/json" or media.endswith("+json"):
            return definition.get("schema")
    return None


def _paths(root, node):
    paths = []
    budget = 256

    def visit(schema, path, depth):
        nonlocal budget
        if depth > 10 or len(path) > 240 or len(paths) >= 128:
            return
        s = _resolve(root, schema)
        if not s:
            return
        kind = _type(s)
        entry = dict(path=path or "$", type=_text(kind, 20) or "unknown")
        if label := _text(s.get("title"), 80):
            entry["label"] = label
        paths.append(entry)
        if kind == "array":
            s = _resolve(root, s.get("items", {}))
        for name, prop in s.get("properties",{}).items():
            budget -= 1
            if len(paths) >= 128 or budget < 0:
                break
            if (isinstance(name,str) and name and name == name.strip() and name.isprintable()
                    and not re.search(r"[.\[\]*]",name) and not SECRET.search(name)):
                visit(prop, path+"."+name if path else name, depth+1)

    if node:
        visit(node, "", 0)
    return paths


# Use only conventional statistical dimensions. Never attach other columns of
# an existing numeric mapping by dumping the entire response or a sibling row.
DIMENSIONS = {
    "지표": ("indicator", "indicatorname", "metric", "metricname", "series", "지표", "지표명"),
    "항목": ("item", "itemname", "category", "항목", "항목명"),
    "기관": ("agency", "agencyname", "organization", "organizationname", "organisation", "institution", "기관", "기관명"),
    "대상": ("populationgroup", "target", "targetgroup", "대상", "대상명"),
    "국가": ("country", "countryname", "국가", "국가명"),
    "지역": ("region", "regionname", "area", "지역", "지역명"),
    "기준시점": ("period", "referenceperiod", "referenceyear", "timeperiod", "date", "year", "기준시점", "기준일", "연도"),
    "단위": ("unit", "unitname", "unitofmeasure", "단위"),
    "출처": ("source", "sourcename", "publisher", "출처"),
}
MEASURES = ("value", "obsvalue", "amount", "count", "rate", "값", "수치")


def dimension_label(path):
    keys = re.sub("[_-]", "", path.lower()).split(".")
    key = keys[-2] if len(keys) > 1 and keys[-1] in ("value","label","name") else keys[-1]
    return next((label for label, names in DIMENSIONS.items() if key in names), "")


def _output_fields(op, root, node):
    paths = op["paths"] = _paths(root, node)
    fields = op["fields"] = _suggest(paths)
    if "body" in fields:
        return
    # Suggest a numeric measure and named dimensions together. An isolated
    # count in a paginated document response is not evidence of a data series.
    prefix = fields["list"] + "." if "list" in fields else ""
    arrays = tuple(p["path"]+"." for p in paths if p["type"] == "array" and p["path"] != "$")
    measure = ""
    dimensions = {}
    for p in paths:
        path = p["path"]
        if p["type"] in ("object","array") or any(
                path.startswith(a) and a != prefix for a in arrays):
            continue
        if path.startswith(prefix):
            field = path[len(prefix):]
            if re.sub("[_-]", "", field.lower()) in MEASURES:
                measure = measure or field
                continue
        else:
            field = "@." + path
        label = dimension_label(field)
        if label and len(field) <= 240 and (label not in dimensions or dimensions[label].startswith("@.")):
            dimensions[label] = field
    if measure and dimensions:
        fields["body"] = measure
        op["attributes"] = [dict(label=k,path=dimensions[k]) for k in DIMENSIONS if k in dimensions]


def _suggest(paths):
    fields = {}
    arrays = [p["path"] for p in paths if p["type"] == "array"]
    if arrays and arrays[0]!="$":
        preferred = {"results","records","items","rows","documents","data","list"}
        records = [s for s in arrays if any(p["path"].startswith(s+".") for p in paths)]
        if records:
            fields["list"] = next((s for s in records if s.split(".")[-1].lower() in preferred),records[0])
    prefix = fields["list"] + "." if "list" in fields else ""
    nested = tuple(s+"." for s in arrays if s not in ("$",fields.get("list")))
    names = {}
    for p in paths:
        path = p["path"]
        if p["type"] not in ("object","array") and path.startswith(prefix) and not path.startswith(nested):
            key = re.sub(r"[_-]", "", path.split(".")[-1].lower())
            relative = path[len(prefix):]
            if key not in names or relative.count(".") < names[key].count("."):
                names[key] = relative
    for field, aliases in {
        "id":("id","key","identifier","docid","documentid","recordid","uid","code","contenturl","url"),
        "title":("title","name","subject","headline","label"),
        "body":("body","text","content","description","summary","abstract","excerpt","message"),
        "url":("url","link","href","sourceurl","contenturl","uri"),
        "version":("version","revision","edition"),
        "updated":("updated","updatedat","modified","modifiedat","lastmodified"),
    }.items():
        match = next((names[k] for k in aliases if k in names), None)
        if match:
            fields[field] = match
    return fields


def _address(base, servers, path, network):
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError
    if not isinstance(servers,list):
        raise ValueError
    server = servers[0]["url"] if servers else ""
    for part in (base,server,path):
        if (not isinstance(part,str) or len(part)>2048 or not part.isprintable() or part.startswith("//")
                or "\\" in part or any(c.isspace() for c in part)
                or urlsplit(part).username is not None or urlsplit(part).fragment):
            raise ValueError
    if (urlsplit(server).query or "{" in server or "}" in server
            or "?" in path or "#" in path or ".." in unquote(path).split("/")):
        raise ValueError
    prefix = urljoin(base, server or "/")
    endpoint = prefix.rstrip("/") + path
    if len(endpoint)>2048:
        raise ValueError
    network.endpoint(endpoint)
    return endpoint


def _append(operations, item, size):
    size += len(json.dumps(item, ensure_ascii=False).encode())
    if size > MAX_DOCUMENT:
        raise ValueError("spec_size_limit")
    operations.append(item)
    return size


def openapi(document: str, base: str, network) -> list[dict]:
    """Resolve only named paths against the declared server or the document address."""
    root = _document(document)
    operations = []
    size = 0
    for path, value in root["paths"].items():
        try:
            path_item = _resolve(root, value)
        except ValueError:
            continue
        for key, raw in path_item.items():
            if key not in ("get","post","put","delete","patch","head","trace","options"):
                continue
            method = key.upper()
            op: dict = dict(method=method, endpoint="", name=method,
                      description="", inputs=[], fields={}, paths=[])
            try:
                operation = _resolve(root, raw)
                op["name"] = _text(operation.get("operationId"),160) or method
                op["description"] = _text(operation.get("summary") or operation.get("description"))
                servers = operation.get("servers", path_item.get("servers",root.get("servers",[])))
                try:
                    op["endpoint"] = _address(base,servers,path,network)
                except (ValueError, KeyError, TypeError, IndexError):
                    raise ValueError(ADDRESS_ERROR) from None
                if op["name"] == method:
                    op["name"] = _text(method+" "+path,160)
                if method not in ("GET","POST") or write_operation(op["name"]) or write_operation(path):
                    raise ValueError(WRITE_ERROR)
                op["inputs"] = _api_inputs(root, path_item, operation, op["endpoint"], method)
            except ValueError as exc:
                op["unavailable"] = str(exc)
            except (KeyError, TypeError, AttributeError, IndexError):
                op["unavailable"] = INPUT_ERROR
            else:
                try:
                    _output_fields(op,root,_response(root,operation))
                except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                    pass  # A missing or unsupported output shape can be mapped from the preview.
            size = _append(operations,op,size)
            if len(operations) == MAX_OPERATIONS:
                return operations
    return operations


def mcp(tools: list, endpoint: str) -> list[dict]:
    """Describe tools without calling any of them or retaining server-provided samples."""
    if not isinstance(tools,list) or len(tools)>MAX_OPERATIONS:
        raise ValueError("invalid_tools")
    operations, seen = [], set()
    size = 0
    for tool in tools:
        name = tool.get("name") if isinstance(tool,dict) else None
        if not isinstance(name,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}",name) or name in seen:
            raise ValueError("invalid_tools")
        seen.add(name)
        op: dict = dict(method="MCP", endpoint=endpoint, name=name, tool=name, inputs=[], paths=[], fields={},
                  description=_text(tool.get("description") or tool.get("title")))
        try:
            hints = tool.get("annotations",{})
            if (not isinstance(hints,dict) or hints.get("destructiveHint")
                    or hints.get("readOnlyHint") is False or write_operation(name)):
                raise ValueError(WRITE_ERROR)
            schema = tool.get("inputSchema",{})
            _object_inputs(op["inputs"],schema,schema,"argument")
        except ValueError as exc:
            op["inputs"] = []
            op["unavailable"] = str(exc)
        except (KeyError, TypeError, AttributeError, IndexError):
            op["inputs"] = []
            op["unavailable"] = INPUT_ERROR
        else:
            try:
                output = tool.get("outputSchema")
                _output_fields(op,output,output)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                pass
        size = _append(operations,op,size)
    return operations
