"""Administrative sources use reviewed templates and a synthetic internal HTTPS route."""
import json
import subprocess
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from galpi import connector_evidence, connector_operations as ops
from galpi.connector_config import Configuration
from galpi.connector_guide import registration_guide
from galpi.connectors import _save, _validate, Problem
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers, register, SECOND
from tests.galpi.test_connector_admin import FIRST, PAGE, get_api, operator, post, save
from tests.galpi.test_connector_config import URL, restart, settings
from tests.galpi.test_connector_dashboard import screen
from tests.galpi.test_connector_kosis import DATA, ARGS, SEARCH
from tests.galpi.test_connector_law import EDITION
from tests.galpi.test_connector_use import user
from tests.galpi.test_website import LUNA, site, _thread

OPTIONS = dict(models={"luna":"Luna"}, accounts={}, orgs=[])
SOURCE = "https://www.data.go.kr/data/12345/fileData.do"
CATALOG = dict(schemaVersion=1, items=[
    dict(id="local_1", title="가상 자료", excerpt="공개 목록 요약", sourceUrl=SOURCE,
         metadata=dict(detailOfficialId="12345:FILE", institution="시험청", hidden="not-sent"))])
DETAIL = dict(schemaVersion=1, title="공식 데이터셋 상세", sourceUrl=SOURCE, truncated=True,
              verificationStatus="CANDIDATE_UNCONFIRMED", canonicalRevision="sha256:"+"a"*64,
              blocks=[dict(type="paragraph", text="이용 조건을 확인하세요.")])


def config(template_name, **kwargs):
    spec = ops.template_options(False)[template_name]
    return dict(get_api(kind=spec["kind"], name=spec["name"], read_only=True, template=template_name, endpoint=URL), **kwargs)


def test_template_policies_and_file_round_trip(settings):
    options = ops.template_options(False)
    assert not any(row["endpoint"] for row in options.values())
    assert ops.template_options(True)["kosis-data"]["endpoint"].startswith("https://")
    settings(*(config(key, key=key) for key in options))
    conf = Configuration()
    conf.prepare(OPTIONS)
    assert len(conf.declarations) == len(options)
    for binding in conf.declarations.values():
        item = binding.item
        assert conf.permitted(item) and item["operations"]["search"]["endpoint"] == URL
        assert binding.query is None
    for patch in (dict(read_only=False),dict(template="made-up"),dict(operations={}),
                  dict(kind="get"),dict(kind="openapi"),dict(endpoint="https://other.test/mcp"),
                  dict(search_tool="another"),dict(template=[])):
        with pytest.raises(Problem):
            _validate(config("law", **patch), OPTIONS, conf.network)
    bad_op = dict(method="MCP", endpoint=URL, tool="lookup", inputs=[], profile="law-read")
    with pytest.raises(Problem):
        _validate(get_api(kind="mcp", endpoint=URL, operations=dict(search=bad_op), read_only=True), OPTIONS, conf.network)


WITHDRAWN = ("evidence-v1", "evidence-v2", "evidence-api", "briefing", "national-rnd")
EXAMPLE = Path(__file__).resolve().parents[2]/"docs"/"connectors.administration.example.json"


def test_only_three_sources_have_examples_and_all_trial_fields_are_valid(settings):
    keys = {"law", "law-cases", "law-interpretations", "public-data", "kosis-search", "kosis-data"}
    for public in (False, True):
        options = ops.template_options(public)
        assert set(options) == keys
        guide = registration_guide(options)
        assert guide["manifest"] == json.loads(EXAMPLE.read_text())
        assert set(guide["examples"]) == keys
        for key, sample in guide["examples"].items():
            operations = _validate(config(key), OPTIONS, Configuration().network)["operations"]
            args = ops.values(operations["search"], sample["values"])
            assert sample["values"].items() <= args.items()
            if "read" in operations:
                ops.values(operations["read"], sample["read_values"], locator="123")
            else:
                assert not sample["read_values"]


def test_removed_templates_do_not_probe_or_disable_other_declarations(settings):
    old = [config("public-data", key=key, template=key, auth="bearer", secret_file="missing.token",
                  auto_enable=True, test_values={"query":"unused"}) for key in WITHDRAWN]
    settings(*old, config("law",key="law"))
    conf = Configuration()
    conf.prepare(OPTIONS)
    assert len(conf.skipped)==5 and len(conf.declarations)==1
    for entry in old:
        assert not conf.permitted(entry)
        with pytest.raises(Problem):
            _validate(entry,OPTIONS,conf.network)
    settings(config("law",key="typo",template="lawz"))
    with pytest.raises(ValueError, match="invalid_GALPI_CONNECTORS_FILE"):
        Configuration().prepare(OPTIONS)


def test_previously_saved_withdrawn_source_cannot_connect(operator, settings, site):
    c = operator
    restart(c)
    old = save(c, config("public-data"))
    old.update(template="briefing", enabled=True, tested=True)
    with c.web.connectors.store.db() as db:
        _save(db, old)
    c.web.connectors.transport = lambda endpoint: pytest.fail("removed template contacted")
    assert post(c,"list")["items"][0]["blocked"]
    assert not user(c,"list")["items"]
    post(c,"test",old,values={"query":"test"},status=403)
    post(c,"enable",old,status=403)
    user(c,"search",old,values={"query":"test"},status=403)
    post(c,"delete",old)


def test_reject_mismatched_origin_detail_and_response_version():
    assert connector_evidence.citation("data-v1", SOURCE) == SOURCE
    for invalid in (SOURCE+"?next=elsewhere", SOURCE+"#other", SOURCE.replace("www.","evil@www."),
                    SOURCE.replace(".kr/",".kr.evil/"), SOURCE.replace("https:", "http:"), URL):
        assert not connector_evidence.citation("data-v1", invalid)
    assert not connector_evidence.citation(None, SOURCE)
    assert not connector_evidence.citation("law-search", SOURCE)
    with pytest.raises(ValueError):
        connector_evidence.normalize("data-detail", DETAIL, dict(officialId="54321:FILE"))
    with pytest.raises(ValueError):
        connector_evidence.normalize("evidence-v2", CATALOG, {})
    with pytest.raises(ValueError):
        connector_evidence.normalize("data-v1", dict(CATALOG,items=[dict(CATALOG["items"][0],metadata={})]), {})


def mock_sources(calls):
    def remote(req):
        assert str(req.url) == URL and req.headers["authorization"] == "Bearer "+FIRST
        rpc = json.loads(req.content)
        if rpc["method"] == "notifications/initialized":
            return httpx.Response(202)
        if rpc["method"] == "initialize":
            value = dict(protocolVersion="2025-03-26")
        else:
            name, args = rpc["params"]["name"], rpc["params"]["arguments"]
            calls.append((name,args))
            if name=="get_law":
                assert args["mst"]==EDITION["mst"]
            if name=="evidence_detail_v1":
                assert args==dict(officialId="12345:FILE")
            payload = {
                "search_laws":dict(sourceType="law",status="confirmed",results=[EDITION]),
                "get_law":dict(EDITION,status="confirmed",text="가상 시행본 내용"),
                "evidence_search_v1":CATALOG, "evidence_detail_v1":DETAIL, "kosis_get_data":DATA, "kosis_search":SEARCH,
            }[name]
            value = dict(content=[dict(type="text",text=payload)]) if isinstance(payload,str) else dict(structuredContent=payload)
        return httpx.Response(200,json=dict(id=rpc["id"],result=value))
    return httpx.MockTransport(remote)


def test_closed_sources_scoped_selection_and_citations(operator, settings, browsers, site):
    c, other = operator, browsers()
    register(other, SECOND)
    restart(c)
    calls = []
    c.web.connectors.transport = lambda endpoint: mock_sources(calls)
    records = []
    for key, values in (("law",{"query":"가상"}), ("public-data",{"query":"목록"}), ("kosis-data",ARGS)):
        entry = config(key, auth="bearer", audience="selected", users=[c.headers["X-Galpi-Workspace"]])
        saved = save(c, entry, FIRST)
        assert not calls
        post(c,"enable",saved,status=400)
        trial = post(c,"test",saved,values=values)
        assert trial["result"]["records"] and "not-sent" not in str(trial)
        post(c,"enable",saved)
        calls.clear()
        src = next(s for s in user(c,"list")["items"] if s["id"]==saved["id"])
        assert not user(other,"list")["items"] and not user(c,"list",model="solar")["items"]
        user(other,"search",src,values=values,status=403)
        assert not calls
        if key == "kosis-data":
            for action in ("search","aggregate"):
                user(c,action,src,values=dict(ARGS,startPrdDe="2025"),status=400)
            assert not calls
            record, = user(c,"aggregate",src,values=values)["records"]
            assert record["statistics"]["count"]==4 and record["url"].startswith("https://kosis.kr/")
        else:
            hit, = user(c,"search",src,values=values)["records"]
            user(c,"read",src,token=hit["token"],values={"officialId":"malformed"},status=400)
            record, = user(c,"read",src,token=hit["token"],values={})["records"]
            if key=="public-data":
                assert src["guidance"] and record["url"] == SOURCE and "원문 미포함" in record["body"]
            else:
                assert unquote(record["url"])==EDITION["sourceUrl"] and "가상 시행본 내용" in record["body"]
        records.append((src,record))
        calls.clear()
    site.models[0].replies=["답변 [S1] [S2] [S3]"]
    tid=say(c,_thread(c),"luna","선택한 자료를 확인하세요.",connectors=[r["token"] for _,r in records])
    assert not calls and "not-sent" not in str(site.models[0].inputs)
    for index,(src,record) in enumerate(records,1):
        ref=LUNA+f"/turns/{tid}/references/{index}"
        assert c.get(ref).json()["url"]==record["url"]
        assert not other.get(ref).is_success
        post(c,"pause",src)
        assert c.get(ref).status_code==404


def test_template_browser_registration(operator, settings, site):
    c, calls, requests = operator, [], []
    restart(c)
    c.web.connectors.transport = lambda endpoint: mock_sources(calls)

    def serve(route):
        if route.request.url != "https://admin.test" + PAGE:
            return route.abort()
        if route.request.method == "GET":
            response = c.get(PAGE)
            return route.fulfill(body=response.text, content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy":response.headers["content-security-policy"]})
        body = route.request.post_data_json
        requests.append(body["action"])
        response = c.post(PAGE, json=body)
        assert response.status_code == 200, response.json().get("error")
        return route.fulfill(json=response.json())

    with screen(serve) as page:
        assert "kosismcp2026" not in page.content()
        assert page.locator("#template optgroup").evaluate_all("gs=>gs.map(g=>g.label)") == [
            "국가법령정보","공공데이터","국가통계"]
        assert page.locator("#template optgroup option").count() == 6
        assert page.input_value("#template") == "law"
        page.select_option("#template", "")
        assert page.is_hidden("#registrationGuide")
        assert page.locator("#presets button").count() == 4
        page.select_option("#template","law")
        page.click("#registrationGuide > summary")
        for key in ("law", "law-cases", "law-interpretations", "kosis-search", "kosis-data", "public-data"):
            page.select_option("#template", key)
            assert page.input_value("#name") == ops.template_options(False)[key]["name"]
            assert not page.input_value("#endpoint")
            example = json.loads(page.text_content("#configExample pre"))
            assert len(example["routes"]) == len(example["connectors"]) == 1
            assert example["connectors"][0]["template"] == key
            assert example["routes"][0]["endpoint"] == example["connectors"][0]["endpoint"]
            assert page.is_visible("#guideFields")
            if key == "kosis-data":
                assert "DT_1B040A3" in page.text_content("#guideFields")
        page.select_option("#route", URL)
        page.select_option("#auth", "bearer")
        page.fill("#secret", FIRST)
        page.select_option("#audience", "all")
        page.check('#models input[value="luna"]')
        with page.expect_download() as event:
            page.click("#downloadExample")
        assert event.value.suggested_filename == EXAMPLE.name
        assert json.loads(event.value.path().read_text()) == json.loads(EXAMPLE.read_text())
        assert page.input_value("#endpoint")==URL and page.input_value("#secret")==FIRST
        assert not page.is_checked("#templateConsent")
        page.click("#registrationGuide > summary")
        page.click("#editor button[type=submit]")
        assert not calls and not requests
        page.check("#templateConsent")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        assert not calls and requests == ["save"] and page.is_disabled("#enable")
        exported = json.loads(page.text_content("#exportSettings pre"))
        assert exported["template"] == "public-data" and "operations" not in exported and FIRST not in str(exported)
        page.click("#modify")
        assert page.is_checked("#templateConsent") and not page.input_value("#secret")
        page.fill("#description","공공데이터 목록 시험")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        page.click("#fillExample")
        assert page.input_value('#conditions [data-name="query"]') == "공영주차장"
        assert page.input_value('#conditions [data-name="limit"]') == "3"
        assert not calls and requests == ["save","save"]
        page.fill('#conditions [data-name="query"]', "공개 목록")
        page.once("dialog",lambda dialog: dialog.dismiss())
        page.click("#fillExample")
        assert page.input_value('#conditions [data-name="query"]') == "공개 목록"
        page.click("#tester button[type=submit]")
        page.wait_for_selector("#enable:enabled")
        assert "이용 안내 미리보기" in page.text_content("#records")
        page.click("#enable")
        page.wait_for_selector("#pause")
        assert [name for name,_ in calls] == ["evidence_search_v1", "evidence_detail_v1"]
        assert requests == ["save","save","test","enable"]
        assert user(c,"list")["items"][0]["guidance"]


def test_internal_example_never_falls_back_to_internet(monkeypatch):
    example = Path(__file__).resolve().parents[2]/"docs"/"connectors.administration.example.json"
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(example))
    monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    conf = Configuration()
    conf.prepare(dict(OPTIONS,orgs=["가상기관"]))
    assert len(conf.routes)==3 and len(conf.declarations)==6
    for entry in conf.declarations.values():
        assert entry.query is None and conf.network.internal(entry.item["endpoint"])
        assert entry.item["audience"]=="selected" and conf.permitted(entry.item)
    with pytest.raises(ValueError):
        conf.network.endpoint(ops.template_options(True)["kosis-data"]["endpoint"])


def test_member_browser_keeps_three_sources_and_prefills_only_codes(operator, settings, site):
    root = Path(__file__).resolve().parents[2]
    esbuild = root/"node_modules"/".bin"/"esbuild"
    if not esbuild.is_file():
        pytest.skip("requires installed web dependencies")
    bundle = subprocess.run(
        [str(esbuild), "--bundle", "--loader=tsx", "--loader:.css=empty", "--jsx=automatic",
         '--define:import.meta.url="https://admin.test/member.js"'], cwd=root, check=True, capture_output=True,
        text=True, input="""
        import {useState} from 'react';
        import {createRoot} from 'react-dom/client';
        import {ConnectorSources} from './web/ConnectorSources';
        const root = document.querySelector('#root');
        function Demo(){
          const [selection,change] = useState([]);
          return <><ConnectorSources account={root.dataset.uid} workspace="" model="luna" question=""
            selection={selection} change={change} close={()=>{}}/><output id="count">{selection.length}</output></>
        }
        createRoot(root).render(<Demo/>)
        """)
    c, calls = operator, []
    restart(c)
    c.web.connectors.transport = lambda endpoint: mock_sources(calls)
    for key, values in (("law",{"query":"가상"}), ("public-data",{"query":"목록"}),
                        ("kosis-search",{"keyword":"통계"}), ("kosis-data",ARGS)):
        saved = save(c, config(key,auth="bearer"), FIRST)
        post(c, "test", saved, values=values)
        post(c, "enable", saved)
    calls.clear()

    def serve(route):
        if route.request.url == "https://admin.test" + PAGE:
            uid = c.headers["X-Galpi-Workspace"]
            html = f'<div id="root" data-uid="{uid}"></div><script src="/member.js"></script>'
            return route.fulfill(body=html, content_type="text/html; charset=utf-8")
        if route.request.url == "https://admin.test/member.js":
            return route.fulfill(body=bundle.stdout, content_type="text/javascript; charset=utf-8")
        if route.request.url == "https://admin.test/work/connectors":
            result = c.post("/work/connectors", json=route.request.post_data_json)
            assert result.status_code == 200, result.json().get("error")
            return route.fulfill(json=result.json())
        return route.abort()

    with screen(serve) as page:
        def click(name):
            page.get_by_role("button", name=name, exact=True).click()

        def search(key, term):
            page.select_option("select[aria-label=자료원]", label=config(key)["name"])
            page.fill("[name=condition-0]", term)
            click("검색")

        search("public-data", "목록")
        click("이용 안내")
        click("이용 안내 선택")
        assert page.text_content("#count") == "1"
        click("검색 결과로")

        search("law", "법령")
        click("원문 조회")
        page.locator(".connector-conditions button").last.click()
        click("원문 선택")
        assert page.text_content("#count") == "2"
        click("검색 결과로")

        search("kosis-search", "통계")
        click("통계값 조회 조건 채우기")
        assert calls[-1][0] == "kosis_search"
        assert page.input_value("[name=condition-0]") == ARGS["orgId"]
        assert page.input_value("[name=condition-1]") == ARGS["tblId"]
        click("전체 집계")
        for field, name in ((2,"itmId"), (3,"objL1"), (8,"startPrdDe"), (9,"endPrdDe")):
            page.fill(f"[name=condition-{field}]", ARGS[name])
        click("집계 실행")
        click("자료 선택")
        assert page.text_content("#count") == "3"
        assert [name for name,_ in calls] == [
            "evidence_search_v1", "evidence_detail_v1", "search_laws", "get_law", "kosis_search", "kosis_get_data"]
        assert calls[-1][1] == ARGS
