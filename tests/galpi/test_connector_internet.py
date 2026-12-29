"""Three internet sources. Live requests require explicit opt-in and a disposable Galpi store."""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from galpi import connector_operations as ops
from galpi.connector_config import Configuration
from galpi.connector_guide import registration_guide
from galpi.connectors import _validate, Problem
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import operator, post
from tests.galpi.test_connector_config import URL, settings, restart
from tests.galpi.test_connector_templates import OPTIONS
from tests.galpi.test_connector_use import user
from tests.galpi.test_tool_market import find, publish, market
from tests.galpi.test_website import site

DOCUMENT = Path(__file__).resolve().parents[2]/"docs"/"connectors.internet.example.json"
HOSTS = {"www.law.go.kr","www.data.go.kr","kosismcp2026.vercel.app"}


def test_internet_templates_are_scoped_to_official_endpoints(settings):
    guide = registration_guide(ops.template_options(True), internet=True)
    assert json.loads(DOCUMENT.read_text()) == guide["manifest"]
    entries = guide["manifest"]["connectors"]
    assert len(entries) == 6 and {urlsplit(c["endpoint"]).hostname for c in entries} == HOSTS
    options = dict(OPTIONS,orgs=["가상기관"])
    closed = Configuration()
    settings(*entries,public=True)
    conf = Configuration()
    conf.prepare(options)
    assert len(conf.declarations)==6
    for row in entries:
        assert not row.get("auto_enable") and row["audience"]=="selected"
        with pytest.raises(Problem):
            _validate(row,options,closed.network)
        with pytest.raises(Problem):
            _validate(dict(row,auth="bearer"),options,conf.network)
        item=_validate(row,options,conf.network)
        query=item["operations"]["search"]
        assert query["profile"].startswith(("openlaw-", "datagokr-", "kosis-"))
        ops.values(query,guide["examples"][row["template"]]["values"])
        internal=_validate(dict(row,endpoint=URL,kind="mcp",auth="bearer"),options,conf.network)
        assert internal["operations"]["search"]["method"]=="MCP"
        assert internal["operations"]["search"]["profile"].startswith(("law-","data-","kosis-"))
        if row["template"]=="public-data":
            assert item["operations"]["read"]["endpoint"].startswith("https://www.data.go.kr/catalog/")
            assert internal["operations"]["read"]["endpoint"] == URL
            with pytest.raises(Problem):
                _validate(dict(row,endpoint="https://other.example/list"),options,conf.network)


@pytest.mark.skipif(os.getenv("GALPI_RUN_INTERNET_CONNECTORS")!="1", reason="uses real public HTTPS services")
def test_internet_activation_and_member_queries(operator, settings, browsers, site):
    from scripts.galpi_eval_store import isolated_host
    isolated_host()
    admin, member = operator, browsers()
    register(member, SECOND)
    guide = registration_guide(ops.template_options(True), internet=True)
    manifest = guide["manifest"]
    assert manifest == json.loads(DOCUMENT.read_text())
    entries = manifest["connectors"]
    assert {urlsplit(row["endpoint"]).hostname for row in entries} == HOSTS
    for row in entries:
        sample = guide["examples"][row["template"]]
        row.pop("orgs")
        row.update(users=[member.headers["X-Galpi-Workspace"]], auto_enable=True, test_values=sample["values"])
        if sample["read_values"]:
            row["test_read_values"] = sample["read_values"]
    settings(*entries, public=True, routes=[])
    restart(admin)
    listing = post(admin,"list")["items"]
    assert len(listing)==6
    for item in listing:
        print("test",item["template"],item["enabled"],item["tested"],item["error"],flush=True)
    assert all(r["enabled"] and r["tested"] and not r["error"] for r in listing)
    restart(admin)
    assert {r["id"]:r["revision"] for r in listing} == {
        r["id"]:r["revision"] for r in post(admin,"list")["items"] if r["enabled"]}
    assert not user(admin,"list")["items"] and not user(member,"list",model="solar")["items"]
    for item in listing:
        card = find(admin,item["id"],ops=True)
        publish(admin, card, scope="all", ops=True, field="기타", tags=["공개자료"], example="공개자료를 조회합니다.")
    _member_queries(member, listing, guide)


@pytest.mark.skipif(os.getenv("GALPI_RUN_INTERNET_CONNECTORS")!="1", reason="uses real public HTTPS services")
def test_default_internet_member_queries_without_setup(browsers, site):
    from scripts.galpi_eval_store import isolated_host
    isolated_host()
    assert not os.getenv("GALPI_CONNECTORS_FILE")
    member = browsers()
    register(member)
    with member.web.db() as db:
        state = member.web.connectors.dashboard(db)
    assert state["internet_defaults"] and not state["allow_public"]
    assert all(c["builtin"] and c["enabled"] and not c["tested"] and c["auth"] == "none" for c in state["items"])
    assert not market(member)["admin"]
    _member_queries(member, state["items"], registration_guide(ops.template_options(True), internet=True))


def _member_queries(member, listing, guide):
    sources = {r["id"]:r for r in user(member,"list")["items"]}
    assert len(sources) == len(listing) == 6
    assert {urlsplit(c["endpoint"]).hostname for c in listing} == HOSTS
    visible = {f["id"] for c in market(member)["items"] if c["kind"] == "connector" and c["published"]
               for f in c.get("features", [c])}
    for item in listing:
        name = item["template"]
        assert item["id"] in visible
        src = sources[item["id"]]
        sample = guide["examples"][name]
        response = user(member,"search",src,values=sample["values"])
        records = response["records"]
        assert records and all(r["body"] for r in records)
        chosen = records[0]
        if src["can_read"]:
            chosen, = user(member,"read",src,values=sample["read_values"],token=chosen["token"])["records"]
        if name=="kosis-data":
            chosen, = user(member,"aggregate",src,values=sample["values"])["records"]
            assert chosen["statistics"]["count"]==4
        assert urlsplit(chosen["url"]).hostname in ("www.law.go.kr","www.data.go.kr","kosis.kr")
        assert chosen["body"] and chosen["url"]!=item["endpoint"]
        print("member",name,len(records),src["can_read"],chosen["url"],flush=True)


def test_browser_public_templates_and_private_switch(operator, settings, site):
    from tests.galpi.test_connector_dashboard import screen
    from tests.galpi.test_connector_admin import PAGE, FIRST

    settings(public=True)
    restart(operator)
    operator.web.connectors.transport = lambda address: pytest.fail("unexpected connection")
    saved = []

    def serve(route):
        if route.request.url != "https://admin.test" + PAGE:
            return route.abort()
        if route.request.method == "GET":
            response = operator.get(PAGE)
            return route.fulfill(body=response.text,content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy":response.headers["content-security-policy"]})
        body = route.request.post_data_json
        assert body["action"]=="save" and not body.get("secret")
        response=operator.post(PAGE,json=body)
        assert response.status_code==200
        saved.append(body["config"])
        return route.fulfill(json=response.json())

    with screen(serve) as page:
        page.click("#registrationGuide > summary")
        for row in json.loads(DOCUMENT.read_text())["connectors"]:
            page.select_option("#template",row["template"])
            assert page.input_value("#endpoint")==row["endpoint"]
            assert page.is_disabled("#auth") and page.input_value("#auth")=="none"
            assert json.loads(page.text_content("#configExample pre"))["connectors"]==[row]
            if row["template"]=="law-cases":
                assert "부당해고" in page.text_content("#guideFields")
        with page.expect_download() as download:
            page.click("#downloadExample")
        assert download.value.suggested_filename==DOCUMENT.name
        assert json.loads(download.value.path().read_text())==json.loads(DOCUMENT.read_text())
        page.select_option("#template","public-data")
        page.select_option("#route",URL)
        assert page.is_enabled("#auth") and "evidence_search_v1" in page.text_content("#templateSummary")
        assert not json.loads(page.text_content("#configExample pre"))["allow_public"]
        page.select_option("#auth","bearer")
        page.fill("#secret",FIRST)
        page.click("#restorePublic")
        assert page.is_disabled("#auth") and not page.input_value("#secret")
        assert "공식 목록 검색" in page.text_content("#templateSummary")
        page.check("#templateConsent")
        page.check('#models input[value="luna"]')
        page.check("#users input")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        assert saved[0]["kind"]=="openapi" and saved[0]["auth"]=="none"
        page.click("#fillExample")
        assert page.input_value('#conditions [data-name="query"]')=="공영주차장"
