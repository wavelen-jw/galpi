"""Authenticated model tool loop on disposable accounts, with a scripted primary model."""
import json
import os

import httpx
import pytest

from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_connector_datagokr import BASE, FORM, QUERY, card
from tests.galpi.test_connector_use import user
from tests.galpi.test_website import LUNA, _thread, site


def call(name, **args):
    return dict(type="function_call", name=name, call_id="call_"+name, arguments=json.dumps(args))


SEARCH = call("search_public", source="public-data", query=QUERY)
READ = call("read_public", result="S1", article=None)
QUESTION = QUERY + " 데이터 정보를 찾아줘."
CODES = dict(orgId="101", tblId="DT_1B040A3", itmId="T20", objL1="11+26", prdSe="Y",
             startPrdDe="2023", endPrdDe="2024")


@pytest.fixture
def member(browsers, site, monkeypatch):
    c = browsers()
    register(c)
    c.calls, c.menus = [], []
    c.primary = site.models[0]
    original = c.primary.stream

    async def trace(inputs, tools, final, cap):
        c.menus.append({tool.get("name"): tool for tool in tools})
        async for value in original(inputs, tools, final, cap):
            yield value

    def remote(req):
        c.calls.append(req)
        if req.url.path == "/tcs/dss/selectDataSetList.do":
            return httpx.Response(200, text=FORM+card("/data/12345/fileData.do"))
        assert req.url.path == "/catalog/12345/fileData.json"
        return httpx.Response(200, json={"@type":"Dataset", "identifier":"12345",
            "url":BASE+"/data/12345/fileData.do", "name":"가상시 공영주차장",
            "encodingFormat":"CSV", "dateModified":"2025-01-01", "creator":{"name":"가상시"}})

    monkeypatch.setattr(c.primary, "stream", trace)
    c.web.connectors.transport = lambda endpoint: httpx.MockTransport(remote)
    return c


def reference(c, turn, number):
    response = c.get(f"{LUNA}/turns/{turn}/references/{number}")
    assert response.status_code == 200, response.text[:100]
    return response.json()


def test_auto_public_lookup_and_read_have_distinct_persistent_citations(member):
    c = member
    user(c, "auto.set", consent="granted")
    c.primary.replies = [SEARCH, READ, "공영주차장 데이터 [S1] [S2]"]
    turn = say(c, _thread(c), "luna", QUESTION, writing_mode="auto")
    assert "search_public" in c.menus[0]
    assert len(c.calls) == 2 and len(c.menus) == 3
    assert dict(c.calls[0].url.params) == {"keyword": QUERY}
    assert all(r.url.host == "www.data.go.kr" and "authorization" not in r.headers for r in c.calls)
    assert all(set(menu) <= {"search_public", "read_public", "kosis_values"} for menu in c.menus[1:])
    model_input = str(c.primary.inputs[-1])
    assert "CSV" in model_input and "12345:FILE" not in model_input and "locator" not in model_input
    assert "합성 위치 정보" in reference(c, turn, 1)["excerpt"]
    assert "CSV" in reference(c, turn, 2)["excerpt"]


def test_auto_uses_no_background_calls_and_respects_chat_and_member_choices(member):
    c = member
    c.primary.replies = [SEARCH, "동의 전"]
    say(c, _thread(c), "luna", QUESTION)
    assert not c.calls and "search_public" not in c.menus[0]
    user(c, "auto.set", consent="granted")
    chat = _thread(c)
    say(c, chat, "luna", "안녕", auto_sources=["law", "data"])
    sources = c.menus[-1]["search_public"]["parameters"]["properties"]["source"]["enum"]
    assert set(sources) == {"law", "law-interpretations", "law-cases", "public-data"}
    assert not c.calls and len(c.menus) == 3
    user(c, "auto.set", group="data", enabled=False)
    c.primary.replies = [SEARCH, "개인 설정"]
    say(c, chat, "luna", QUESTION)
    assert "public-data" not in str(c.menus[-2]) and "kosis_values" not in c.menus[-2]
    user(c, "auto.set", group="data", enabled=True)
    say(c, chat, "luna", QUESTION, current_only=True)
    assert "search_public" not in c.menus[-1]
    say(c, _thread(c), "luna", QUESTION, auto_sources=[])
    assert "search_public" not in c.menus[-1] and not c.calls
    c.primary.replies = [SEARCH, "조회 [S1]"]
    turn = say(c, chat, "luna", QUESTION)
    assert len(c.calls) == 1 and "가상시" in reference(c, turn, 1)["excerpt"]
    user(c, "auto.set", consent="denied")
    say(c, chat, "luna", QUESTION)
    assert len(c.calls) == 1 and "search_public" not in c.menus[-1]


def test_auto_untrusted_parameters_never_reach_public_services(member):
    c = member
    user(c, "auto.set", consent="granted")
    c.primary.replies = [call("search_public", source="law", query="비밀문서"), READ,
                         call("kosis_values", **CODES), "답변"]
    say(c, _thread(c), "luna", QUESTION)
    assert not c.calls
    assert "invalid_public_lookup" in str(c.primary.inputs[-1])


@pytest.mark.skipif(os.getenv("GALPI_RUN_INTERNET_CONNECTORS")!="1", reason="uses real public HTTPS services")
def test_auto_internet_citations_with_scripted_model(browsers, site):
    from scripts.galpi_eval_store import isolated_host
    isolated_host()
    c = browsers()
    register(c)
    user(c, "auto.set", consent="granted")
    for source, keyword, host in (("law", "행정절차법", "www.law.go.kr"),
                                  ("public-data", "공영주차장", "www.data.go.kr"),
                                  ("kosis-search", "주민등록인구", "kosis.kr")):
        site.models[0].replies = [call("search_public", source=source, query=keyword), "조회 [S1]"]
        turn = say(c, _thread(c), "luna", keyword+" 정보를 찾아줘.", writing_mode="off")
        ref = reference(c, turn, 1)
        assert ref["url"].startswith("https://"+host+"/") and ref["excerpt"]
        print(source, host, len(ref["excerpt"]), flush=True)
    site.models[0].replies = [call("kosis_values", **CODES), "수치 [S1]"]
    turn = say(c, _thread(c), "luna", "기관 101 통계표 DT_1B040A3 서울 부산 11+26 2023~2024년 T20 조회")
    ref = reference(c, turn, 1)
    assert ref["statistics"]["count"] == 4


def test_chat_branch_keeps_restriction_with_manual_access(member):
    c = member
    user(c, "auto.set", consent="granted")
    chat = _thread(c)
    turn = say(c, chat, "luna", QUESTION, auto_sources=[])
    branch = c.post(chat+"/branch", json=dict(before=turn, explicit=True)).json()["id"]
    assert user(c, "auto.get", chat=branch)["chatGroups"] == []
    say(c, LUNA+"/chats/"+branch, "luna", QUESTION, auto_sources=["data"])
    assert "search_public" not in c.menus[-1]
    user(c, "auto.set", group="data", enabled=False)
    item = next(i for i in user(c, "list")["items"] if i["name"]=="공공데이터")
    result, = user(c, "search", item, values={"query":QUERY})["records"]
    turn = say(c, chat, "luna", QUESTION, connector=result["token"])
    assert "search_public" not in c.menus[-1] and len(c.calls) == 1
    assert "가상시" in reference(c, turn, 1)["excerpt"]


@pytest.mark.parametrize("stop", [False, True])
def test_mcp_cancellation_or_revocation_after_initialize_blocks_query(member, monkeypatch, stop):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from galpi.connector_network import PublicTransport
    from socket import getaddrinfo

    c = member
    user(c, "auto.set", consent="granted")
    chat = _thread(c)
    c.primary.replies = [call("search_public", source="kosis-search", query="주민등록인구"), "답변"]
    methods = []
    initialized, release, closed = Event(), Event(), Event()

    def handle(req):
        if req.method == "DELETE":
            closed.set()
            return httpx.Response(204)
        body = json.loads(req.content)
        methods.append(body["method"])
        if body["method"] == "initialize":
            return httpx.Response(200, json=dict(jsonrpc="2.0", id=body["id"], result={"protocolVersion":"2025-03-26"}),
                                  headers={"Mcp-Session-Id":"synthetic"})
        if body["method"] == "notifications/initialized":
            initialized.set()
            release.wait(10)
            return httpx.Response(202)
        return httpx.Response(500)

    monkeypatch.setattr("socket.getaddrinfo", lambda _, port, **kw: getaddrinfo("1.1.1.1",port,**kw))
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: httpx.MockTransport(handle))
    c.web.connectors.transport = PublicTransport
    with ThreadPoolExecutor(max_workers=1) as pool:
        request = pool.submit(c.post, chat+"/send", json=dict(text="주민등록인구 조회", approve=True, auto_tools=True, model="luna"))
        try:
            assert initialized.wait(5)
            tid = c.get(chat).json()["head"]
            if stop:
                c.post(LUNA+"/runs/"+tid+"/stop").raise_for_status()
            else:
                user(c, "auto.set", consent="denied")
        finally:
            release.set()
        assert '"cancelled"' in request.result(timeout=10).text
        assert closed.wait(5) and methods == ["initialize","notifications/initialized"]
        assert len(c.menus)==1
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_connector_citations WHERE turn=?", (tid,)).fetchone()


def test_kosis_search_resolves_only_the_offered_table(member):
    from tests.galpi.test_connector_kosis import ARGS, DATA, SEARCH as TABLES

    def handle(req):
        data = json.loads(req.content)
        if "id" not in data:
            return httpx.Response(202)
        result = {"protocolVersion":"2025-03-26"}
        if data["method"]=="tools/call":
            c.calls.append(data["params"])
            text = TABLES if data["params"]["name"]=="kosis_search" else DATA
            result = {"content":[{"type":"text","text":text}]}
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=data["id"],result=result))

    c = member
    c.web.connectors.transport = lambda endpoint:httpx.MockTransport(handle)
    user(c, "auto.set", consent="granted")
    c.primary.replies = [call("search_public", source="kosis-search", query="예시"), call("kosis_values", **ARGS),
                         "통계표 [S1] 수치 [S2]"]
    turn = say(c, _thread(c), "luna", "시군별 예시 통계 2023~2024, T1, 지역 11+22")
    assert [r["name"] for r in c.calls]==["kosis_search","kosis_get_data"]
    assert "kosis_values" in c.menus[1]
    assert reference(c, turn, 2)["statistics"]["count"]==4
    for question in ("내부용 123 DT_TEST_123 2023~2024 T1 11+22", "이 표를 조회해줘 123 DT_OTHER 2023~2024"):
        c.primary.replies = [call("kosis_values", **ARGS), "조회 제외"]
        say(c, _thread(c), "luna", question)
    assert len(c.calls)==2


def test_auto_slow_public_search_stops_offering_remote_tools(member, monkeypatch):
    import time
    from galpi import connector_auto
    c = member
    user(c, "auto.set", consent="granted")
    monkeypatch.setattr(connector_auto, "LOOKUP_SECONDS", .15)

    def slow(req):
        c.calls.append(req)
        time.sleep(.4)
        return httpx.Response(200, text=FORM+card("/data/12345/fileData.do"))

    c.web.connectors.transport = lambda endpoint: httpx.MockTransport(slow)
    c.primary.replies = [SEARCH, "자료원 미확인"]
    say(c, _thread(c), "luna", QUESTION, writing_mode="off")
    assert "public_lookup_timeout" in str(c.primary.inputs[-1])
    assert not connector_auto.TOOLS.intersection(c.menus[-1])
    assert len(c.calls) == 1


def test_auto_repeated_public_query_does_not_repeat_network(member):
    c = member
    user(c, "auto.set", consent="granted")
    c.primary.replies = [SEARCH, dict(SEARCH, call_id="duplicate"), "자료 [S1]"]
    turn = say(c, _thread(c), "luna", QUESTION, writing_mode="off")
    assert len(c.calls) == 1
    assert "public_lookup_repeated" in str(c.primary.inputs[-1])
    assert "합성 위치 정보" in reference(c, turn, 1)["excerpt"]


def test_public_law_progress_and_verified_article(member, monkeypatch):
    from tests.galpi.test_connector_openlaw import HIT, ENTRY, ops
    c = member
    user(c, "auto.set", consent="granted")

    def tool(endpoint, name, args, headers, transport, **kwargs):
        if name == "search_law_name":
            return dict(query="가상법", 결과=[HIT])
        assert name == "get_article" and args["no"] == 3
        return ENTRY

    monkeypatch.setattr(ops, "tool_output", tool)
    c.primary.replies = [call("search_public", source="law", query="가상법"),
                         call("read_public", result="S1", article="제3조의2"), "시험 [S2]"]
    chat = _thread(c)
    response = c.post(chat+"/send", json=dict(text="가상법 제3조의2를 알려줘", approve=True, parent=None,
                                              model="luna", auto_tools=True, use_attached=True))
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert [e["value"] for e in events if e["type"]=="phase"].count("public_results") == 2
    assert events[-1]["value"]["status"] == "completed"
    refs = c.get(chat).json()["turns"][-1]["refs"]
    assert refs[0]["legalKind"] == "index"
    assert refs[1]["legalKind"] == "article" and refs[1]["article"] == "제3조의2"
