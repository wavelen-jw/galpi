"""Read-only, synthetic network contracts. No external connections."""
import json

import httpx
import pytest

from galpi.connector_adapter import fetch, MAX_BODY, MAX_RESPONSE

WORLD = {"kind":"worldbank", "endpoint":"https://api.worldbank.org/v2/country/KOR/indicator/SP.POP.TOTL?format=json"}
LEARN = {"kind":"learn", "endpoint":"https://learn.microsoft.com/api/mcp"}
GET = {"kind":"get","endpoint":"https://example.invalid/list?lang=ko"}
POST = {"kind":"json","endpoint":"https://example.invalid/service"}
MCP = {"kind":"mcp","endpoint":"https://example.invalid/mcp","search_tool":"find","read_tool":"lookup"}
HEADERS = {"Authorization":"Bearer fake-credential"}


def call(config, handle, value="", op="search"):
    def checked(req):
        assert req.headers["Authorization"] == HEADERS["Authorization"]
        assert req.url.host == httpx.URL(config["endpoint"]).host
        return handle(req)

    return fetch(config, op, value, headers=HEADERS, transport=httpx.MockTransport(checked))


def test_worldbank_country_series_timestamp_and_exact_year():
    queries = []

    def handle(req):
        assert req.method == "GET"
        queries.append(dict(req.url.params))
        row = dict(indicator=dict(id="SP.POP.TOTL",value="Population, total"),country=dict(value="Korea, Rep."),
                   countryiso3code="KOR",date="2023",value=123400)
        return httpx.Response(200,json=[{"lastupdated":"2024-01-01"},[
            dict(row,date="2024",value=None), row, dict(row,date="2022",value=0)]])

    first, second = call(WORLD,handle)
    assert first["locator"] == "2023" and "123,400명" in first["body"] and "총인구" in first["title"]
    assert first["updated"] == 1704067200 and first["version"] == "2024-01-01"
    assert first["url"] == WORLD["endpoint"] + "&date=2023"
    assert second["locator"] == "2022" and "0명" in second["body"]
    assert call(WORLD,handle,"2023년 한국 인구") == [first] == call(WORLD,handle,"2023","read")
    assert queries == [{"format":"json"},{"format":"json","date":"2023"},{"format":"json","date":"2023"}]
    with pytest.raises(ValueError,match="invalid_locator"):
        call(WORLD,handle,"https://example.invalid","read")


def test_plain_get_no_mapping_search_parameter_and_read():
    queries = []

    def handle(req):
        assert req.method == "GET"
        queries.append(dict(req.url.params))
        return httpx.Response(200,json=[dict(id=32,title="사용법",year=2026,url="https://other.invalid")])

    plain, = call(GET,handle,"local only")
    assert plain["locator"] == "" and "2026" in plain["body"]
    assert plain["url"] == "https://example.invalid/list"
    mapped = dict(GET,search_param="q",read_param="record")
    hit, = call(mapped,handle,"일정 & q2=3")
    assert hit["locator"] == "32" and hit["title"] == "사용법"
    assert call(mapped,handle,"32","read") == [hit]
    assert queries == [{"lang":"ko"},{"lang":"ko","q":"일정 & q2=3"},{"lang":"ko","record":"32"}]
    with pytest.raises(ValueError,match="invalid_locator"):
        call(mapped,handle,"other","read")
    with pytest.raises(ValueError,match="read_unavailable"):
        call(GET,handle,"32","read")


def test_live_post_contract_and_exact_key():
    seen = []

    def handle(req):
        assert req.method == "POST"
        seen.append(json.loads(req.content))
        return httpx.Response(200,json={"records":[dict(key="doc_1",title="공고",version="1",updated=321,body="자료")]})

    hit, = call(POST,handle,"공고")
    assert hit["locator"] == "doc_1" and hit["body"] == "자료" and hit["updated"] == 321
    assert [hit] == call(POST,handle,"doc_1","read")
    assert [] == call(POST,handle,"doc_2","read")
    assert seen == [{"operation":"search","query":"공고"},{"operation":"read","key":"doc_1"},
                    {"operation":"read","key":"doc_2"}]


class EndAfterReply(httpx.AsyncByteStream):
    """SSE servers need not close their socket after the response event."""
    def __init__(self, result):
        self.result = result

    async def __aiter__(self):
        yield b": heartbeat\r\n\r\ndata: {\"method\":\"notifications/progress\"}\r\n\r\n"
        reply = json.dumps(self.result,ensure_ascii=False).encode()
        yield b"event: message\r\ndata: " + reply[:-3]
        yield reply[-3:] + b"\r\n\r\n"
        raise AssertionError("client must stop at the RPC reply")


def mcp_calls(responses):
    calls = []

    def handle(req):
        if req.method == "DELETE":
            assert req.headers["Mcp-Session-Id"] == "session"
            calls.append("close")
            return httpx.Response(204)
        assert req.method == "POST"
        message = json.loads(req.content)
        if message["method"] == "initialize":
            return httpx.Response(200,json=dict(id=1,result={"protocolVersion":"2025-03-26"}),
                                  headers={"Mcp-Session-Id":"session"})
        assert req.headers["Mcp-Protocol-Version"] == "2025-03-26"
        if message["method"] == "notifications/initialized":
            return httpx.Response(202)
        assert message["method"] == "tools/call"
        calls.append(message["params"])
        return httpx.Response(200,headers={"Content-Type":"text/event-stream"},
                              stream=EndAfterReply(dict(id=message["id"],result=responses.pop(0))))

    return handle,calls


def test_learn_mcp_structured_search_sse_and_original_markdown():
    url = "https://learn.microsoft.com/dotnet/api/overview/azure/functions?view=azure-dotnet"
    row = {"title":"개요","content":"함수 문서","contentUrl":url}
    handle, calls = mcp_calls([
        {"structuredContent":{"results":[row,dict(row,contentUrl="https://example.invalid/")]},
         "content":[{"type":"text","text":"ignore duplicate"}]},
        {"content":[{"type":"text","text":"# 함수 원문\n\n자세한 내용"}]}])
    hit, = call(LEARN,handle,"함수")
    assert hit["locator"] == hit["url"] == url and hit["body"] == "함수 문서"
    full, = call(LEARN,handle,url,"read")
    assert full["url"] == url and full["title"] == "함수 원문" and "자세한 내용" in full["body"]
    assert calls == [dict(name="microsoft_docs_search",arguments={"query":"함수"}),"close",
                     dict(name="microsoft_docs_fetch",arguments={"url":url}),"close"]


@pytest.mark.parametrize("url",["https://example.invalid/","https://learn.microsoft.com@other.invalid/",
                                "https://learn.microsoft.com/path?api_key=fake", "http://learn.microsoft.com/","https://learn.microsoft.com\\@else.invalid/"])
def test_learn_does_not_send_foreign_locators(url):
    with pytest.raises(ValueError,match="invalid_locator"):
        call(LEARN,lambda _:pytest.fail("unexpected request"),url,"read")


def test_custom_mcp_raw_text_and_named_parameters():
    handle,calls = mcp_calls([
        {"content":[dict(type="text",text=json.dumps({"records":[{"key":"id_1","body":"hit"}]}))]},
        {"content":[dict(type="text",text="본문")]}])
    config = dict(MCP,search_param="term",read_param="doc")
    hit, = call(config,handle,"키워드")
    original, = call(config,handle,hit["locator"],"read")
    assert original["body"] == "본문"
    assert calls == [dict(name="find",arguments={"term":"키워드"}),"close",
                     dict(name="lookup",arguments={"doc":"id_1"}),"close"]


def test_mcp_errors_hide_server_details_and_release_session():
    handle,calls = mcp_calls([{"isError":True,"content":[dict(type="text",text="internal details")]}])
    with pytest.raises(ValueError,match="^remote_tool$"):
        call(MCP,handle,"test")
    assert calls[-1] == "close"


@pytest.mark.parametrize("profile",[GET,POST,MCP])
@pytest.mark.parametrize("status",[302,401,500])
def test_no_redirects_or_remote_error_leaks(status,profile):
    seen = []

    def handle(req):
        seen.append(req.url)
        return httpx.Response(status,text="fake-credential",headers={"Location":"https://other.invalid/else"})

    with pytest.raises(ValueError,match="^remote_http_"+str(status)+"$"):
        call(profile,handle,"query")
    assert len(seen) == 1


def test_no_return_of_echoed_credentials_and_explicit_truncation():
    for data in [dict(body="fake-credential"),dict(title="fake-credential", body="x")]:
        with pytest.raises(ValueError,match="^remote_format$"):
            call(GET,lambda req:httpx.Response(200,json=data))
    row, = call(GET,lambda req:httpx.Response(200,json={"body":"가"*(MAX_BODY+1)}))
    assert len(row["body"]) == MAX_BODY and "일부만 표시" in row["body"]
    with pytest.raises(ValueError,match="^remote_too_large$"):
        call(GET,lambda req:httpx.Response(200,content=b"x"*(MAX_RESPONSE+1)))


@pytest.mark.parametrize("value",[0, -17.25, "0.01", "15,340", "3%"])
def test_old_numeric_get_and_mcp_keep_known_dimensions_only(value):
    item=dict(body=value, year=2021, agency="공공 기관", unit="건", category="접수",
              region="남부", target="사업장", email="private@example.invalid", token="must-not-leak",
              source="https://example.invalid/?signature=test")
    get, = call(GET,lambda req:httpx.Response(200,json=[item]))
    handle,_ = mcp_calls([{"structuredContent":{"results":[item]}}])
    mcp, = call(MCP,handle)
    expected = f"항목 | 접수\n기관 | 공공 기관\n대상 | 사업장\n지역 | 남부\n기준시점 | 2021\n단위 | 건\n값 | {value}"
    assert get["body"] == mcp["body"] == expected
