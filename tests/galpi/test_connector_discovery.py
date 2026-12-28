"""Untrusted catalogues must not start requests or leak credentials into suggested fields."""
import asyncio
import json
import socket

import httpx
import pytest

from galpi.backend import mcp as rpc
from galpi.connector_discovery import MAX_DOCUMENT, mcp, openapi, write_operation
from galpi.connector_network import NetworkPolicy

SERVER = "https://docs.example.invalid"
ENDPOINT = SERVER + "/mcp"
DOCS = """
openapi: 3.1.0
servers: [{url: /v1}]
paths:
  /docs:
    parameters:
      - name: page
        in: query
        schema: {type: integer, default: 1}
    get:
      summary: 자료 검색
      operationId: listPosts
      parameters:
        - name: page
          in: query
          schema: {type: integer, default: 2}
        - {$ref: '#/components/parameters/Query'}
        - name: agency
          in: query
          schema: {type: string, title: 기관, enum: [기관A, 기관B]}
        - name: start
          in: query
          schema: {type: string, format: date, default: 2026-01-01}
      responses:
        200:
          content:
            application/json:
              schema:
                properties:
                  data:
                    properties:
                      records:
                        type: array
                        items: {$ref: '#/components/schemas/Record'}
    post:
      operationId: findDocs
      requestBody:
        content:
          application/json:
            schema:
              properties:
                archived: {type: boolean, default: false}
                distance: {type: number, default: 0.5}
              required: [distance]
  /docs/{key}:
    get:
      parameters:
        - {name: key, in: path, schema: {type: integer}}
      responses:
        '200':
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Record'}
    delete:
      description: 쓰기 작업
components:
  parameters:
    Query:
      name: q
      description: 검색어
      in: query
      required: true
      schema: {type: string}
  schemas:
    Record:
      type: object
      properties:
        docId: {type: integer}
        title: {type: string}
        details:
          type: object
          properties:
            summary: {type: string}
            url: {type: string}
        version: {type: string}
        updatedAt: {type: integer}
"""


@pytest.fixture
def network(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        pytest.fail("No implicit DNS or network requests")
    monkeypatch.setattr(socket, "getaddrinfo", fail)
    monkeypatch.setattr(socket.socket, "connect", fail)
    return NetworkPolicy([],True,tmp_path)


def spec(**operation):
    return json.dumps(dict(openapi="3.0.1", paths={"/docs":{"get":operation}}))


def test_yaml_parameter_scope_body_and_response_paths(network):
    search, post, read, denied = openapi(DOCS, SERVER+"/schema.json", network)
    assert search["endpoint"] == SERVER+"/v1/docs"
    assert search["name"]=="listPosts" and search["description"]=="자료 검색"
    page, query, org, start = search["inputs"]
    assert page["default"]==2 and page["type"]=="integer" and not page["required"]
    assert query=={"name":"q","in":"query","label":"검색어","type":"string","required":True}
    assert org["choices"]==["기관A","기관B"] and org["label"]=="기관"
    assert start["type"]=="date" and start["default"]=="2026-01-01"
    fields = dict(id="docId",title="title",body="details.summary",url="details.url",
                  version="version",updated="updatedAt")
    assert search["fields"]==dict(fields,list="data.records")
    assert {"path":"data.records.details.url","type":"string"} in search["paths"]
    assert read["endpoint"]==SERVER+"/v1/docs/{key}" and read["inputs"][0]["required"]
    assert read["inputs"][0]["in"]=="path" and read["fields"]==fields
    assert not post["fields"] and not post["paths"] and post["method"]=="POST"
    assert post["inputs"][1]["default"] is False and post["inputs"][2]["default"]==0.5
    assert post["inputs"][2]["in"]=="body" and post["inputs"][2]["required"]
    assert denied["unavailable"]


def test_file_and_remote_resolution_obey_route_policy(network,tmp_path):
    url = "https://docs.internal/v1/docs"
    closed = NetworkPolicy([{"endpoint":url,"ip":"10.20.30.40"}], False,tmp_path)
    document = DOCS.replace("/v1","https://docs.internal/v1")
    search, post, read, _ = openapi(document,"",closed)
    assert search["endpoint"] == post["endpoint"] == url
    assert not read["endpoint"] and read["unavailable"]
    assert all(op["unavailable"] for op in openapi(document,"",network))
    only, = openapi(spec(),SERVER+"/core/spec.json",network)
    assert only["endpoint"]==SERVER+"/docs"
    override, = openapi(spec(servers=[{"url":"subpath"}]),SERVER+"/dir/spec.json",network)
    assert override["endpoint"]==SERVER+"/dir/subpath/docs"
    blocked, = openapi(spec(),SERVER,closed)
    assert blocked["unavailable"]


@pytest.mark.parametrize("value",[
    "https://private-token@docs.example.invalid","http://docs.example.invalid",
    "https://127.0.0.1/docs","https://docs.example.invalid/?token=private-token",
    "https://docs.example.invalid/#private-token", "//other.example.invalid",
    "//bad:private-token@example.invalid", "file:///bad", "https://{host}/api",
])
def test_unsafe_servers_unavailable_and_never_echo_credentials(network,value):
    entry, = openapi(spec(servers=[dict(url=value)]),SERVER,network)
    assert entry["unavailable"] and not entry["endpoint"] and "private-token" not in str(entry)


@pytest.mark.parametrize("text",[
    "invalid", "{}", "openapi: 2.0\npaths: {}", "!!python/object:some.module.Class {}",
    "openapi: 3.0.0\npaths: {}\nx: &x [*x]", "openapi: 3.0.0\npaths: {}\npaths: {}",
    '{"openapi":"3.0.0","paths":{},"paths":{}}',
    "openapi: 3.0.0\npaths: {}\nx: "+"["*100+"0"+"]"*100,
    "openapi: 3.0.0\npaths: {}\nx: !!binary YQ==",
])
def test_invalid_documents_are_sanitized(network,text):
    with pytest.raises(ValueError,match="^invalid_spec$"):
        openapi(text,SERVER,network)
    with pytest.raises(ValueError,match="^spec_size_limit$"):
        openapi("A"*(MAX_DOCUMENT+1),SERVER,network)


def test_references_stay_local_bounded_and_schema_is_optional(network):
    for ref in ("https://example.invalid/spec", "#/missing", "#/paths/~1docs/get/parameters/0"):
        row, = openapi(spec(parameters=[{"$ref":ref}]),SERVER,network)
        assert row["unavailable"] and ref not in str(row)
    row, = openapi(spec(responses={"200":{"$ref":"file:///bad.yml"}}),SERVER,network)
    assert not row["paths"] and not row["fields"] and not row.get("unavailable")
    data = dict(openapi="3.0.0", paths={f"/item/{i}":{"get":{}} for i in range(300)})
    assert len(openapi(json.dumps(data),SERVER,network)) == 256


@pytest.mark.parametrize("param", [
    {"name":"X-Project","in":"header","required":True},
    {"name":"token","in":"query","schema":{"type":"string","default":"hidden"}},
    {"name":"args","in":"query","schema":{"type":"array"}},
    {"name":"item","in":"query","schema":{"type":"object"}},
    {"name":"id","in":"path"},
])
def test_unsupported_and_secret_inputs_are_not_proposed(network,param):
    row, = openapi(spec(parameters=[param]),SERVER,network)
    assert row["unavailable"] and not row["inputs"] and "hidden" not in str(row)


def test_mcp_schema_uses_local_refs_and_preserves_scalar_types():
    schema = {
        "$defs":{"Date":{"type":"string","format":"date"}},
        "type":"object", "properties":{
            "q":{"type":"string","description":"검색어"},
            "count":{"anyOf":[{"type":"integer"},{"type":"null"}],"default":10},
            "from":{"$ref":"#/$defs/Date"},
            "active":{"type":["boolean","null"],"default":False}
        }, "required":["q"]
    }
    output = {"properties":{"items":{"type":"array","items":{"properties":{
        "key":{"type":"string"}, "content":{"type":"string"}, "title":{"type":"string"},
        "access_token":{"type":"string"}}}}}}
    tools = [dict(name="searchDocs", inputSchema=schema,outputSchema=output),
             dict(name="fetchDocs", inputSchema=dict(properties={"key":{"type":"string"}})),
             dict(name="changeData", annotations={"destructiveHint": True}),
             dict(name="createDocument"),dict(name="save",annotations={"readOnlyHint":False}),
             dict(name="unknown", inputSchema={"properties":{"key":{"type":"array"}}})]
    search, read, *disabled = mcp(tools,ENDPOINT)
    assert search["endpoint"]==ENDPOINT and search["method"]=="MCP" and search["tool"]=="searchDocs"
    assert [r["type"] for r in search["inputs"]]==["string","integer","date","boolean"]
    assert search["inputs"][0]["required"] and search["inputs"][3]["default"] is False
    assert search["inputs"][1]["default"]==10 and search["inputs"][1]["in"]=="argument"
    assert search["fields"]==dict(list="items",id="key",title="title",body="content")
    assert "access_token" not in str(search)
    assert read["inputs"][0]["name"]=="key" and not read["paths"]
    assert all(t["unavailable"] for t in disabled)
    for invalid in (None,[None],[dict(name="search"),dict(name="search")]):
        with pytest.raises(ValueError,match="invalid_tools"):
            mcp(invalid, ENDPOINT)
    assert write_operation("delete_user") and write_operation("updateDocument")
    assert not write_operation("getUpdatedAt") and not write_operation("listPosts")


def catalogue(pages,calls):
    def serve(request):
        assert request.headers.get("Authorization")=="Bearer test-only"
        if calls:
            assert request.headers["Mcp-Session-Id"]=="local"
        if request.method=="DELETE":
            calls.append("cleanup")
            return httpx.Response(204)
        message=json.loads(request.content)
        method=message["method"]
        assert method!="tools/call"
        calls.append(method)
        if method=="initialize":
            return httpx.Response(200,json=dict(id=1,result={"protocolVersion":"2025-03-26"}),
                                  headers={"Mcp-Session-Id":"local"})
        if method=="notifications/initialized":
            return httpx.Response(202)
        assert method=="tools/list"
        if message["id"]==2:
            assert message["params"]=={}
        else:
            assert message["params"]==dict(cursor="next")
        payload = dict(jsonrpc="2.0",id=message["id"],result=next(pages))
        return httpx.Response(200,content=("data: "+json.dumps(payload)+"\r\n\r\n").encode(),
                              headers={"content-type":"text/event-stream"})
    return rpc.list_tools(ENDPOINT,transport=httpx.MockTransport(serve),
                          auth_headers={"Authorization":"Bearer test-only"})


def test_list_tools_paginates_in_one_authenticated_session_and_cleans_up():
    calls=[]
    pages=[dict(tools=[dict(name="search")],nextCursor="next"),dict(tools=[dict(name="read")])]
    assert asyncio.run(catalogue(iter(pages),calls))==[{"name":"search"},{"name":"read"}]
    assert calls==["initialize","notifications/initialized","tools/list","tools/list","cleanup"]


@pytest.mark.parametrize("pages,code",[
    ([{},{}],"mcp_remote_error"),
    ([dict(tools=[],nextCursor="next")]*2,"mcp_remote_error"),
    ([dict(tools=[{}]*257)],"mcp_size_limit"),
    ([dict(tools=[],nextCursor=0)],"mcp_remote_error"),
])
def test_inconsistent_pagination_is_rejected_with_session_cleanup(pages,code):
    calls=[]
    with pytest.raises(ValueError,match=code):
        asyncio.run(catalogue(iter(pages),calls))
    assert calls[-1]=="cleanup"


def test_array_suggestions_support_url_identifiers_and_clean_truncated_descriptions():
    details = {"type":"object","properties":{"title":{"type":"string"},"content":{"type":"string"},
                                            "contentUrl":{"type":"string"}}}
    query = dict(type="string",description="a"*79+" and other text")
    row, = mcp([dict(name="docs_search",inputSchema={"properties":{"query":query}},
                     outputSchema=dict(type="array",items=details))],ENDPOINT)
    assert row["fields"]==dict(title="title",body="content",url="contentUrl",id="contentUrl")
    assert row["inputs"][0]["label"]=="a"*79
    wrapped = dict(properties=dict(results=dict(type="array",items=details)))
    row, = mcp([dict(name="docs_search",outputSchema=wrapped)],ENDPOINT)
    assert row["fields"]["list"]=="results" and row["fields"]["id"]=="contentUrl"


def test_auth_headers_are_never_inputs_and_failure_shapes_do_not_override_success(network):
    params = [{"name":name,"in":"header","required":True,"schema":{"default":"hidden"}}
              for name in ("Authorization","X-API-Key")]
    def response(props):
        return {"content":{"application/json":{"schema":{"properties":props}}}}
    responses = {"default":response({"message":{"type":"string"}}),
                 "200":response({"title":{"type":"string"},"tags":{"type":"array","items":{"type":"string"}}})}
    row, = openapi(spec(parameters=params,responses=responses),SERVER,network)
    assert not row["inputs"] and "hidden" not in str(row) and not row.get("unavailable")
    assert row["fields"]=={"title":"title"}


def test_statistical_fields_are_suggested_from_openapi_and_mcp(network):
    annual = {"type":"object","properties":{
        "year":{"type":"integer","title":"기준 연도"},
        "item":{"type":"object","properties":{"name":{"type":"string"}}},
        "value":{"type":"number"}, "unit":{"type":"string"},"unrelated":{"type":"string"},
        "private_token":{"type":"string"}}}
    schema = {"properties":{"meta":{"properties":{"source":{"type":"string"},"unit":{"type":"string"}}},
                            "observations":{"type":"array","items":annual}}}
    api, = openapi(spec(responses={"200":{"content":{"application/json":{"schema":schema}}}}), SERVER, network)
    tool, = mcp([dict(name="list",outputSchema=schema)],ENDPOINT)
    for op in (api, tool):
        assert op["fields"]["list"]=="observations" and op["fields"]["body"]=="value"
        assert op["attributes"]==[dict(label="항목",path="item.name"),dict(label="기준시점",path="year"),
            dict(label="단위",path="unit"),dict(label="출처",path="@.meta.source")]
        assert dict(path="observations.year",type="integer",label="기준 연도") in op["paths"]
        assert "private_token" not in str(op)
    documents = {"properties":{"items":{"type":"array","items":dict(annual,
        properties=dict(annual["properties"],content={"type":"string"}))}}}
    text,=mcp([dict(name="search",outputSchema=documents)],ENDPOINT)
    assert text["fields"]["body"]=="content" and not text.get("attributes")


def test_mcp_and_openapi_structures_stay_bounded(network):
    shape={"type":"array","items":{"type":"object","properties":{"year":{"type":"integer"}},"required":["year"]}}
    fields={"type":"object","properties":{"filters":shape}}
    endpoint={"post":{"requestBody":{"content":{"application/json":{"schema":fields}}}}}
    spec=json.dumps({"openapi":"3.1.0","paths":{"/query":endpoint}})
    args=mcp([dict(name="find",inputSchema=fields)], ENDPOINT)[0]["inputs"]
    assert args[0]["structure"]==shape
    assert openapi(spec,SERVER,network)[0]["inputs"][0]["structure"]==shape
    for invalid in ("password","__proto__","access_token"):
        shape["items"]["properties"][invalid]={"type":"string"}
        assert mcp([dict(name="find",inputSchema=fields)], ENDPOINT)[0]["unavailable"]
        del shape["items"]["properties"][invalid]
