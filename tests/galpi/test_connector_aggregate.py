"""End-to-end explicit aggregate lookups on disposable connector stores."""

import json
from threading import Event

import httpx
import pytest

from galpi import connector_aggregate as agg
from galpi.connectors import BANK
from galpi.core.context import BOUNDARY
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import FIRST, get_api, operator, post, response_bank, save
from tests.galpi.test_connector_statistics_config import config
from tests.galpi.test_connector_use import user
from tests.galpi.test_website import LUNA, _thread, site


def enable(c, data, token=""):
    item = save(c, data, token)
    assert post(c, "test", item, query="2023", values={})["items"][0]["tested"]
    return post(c, "enable", item)["items"][0]


def bank(c):
    c.web.connectors.transport = lambda endpoint: httpx.MockTransport(lambda r: response_bank())
    return enable(c, get_api(kind="worldbank", endpoint=BANK))


def batch(page):
    meta = dict(page=page, pages=2, total=6, lastupdated="2026-01-01")
    iso = "KOR" if page == 1 else "JPN"
    return [meta, [dict(countryiso3code=iso, country=dict(value=iso), unit="", date=str(2020+i),
                        indicator=dict(id="SP.POP.TOTL", value="Population, total"),
                        value=n, comment="private-payload")
                   for i,n in enumerate([100, 141, 200] if page == 1 else [300, None, 500])]]


YEARS = dict(start=2020, end=2022, countries="kor, JPN;KOR")


def test_aggregate_and_regular_pick_bind_only_the_summary_and_freeze_source(operator, browsers, site):
    c = operator
    other = browsers()
    register(other, SECOND)
    item = bank(c)
    assert item["supports_statistics"]
    ordinary, = user(c, "search", item, query="2023")["records"]
    calls = []

    def remote(r):
        calls.append(r)
        assert r.url.path == "/v2/country/KOR;JPN/indicator/SP.POP.TOTL"
        assert r.url.params["date"] == "2020:2022"
        return httpx.Response(200, json=batch(int(r.url.params["page"])))

    c.web.connectors.transport = lambda url: httpx.MockTransport(remote)
    for invalid in [dict(countries="ALL"), dict(countries="KOR/USA"), dict(start=2025,end=2024), dict(page=2)]:
        user(c, "aggregate", item, values=invalid, status=400)
    user(c, "aggregate", item, values=YEARS, model="solar", status=403)
    assert not calls
    record, = user(c, "aggregate", item, values=YEARS)["records"]
    assert len(calls) == 2 and not record["can_read"]
    meta = record["statistics"]
    assert (meta["count"],meta["missing"],meta["pages"]) == (6,1,2)
    assert "rows" not in meta and "141" not in record["body"]
    assert user(other,"list",tokens=[record["token"]])["valid"] == []
    path = _thread(c)
    site.models[0].replies = ["answer [S1] [S2]"]
    tid = say(c, path, "luna", "집계표 비교", connectors=[record["token"], ordinary["token"]])
    sent = site.models[0].inputs[-1]
    refs = [r for entry in sent if entry.get("role") == "user"
            for part in entry["content"] if part["text"].startswith(BOUNDARY)
            for r in json.loads(part["text"][len(BOUNDARY):]) if "body" in r and r.get("ref")]
    assert [r["body"] for r in refs] == [record["body"], ordinary["body"]]
    assert not any(s in str(sent) for s in ("countryiso3code", "statistics", "private-payload"))
    with c.web.db() as db:
        db.execute("DELETE FROM galpi_connector_results")
    url = LUNA+"/turns/"+tid+"/references/"
    ref = c.get(url+"1").json()
    assert ref["excerpt"] == record["body"]
    assert ref["statistics"]["rows"][1] == ["세계은행","총인구","KOR KOR","2021","141","명","1"]
    assert ref["statistics"]["rows"][4][4] == ""
    assert "statistics" not in c.get(url+"2").json()
    assert not other.get(url+"1").is_success
    post(c, "pause", item)
    assert c.get(url+"1").status_code == 404
    assert len(calls) == 2


@pytest.mark.parametrize("case",["page","partial","repeated","version","large","bad_period","invalid","timeout"])
def test_never_create_partial_or_double_counted_attachments(operator, case):
    c = operator
    item = bank(c)

    def remote(r):
        page = int(r.url.params["page"])
        meta, rows = batch(page)
        if case == "large":
            meta.update(total=10001)
        elif case == "partial":
            rows.pop()
        elif case == "repeated":
            rows = batch(1)[1]
        elif case == "page":
            meta.update(page=1)
        elif case == "version" and page == 2:
            meta.update(lastupdated="2026-01-02")
        elif case == "invalid":
            rows[0]["value"] = True
        elif case == "bad_period":
            rows[-1]["date"] = "2023"
        elif case == "timeout" and page == 2:
            raise httpx.ReadTimeout("private-payload")
        return httpx.Response(200, json=[meta,rows])

    c.web.connectors.transport = lambda url: httpx.MockTransport(remote)
    error = user(c,"aggregate",item,values=YEARS,status=502)["error"]
    assert error and "private" not in error
    with c.web.db() as db:
        assert db.execute("SELECT count(*) FROM galpi_connector_results").fetchone()[0] == 0


@pytest.mark.parametrize("mcp", [False, True])
def test_custom_api_and_mcp_use_approved_paging_and_exact_decimal_literals(operator, site, mcp):
    c = operator
    data = config(mcp)
    data["auth"] = "bearer"
    op = data["operations"]["search"]
    op["inputs"].append({"name":"agency", "label":"기관", "type":"string", "required":False,
                         "in":"argument" if mcp else "query"})
    op["statistics"].update(pages="meta.pages", indicator="indicator")
    op["fields"].update(version="@.meta.rev")
    calls = []

    def remote(r):
        assert r.headers["Authorization"] == "Bearer " + FIRST
        if mcp:
            rpc = json.loads(r.content)
            if rpc["method"] == "initialize":
                return httpx.Response(200, json=dict(id=1, result=dict(protocolVersion="2025-03-26")))
            if rpc["method"] == "notifications/initialized":
                return httpx.Response(202)
            assert rpc["params"]["name"] == "lookup"
            args = rpc["params"]["arguments"]
        else:
            args = dict(r.url.params)
        page = int(args.get("pageNo", 1))
        calls.append((page, args))
        result = dict(meta=dict(total=2, pages=2, agency="집계기관", rev="22"),
                      rows=[dict(office=dict(name="도시"+str(page)), year=2023, indicator="접수",
                                 count="NUMBER", password=FIRST, privateColumn="unmapped-column")])
        if mcp:
            result = dict(id=2,result=dict(structuredContent=result))
        return httpx.Response(200, content=json.dumps(result).replace('"NUMBER"', "1.00000000000000000002"))

    c.web.connectors.transport = lambda url: httpx.MockTransport(remote)
    item = enable(c, data, FIRST)
    source, = user(c,"list")["items"]
    assert [i["name"] for i in source["statistics"]["inputs"]] == ["agency"]
    assert len(source["inputs"]) == 3
    user(c,"aggregate",item,values=dict(pageNo=1),status=400)
    user(c,"aggregate",item,values=dict(limit=4000),status=400)
    calls.clear()
    result, = user(c,"aggregate",item,values=dict(agency="테스트"),group="period")["records"]
    assert [p for p,_ in calls] == [1,2]
    assert all(a["agency"] == "테스트" and int(a["limit"]) == 100 for _,a in calls)
    assert "기관=테스트" in result["body"] and "집계기관 · 접수 · 단위 건" in result["body"]
    assert "2.00000000000000000004" in result["body"]
    assert "unmapped-column" not in str(result)
    site.models[0].replies = ["answer [S1]"]
    tid = say(c,_thread(c),"luna","근거 확인",connector=result["token"])
    ref = c.get(LUNA+"/turns/"+tid+"/references/1").json()
    assert len(ref["statistics"]["rows"]) == 2
    assert "unmapped-column" not in str(ref) and FIRST not in str(ref)


def test_cancel_before_next_page_and_no_expansion_of_fixed_or_internal_routes(operator, monkeypatch):
    c = operator
    item = bank(c)
    network = c.web.connectors.network
    assert not agg.available(dict(item, endpoint=BANK+"&date=2021"),network)
    assert not agg.available(dict(item, auth="bearer"),network)
    cancelled = Event()
    requests = []

    def remote(r):
        requests.append(r)
        cancelled.set()
        return httpx.Response(200, json=batch(1))

    def check():
        if cancelled.is_set():
            raise RuntimeError("cancel")

    query = agg.plan(item,network,dict(values=YEARS))
    with pytest.raises(RuntimeError, match="cancel"):
        agg.collect(query, lambda url: httpx.MockTransport(remote), {}, check)
    assert len(requests) == 1
    monkeypatch.setattr(network, "internal", lambda url: True)
    assert not agg.available(item, network)


def test_revocation_after_first_page_prevents_second_request(operator):
    c = operator
    item = bank(c)
    calls = []

    def remote(r):
        calls.append(r)
        post(c, "pause", item)
        return httpx.Response(200, json=batch(1))

    c.web.connectors.transport = lambda url: httpx.MockTransport(remote)
    user(c, "aggregate", item, values=YEARS, status=409)
    assert len(calls) == 1


def test_no_page_variable_requires_complete_result_and_empty_is_not_zero(operator):
    c = operator
    data = config()
    op = data["operations"]["search"]
    op["inputs"] = []
    for key in ("page", "page_size"):
        op["statistics"].pop(key)
    payload = dict(meta=dict(total=2, agency="발행 기관"), rows=[dict(office=dict(name="기관 A"), year=2023, count=2)])
    c.web.connectors.transport = lambda url: httpx.MockTransport(lambda r:httpx.Response(200, json=payload))
    item = enable(c, data)
    user(c, "aggregate", item, status=502)
    payload["meta"]["total"] = 1
    result, = user(c, "aggregate", item)["records"]
    assert result["statistics"]["count"] == 1
    payload.update(rows=[])
    payload["meta"]["total"] = 0
    assert user(c, "aggregate", item)["records"] == []
