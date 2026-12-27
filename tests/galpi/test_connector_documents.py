"""Document lists and originals, without statistics or public network access."""
import hashlib
import json

import httpx
import pytest

from galpi.connector_operations import _map
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers
from tests.galpi.test_connector_admin import operator, get_api, post, save
from tests.galpi.test_connector_use import user
from tests.galpi.test_website import LUNA, _thread, site


BASE = "https://catalog.example.org"


@pytest.mark.parametrize("mcp", [False,True], ids=["api","mcp"])
@pytest.mark.parametrize("detail", [False,True], ids=["list","original"])
def test_documents_without_statistics(operator, site, mcp, detail):
    c = operator
    endpoint = BASE + ("/mcp" if mcp else "/documents")
    search = dict(endpoint=endpoint, method="MCP" if mcp else "GET", inputs=[],
                  fields=dict(list="$", id="code", title="topic", body="summary", url="link"))
    read = dict(endpoint=endpoint if mcp else endpoint+"/{code}", method=search["method"],
                inputs=[{"name":"code","type":"string","in":"argument" if mcp else "path","required":True}],
                fields=dict(body="$" if mcp else "document"), id_input="code")
    if mcp:
        search["tool"], read["tool"] = "list_documents", "get_document"
    operations = dict(search=search)
    if detail:
        operations["read"] = read
    item = save(c, get_api(kind="mcp" if mcp else "openapi", endpoint=endpoint,
                           read_only=True, operations=operations))
    rows = [dict(code=i, topic="공모 "+i, summary="목록 내용 "+i, link=BASE+"/view/"+i,
                 version="search-edition", updated="2026-04-17", extra="unsent-column") for i in ("A","B")]
    calls = []

    def remote(req):
        if not mcp:
            calls.append(req.url.path)
            if req.url.path=="/documents":
                return httpx.Response(200,json=rows)
            return httpx.Response(200,json=dict(document="문서 본문 "+req.url.path.split("/")[-1]))
        rpc = json.loads(req.content)
        if rpc["method"]=="notifications/initialized":
            return httpx.Response(202)
        if rpc["method"]=="initialize":
            result = dict(protocolVersion="2025-03-26", capabilities={})
        else:
            name = rpc["params"]["name"]
            calls.append(name)
            if name=="list_documents":
                result = dict(content=[dict(type="text",text=json.dumps(row)) for row in rows])
            else:
                assert name=="get_document"
                code = rpc["params"]["arguments"]["code"]
                result = dict(content=[dict(type="text",text="문서 본문 "+code),dict(type="text",text="별첨")])
        return httpx.Response(200,json=dict(jsonrpc="2.0", id=rpc["id"], result=result))

    c.web.connectors.transport = lambda address:httpx.MockTransport(remote)
    trial = post(c,"test",item)["result"]
    assert len(trial["records"])==2 and ("read_record" in trial)==detail
    if detail:
        assert trial["read_record"]["title"]=="공모 A"
        assert trial["read_record"]["url"]==BASE+"/view/A"
        assert trial["read_record"]["body"].startswith("문서 본문 A")
    post(c,"enable",item)
    src, = user(c,"list")["items"]
    assert "statistics" not in src
    first, chosen = user(c,"search",src,values={})["records"]
    assert chosen["can_read"]==detail and first["title"]=="공모 A"
    expected = "목록 내용 B"
    if detail:
        chosen, = user(c,"read",src,token=chosen["token"],values={},title="forged",url=BASE+"/fake")["records"]
        expected = "문서 본문 B" + ("\n\n별첨" if mcp else "")
        assert chosen["updated"]==0 and chosen["version"]==hashlib.sha256(expected.encode()).hexdigest()[:16]
    assert chosen["title"]=="공모 B" and chosen["url"]==BASE+"/view/B" and chosen["body"]==expected
    model = site.models[0]
    model.replies = ["선택한 자료 [S1]"]
    tid = say(c,_thread(c),"luna","자료를 요약하세요.",connectors=[chosen["token"]])
    sent = str(model.inputs[-1])
    assert "공모 B" in sent and expected.splitlines()[0] in sent
    assert all(t not in sent for t in ("목록 내용 A","unsent-column","forged","/fake"))
    if detail:
        assert "목록 내용 B" not in sent
    url = LUNA+"/turns/"+tid+"/references/1"
    citation = c.get(url).json()
    assert citation["url"]==BASE+"/view/B" and citation["excerpt"]==expected
    assert len(calls)==(4 if detail else 2)
    post(c,"pause",src)
    assert c.get(url).status_code==404


def test_read_metadata_precedence_and_origin():
    address = httpx.URL(BASE+"/read")
    selected = dict(title="목록",url="https://other.example.org/document")
    def read(**fields):
        row, = _map(dict(body="문서",**fields),dict(fields={}),address,"a",False,selected=selected)
        return row
    assert read()["url"]==str(address)
    selected["url"] = BASE+"/old"
    row = read(title="최종",url=BASE+"/new",version="2")
    assert row["url"]==BASE+"/new" and row["title"]=="최종" and row["version"]=="2"
    with pytest.raises(ValueError, match="mapping"):
        read(id="b")
