"""Exercise both network contracts with an in-process HTTP transport only."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from galpi import LiveSource, create_app
from tests.galpi.test_application import Recorder, send, result, action
from tests.galpi.test_workspace import chat, file, read, offline


@pytest.mark.parametrize("protocol", ["api","mcp-structured","mcp-text"])
def test_remote_search_read_and_citation_only_on_demand(protocol, tmp_path):
    requests, operations = [], []
    row = dict(key="evt_7",title="예약",version="r1",updated=10,body="원격 자료 12시 접수")
    def respond(request):
        requests.append((request.method,request.url.path))
        assert request.headers["X-Source"]=="fictional"
        if request.method == "DELETE":
            return httpx.Response(204)
        payload = json.loads(request.content)
        if protocol == "api":
            operations.append(payload)
            return httpx.Response(200,json={"records":[row]})
        op = payload["method"]
        if op == "initialize":
            return httpx.Response(200,headers={"Mcp-Session-Id":"mock"},
                json=dict(jsonrpc="2.0",id=payload["id"],result=dict(protocolVersion="2025-03-26")))
        assert request.headers["Mcp-Session-Id"] == "mock"
        if op == "notifications/initialized":
            return httpx.Response(202)
        assert op == "tools/call"
        args = payload["params"]
        operations.append(dict(operation={"find":"search","lookup":"read"}[args["name"]],**args["arguments"]))
        data = dict(records=[row])
        out = (dict(structuredContent=data) if protocol=="mcp-structured"
               else dict(content=[dict(type="text",text=json.dumps(data))]))
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=payload["id"],result=out))

    p, root = Recorder(), tmp_path/"office"
    st = create_app(root,p).state.store
    token = st.identity("synthetic")
    with st.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
    source = LiveSource(name="agenda",description="행사 등록 정보",owner=owner,
                        workspace="",destination="fixture",endpoint="https://test.invalid/online",
                        transport=httpx.MockTransport(respond),headers={"X-Source":"fictional"},
                        mcp_tools=None if protocol=="api" else dict(search="find",read="lookup"))
    app = create_app(root,p,skills=[source])
    with TestClient(app,headers={"authorization":"Bearer "+token}) as c:
        path = chat(c)
        send(c,path,"인사")
        p.replies = [action("search","local",query="일정"),"끝"]
        send(c,path,"지난 일정")
        assert result(p,"local")["live_via_search_in"] == ["agenda"] and not requests
        p.replies = [action("search_in","remote",query="접수",collection="agenda",source=None),
                     read("S1"),"접수했습니다. [S1]"]
        tid = send(c,path,"예약 접수를 확인해 줘")
        assert "원격 자료" in str(result(p,"remote")) and result(p,"r")["body"] == row["body"]
        assert operations == [{"operation":"search","query":"접수"},{"operation":"read","key":"evt_7"}]
        assert "fictional" not in str(p.inputs)
        ref = f"/api/turns/{tid}/references/1"
        assert c.get(ref).json()["excerpt"] == row["body"]
        row.update(version="r2",body="원격 자료 14시 접수")
        assert c.get(ref).status_code == 404
        send(c,path,"고마워")
        assert len(operations)==4 and "원격 자료" not in str(p.inputs[-1])
        p.replies = [action("search_in","again",query="접수",collection="agenda",source=None),"갱신됨"]
        send(c,chat(c),"현재 내용")
        assert row["body"] in str(result(p,"again")) and len(operations)==5
        with st.db() as db:
            for tbl in ("sources","blocks","record_vectors"):
                assert db.execute(f"select count(*) from {tbl}").fetchone()[0] == 0
        if protocol != "api":
            assert requests.count(("DELETE","/online"))==len(operations)


def test_turn_isolates_live_and_local_lookup(tmp_path):
    p, root = Recorder(), tmp_path/"office"
    st = create_app(root, p).state.store
    token = st.identity("synthetic")
    with st.db() as db:
        owner = db.execute("select id from users").fetchone()[0]
    requests = []
    row = dict(key="entry", title="일정", version="r1", updated=10, body="공개 설명 자료")
    def respond(request):
        requests.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"records": [row]})
    def connection(name, endpoint=None):
        return LiveSource(name=name, description="시험용 자료", owner=owner, workspace="",
                          destination="fixture", endpoint=f"https://test.invalid/{endpoint or name}",
                          transport=httpx.MockTransport(respond))
    sources = [connection("agenda"), connection("notes")]
    with TestClient(create_app(root, p, skills=sources), headers={"authorization": "Bearer "+token}) as c:
        doc = file(c, "local.txt", "계정 내부 회의 메모")
        remote = lambda i, query, collection="agenda": action(
            "search_in", i, query=query, collection=collection, source=None)
        p.replies = [remote("unbound", "모델이 따로 만든 검색어"), "끝"]
        send(c, chat(c), "일정을 알려 줘", files=[doc])
        assert result(p, "unbound")["error"] == "live_query_requires_user_text" and not requests
        p.replies = [read(doc, "local"), remote("outbound", "일정"), "끝"]
        send(c, chat(c), "일정을 알려 줘")
        assert "계정 내부 회의 메모" in str(result(p, "local"))
        assert result(p, "outbound")["error"] == "live_source_isolated" and not requests

        p.replies = [remote("inbound", "일정"),
            read(doc, "blocked_local"),
            remote("blocked_remote", "일정", "notes"),
            read("S1", "exact"),
            "확인 [S1]"]
        tid = send(c, chat(c), "일정을 알려 줘")
        reference = result(p, "inbound")[0]["source"]
        assert result(p, "blocked_local")["error"] == result(p, "blocked_remote")["error"] == "live_source_isolated"
        assert result(p, "exact")["body"] == row["body"]
        assert requests == [("/agenda", dict(operation="search", query="일정")),
                            ("/agenda", dict(operation="read", key="entry"))]
        p.replies = [read(reference, "stale"), "끝"]
        send(c, chat(c), "이전 자료 확인")
        assert result(p, "stale")["error"] == "live_reference_required"

    # Reopening a reference issued by the former connector must not send its
    # record key to a newly configured endpoint with the same displayed name.
    changed = create_app(root, p, skills=[connection("agenda", "new")])
    with TestClient(changed, headers={"authorization": "Bearer "+token}) as c:
        assert c.get(f"/api/turns/{tid}/references/1").status_code == 404
    assert len(requests) == 2
