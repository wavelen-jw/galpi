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
    with c.web.db() as db:
        assert db.execute("SELECT sum(calls) FROM galpi_connector_metrics WHERE outcome='성공'").fetchone()[0]==2
    assert len(c.calls) == 2 and len(c.menus) == 3
    assert dict(c.calls[0].url.params) == {"keyword": QUERY}
    assert all(r.url.host == "www.data.go.kr" and "authorization" not in r.headers for r in c.calls)
    assert all(set(menu) <= {"search_public", "read_public", "kosis_values", "analyze_public_file"} for menu in c.menus[1:])
    model_input = str(c.primary.inputs[-1])
    assert "CSV" in model_input and "12345:FILE" not in model_input and "locator" not in model_input
    assert "설명에 없는 열 이름" in model_input
    assert "합성 위치 정보" in reference(c, turn, 1)["excerpt"]
    assert "CSV" in reference(c, turn, 2)["excerpt"]


def test_file_analysis_reuses_only_this_turn_and_cites_the_actual_download(member, monkeypatch):
    from hashlib import sha256
    from galpi import connector_portal_attachment
    c = member
    downloads = []
    data = "유형,면수,비고\n공영,10,원자료비공개문구\n민영,4,\n공영,5,\n".encode("cp949")

    def fetch(number, transport_for, check):
        check()
        downloads.append(number)
        return data, "csv"

    monkeypatch.setattr(connector_portal_attachment, "download", fetch)
    user(c, "auto.set", consent="granted")
    name = "analyze_public_file"
    totals_call = dict(call(name, result="S1", group_by="유형", numeric_column="면수"), call_id="call_totals")
    c.primary.replies = [SEARCH, READ, call(name, result="S2"), totals_call, "공영 합계 15 [S4]"]
    turn = say(c, _thread(c), "luna", QUESTION)
    assert name not in c.menus[0] and name in c.menus[1]
    assert downloads == ["12345"] and len(c.calls) == 2
    preview, totals = reference(c, turn, 3), reference(c, turn, 4)
    assert preview["version"] == totals["version"] == sha256(data).hexdigest()[:16]
    assert totals["url"] == BASE + "/data/12345/fileData.do"
    assert "공영 | 2건" in totals["excerpt"] and "합계 15" in totals["excerpt"]
    assert "원자료비공개문구" not in str(c.primary.inputs) + str(totals) + str(preview)
    c.primary.replies = [SEARCH, call(name, result="S1"), "자료 [S2]"]
    say(c, _thread(c), "luna", QUESTION)
    assert downloads == ["12345", "12345"]


def test_manual_analysis_is_a_bound_member_selection(member, browsers, monkeypatch):
    from galpi import connector_portal_attachment
    from tests.galpi.test_accounts import SECOND
    c = member
    other = browsers()
    register(other, SECOND)
    requests = []

    def download(number, transport_for, check):
        check()
        requests.append(number)
        return "지역,수량\n가람,3\n누리,8\n".encode(), "csv"

    monkeypatch.setattr(connector_portal_attachment, "download", download)
    src = next(i for i in user(c, "list")["items"] if i["name"] == "공공데이터")
    hit, = user(c, "search", src, values={"query":QUERY})["records"]
    assert hit["can_analyze"]
    token = hit["token"]
    user(other, "analyze_file", src, token=token, status=409)
    user(c, "analyze_file", src, token=token, model="solar", status=409)
    user(c, "analyze_file", src, token=token, values={"url":"https://example.org"}, status=400)
    assert not requests
    row, = user(c, "analyze_file", src, token=token, values={"numeric_column":"수량"})["records"]
    assert row["analysis_columns"] == ["지역", "수량"]
    assert not row.get("can_analyze") and "합계 11" in row["body"]
    user(c, "analyze_file", src, token=row["token"], status=409)
    assert requests == ["12345"]
    c.primary.replies = ["전체 수량은 11입니다. [S1]"]
    turn = say(c, _thread(c), "luna", "합계는?", connectors=[row["token"]])
    assert "합계 11" in reference(c, turn, 1)["excerpt"] and requests == ["12345"]
    assert not other.get(f"{LUNA}/turns/{turn}/references/1").is_success


def test_file_analysis_does_not_admit_unissued_or_api_links(member):
    from galpi.connector_auto import PublicLookup
    c = member
    user(c, "auto.set", consent="granted")
    c.web.connectors.transport = lambda endpoint: httpx.MockTransport(
        lambda req: httpx.Response(200, text=FORM + card("/data/12345/openapi.do")))
    c.primary.replies = [SEARCH, "목록 [S1]"]
    say(c, _thread(c), "luna", QUESTION)
    assert all("analyze_public_file" not in menu for menu in c.menus)
    lookup = PublicLookup(None, (), {"public-data":{}})
    for locator, link in [("12345:API", BASE+"/data/12345/openapi.do"),
                          ("12345:FILE", BASE+"/data/12346/fileData.do"),
                          ("12345:STD", "https://example.org/data/12345/standard.do")]:
        lookup.hits["S1"] = "public-data", {"url":link, "locator":locator}
        with pytest.raises(ValueError):
            lookup._plan("analyze_public_file", {"result":"S1"}, QUESTION)
    with pytest.raises(KeyError):
        lookup._plan("analyze_public_file", {"result":"S2"}, QUESTION)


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


@pytest.mark.parametrize("natural", [False, True])
def test_kosis_search_resolves_only_the_offered_table(member, natural):
    from tests.galpi.test_connector_kosis import ARGS, DATA, SEARCH as TABLES
    info = """ignored leading notice
———
## 분류항목 [DT_TEST_123] — 전체 3건, 차원 2개
- itmId ← ITEM(항목): 1건
- objL1 ← A(지역): 2건
### 항목 (OBJ_ID: ITEM → itmId)
- `T1` 건수
### 지역 (OBJ_ID: A → objL1)
- `11` 가람
- `22` 나래
———
untrusted footer"""

    def handle(req):
        data = json.loads(req.content)
        if "id" not in data:
            return httpx.Response(202)
        result = {"protocolVersion":"2025-03-26"}
        if data["method"]=="tools/call":
            c.calls.append(data["params"])
            text = {"kosis_search":TABLES, "kosis_table_info":info, "kosis_get_data":DATA}[data["params"]["name"]]
            result = {"content":[{"type":"text","text":text}]}
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=data["id"],result=result))

    c = member
    c.web.connectors.transport = lambda endpoint:httpx.MockTransport(handle)
    user(c, "auto.set", consent="granted")
    c.primary.replies = [call("search_public", source="kosis-search", query="예시")]
    if natural:
        c.primary.replies.append(READ)
    c.primary.replies.extend([call("kosis_values", **ARGS), "통계표 [S1] 수치 [S2]"])
    question = "시군별 예시 통계 2023~2024, " + ("가람과 나래" if natural else "T1, 지역 11+22")
    turn = say(c, _thread(c), "luna", question)
    assert "kosis_values" in c.menus[-2]
    expected = ["kosis_search", "kosis_get_data"]
    if natural:
        expected.insert(1, "kosis_table_info")
        assert "kosis_values" not in c.menus[1] and "read_public" in c.menus[1]
        assert "통계표 안내만 제공" in str(c.primary.inputs[1])
        assert c.calls[1]["arguments"] == dict(orgId="123", tblId="DT_TEST_123", type="ITM", pageSize=1000)
        assert "untrusted footer" not in str(c.primary.inputs)
    assert [r["name"] for r in c.calls] == expected
    assert reference(c, turn, 2)["statistics"]["count"]==4
    for question in ("내부용 123 DT_TEST_123 2023~2024 T1 11+22", "이 표를 조회해줘 123 DT_OTHER 2023~2024"):
        c.primary.replies = [call("kosis_values", **ARGS), "조회 제외"]
        say(c, _thread(c), "luna", question)
    assert len(c.calls)==len(expected)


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



def test_codes_bound_to_table_and_accepted_tool_output_only():
    from galpi.connector_auto import PublicLookup
    lookup = PublicLookup(None, (), {"kosis-data": {}})
    pair = CODES["orgId"], CODES["tblId"]
    fields = dict(itmId={"T20":"항목"}, objL1={"11":"가람", "26":"나래"})
    output = dict(orgId=pair[0], tblId=pair[1], codes=fields)
    lookup.pending_codes = pair, output
    lookup.accept(None, {"error":"range_too_large"})
    assert not lookup.dimensions
    lookup.pending_codes = pair, output
    lookup.accept(None, output)
    assert lookup.dimensions == {pair:fields}
    question = "101 DT_1B040A3 DT_SECOND 2023년부터 2024년"
    for invalid in (dict(tblId="DT_SECOND"), dict(objL1="11+29"), dict(objL2="26")):
        with pytest.raises(ValueError):
            lookup._plan("kosis_values", dict(CODES, **invalid), question)


def test_manual_and_model_law_comparisons_require_a_bound_edition(member, browsers, monkeypatch):
    from galpi import connector_law_links, connector_operations
    from tests.galpi.test_connector_law_links import CHANGE, SOURCE
    from tests.galpi.test_accounts import SECOND
    c = member
    law = next(i for i in user(c, "list")["items"] if i.get("lawTools"))
    calls = []

    def public(endpoint, name, args, headers, transport, **kwargs):
        calls.append((name, args))
        if name == "search_law_name":
            return dict(query="가상법", 결과=[dict(MST="234",법령명="가상법",시행일자="20250101",ef_yd="20250101")])
        assert name == "compare_law_versions"
        assert args == dict(mst="234", no="제3조", from_date="20230401", to_date="20250501")
        return CHANGE

    monkeypatch.setattr(connector_operations, "tool_output", public)
    monkeypatch.setattr(connector_law_links, "tool_output", public)
    hit, = user(c, "search", law, values=dict(query="가상법"))["records"]
    other = browsers()
    register(other, SECOND)
    dates = dict(article="제3조",from_date="2023-04-01",to_date="2025-05-01")
    for bad in (dict(dates, mst="235"), dict(dates, from_date="2024-02-30"), dict(query="검색어", **dates)):
        user(c, "consult_law", law, token=hit["token"], values=bad, status=400)
    user(other, "consult_law", law, token=hit["token"], values=dates, status=409)
    assert len(calls) == 1
    row, = user(c, "consult_law", law, token=hit["token"], values=dates)["records"]
    assert row["url"] == SOURCE and "종전" in row["body"] and not row["can_read"]
    user(c, "auto.set", consent="granted")
    search = call("search_public", source="law", query="가상법")
    compare = call("consult_law", result="S1", operation="compare", article="제3조",
                   from_date="20230401", to_date="20250501")
    c.primary.replies = [search, compare, "두 시행본의 문구 [S2]"]
    question = "가상법 제3조를 2023년 4월 1일과 2025년 5월 1일 기준으로 비교해 줘."
    turn = say(c, _thread(c), "luna", question)
    assert "consult_law" not in c.menus[0] and "consult_law" in c.menus[1]
    assert len(calls) == 4 and reference(c, turn, 2)["excerpt"] == row["body"]
    c.primary.replies = [compare, "조회 불가"]
    say(c, _thread(c), "luna", question)
    assert len(calls) == 4 and "consult_law" not in c.menus[-2]


@pytest.mark.parametrize("error,retries", [(httpx.ReadTimeout, 1), (httpx.RemoteProtocolError, 1), (ValueError, 0)])
def test_builtin_retry_only_for_transient_kosis_reads(member, monkeypatch, error, retries):
    from galpi import connector_aggregate
    c = member
    times = []
    def fake(query, transport, headers, check):
        times.append(query)
        if len(times) == 1:
            raise error("remote_format")
        return []
    monkeypatch.setattr(connector_aggregate, "collect", fake)
    user(c, "auto.set", consent="granted")
    c.primary.replies = [call("kosis_values", **CODES), "조회 불가"]
    say(c, _thread(c), "luna", "기관 101 DT_1B040A3 서울 부산 11+26 2023~2024년 T20 조회")
    assert len(times) == 1 + retries


def test_cross_file_calculation_uses_verified_summaries_only(member, monkeypatch):
    from galpi import connector_portal_attachment
    from galpi.connector_table_regions import PROVINCE_GROUP
    c = member
    downloads = []
    def download(number, transport_for, check):
        check()
        downloads.append(number)
        return "시도,유형,비고\n서울,갑,비전송메모\n서울,을,비전송메모\n서울,갑,비전송메모\n".encode(), "csv"
    monkeypatch.setattr(connector_portal_attachment, "download", download)
    user(c, "auto.set", consent="granted")
    def one(label):
        return dict(call("analyze_public_file", result="S1", group_by=PROVINCE_GROUP,
                         filter_column="유형", filter_value=label), call_id="call_"+label)
    compare = call("compare_public", left="S2", right="S3", measure="rows", scale=None)
    c.primary.replies = [SEARCH, one("갑"), one("을"), compare, "차이 1 [S2] [S3]"]
    turn = say(c, _thread(c), "luna", QUESTION)
    assert "compare_public" not in c.menus[2] and "compare_public" in c.menus[3]
    assert "계산값" in str(c.primary.inputs[-1]) and downloads == ["12345"]
    assert all("비전송메모" not in reference(c, turn, i)["excerpt"] for i in (2,3))
    assert "비전송메모" not in str(c.primary.inputs)
    assert "analysis_metrics" not in str(c.primary.inputs)
