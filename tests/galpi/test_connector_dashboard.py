"""Rendering tests for the server-only connector administration page."""
import base64
from contextlib import contextmanager
import hashlib
from html import unescape
import json
import os
from pathlib import Path
import re

import pytest

from galpi.connector_dashboard import CSP, dashboard


def example():
    row = dict(id="example", name='"><svg onload="alert(1)">', revision=1, kind="mcp",
               endpoint="https://example.org/mcp", description="</script><script>alert(1)</script>",
               auth="bearer", secret="raw-secret", bearer_file="private-file",
               has_secret=True, error="remote <script>", models=["luna"])
    return dict(items=[row], models={"luna":"GPT-6 Luna"}, orgs=["가상기관 & 산하기관"],
                accounts={"a"*32:"<가입자>"}, presets={"mcp":row}, result={"message":"old-preview"})


def test_dashboard_publishes_only_metadata_as_escaped_data():
    page = dashboard('uid" onload="bad', example())
    for text in ("raw-secret", "private-file", "old-preview", "<svg", "<가입자>", 'onload="bad"'):
        assert text not in page
    assert page.count("<script>") == page.count("</script>") == 1
    data = json.loads(unescape(re.search(r'data-initial="(.*?)"', page)[1]))
    assert data.keys() == {"items","presets","orgs","accounts","models"}
    assert data["items"][0]["has_secret"]
    assert data["items"][0]["description"] == example()["items"][0]["description"]
    assert data["orgs"] == example()["orgs"]
    assert data["accounts"] == example()["accounts"]
    assert "secret" not in data["presets"]["mcp"]


def test_closed_network_dashboard_exposes_allowed_urls_but_no_routing_or_secret_files():
    address = "https://records.internal:8443/v1/search?lang=ko&limit=10"
    settings = dict(example(), allow_public=False, routes=[address], presets={"get":{"kind":"get"}})
    settings["items"][0].update(endpoint=address, managed=True, internal=True, blocked=False,
                                ip="10.0.0.8", secret_file="synthetic-token-path", ca_file="synthetic-ca-path")
    settings["items"].append(dict(managed=False, internal=False, blocked=True))
    page = dashboard("3"*32, settings)
    data = json.loads(unescape(re.search(r'data-initial="(.*?)"', page)[1]))
    assert data["allow_public"] is False and data["routes"] == [address]
    assert set(data["presets"]) == {"get"}
    assert data["items"][0]["managed"] and data["items"][0]["internal"] and data["items"][1]["blocked"]
    for private in ("10.0.0.8", "synthetic-token-path", "synthetic-ca-path", "raw-secret", "private-file"):
        assert private not in page
    for label in ("폐쇄망", "허용된 내부 주소", "서버 설정 파일", "연결 차단"):
        assert label in page


def test_static_csp_covers_exact_assets_and_only_same_origin_connections():
    page = dashboard("1"*32, example())
    for tag in ("style","script"):
        code = re.search(f"<{tag}>(.*?)</{tag}>", page, re.DOTALL)[1]
        digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode("ascii")
        assert f"{tag}-src 'sha256-{digest}'" in CSP
    for part in ("default-src 'none'", "frame-ancestors 'none'", "form-action 'none'", "connect-src 'self'"):
        assert part in CSP
    for unsafe in ("unsafe-inline","unsafe-eval","https:"):
        assert unsafe not in CSP
    assert 'type="password"' in page
    for unsafe in ("innerHTML","outerHTML","localStorage","sessionStorage","document.write"):
        assert unsafe not in page


def test_no_saved_items_still_offers_registration_and_test():
    page = dashboard("2"*32, dict(example(), items=[]))
    for label in ("새 커넥터 등록", "세계은행 지표 API", "Microsoft Learn MCP", "연결 주소", "인증 방식",
                  "검색 도구", "원문 조회 도구", "허용 모델", "이용 대상", "사용자·기관 선택",
                  "연결 시험", "활성화", "중지", "삭제", "수정"):
        assert label in page


def test_operation_editor_limits_metadata_and_does_not_embed_probes_or_credentials():
    payload = example()
    item = payload["items"][0]
    attack = "</script><img onerror='x'>"
    param = {"name":"agency", "label":attack, "type":"string", "in":"query", "choices":["A","B"],
             "default":"A", "required":True, "secret":"private-fixture"}
    item.update(read_only=True, operations={
        "search":dict(method="GET", name="search", endpoint="https://docs.internal/search",
                      inputs=[param], fields={"list":"data.rows","title":"name","cursor":"next","auth":"private-fixture"},
                      attributes=[dict(label=attack,path="value.0",secret="private-fixture")],
                      sample="private-fixture", paths=["private-fixture"]),
        "read":dict(method="GET", name="read", endpoint="https://docs.internal/{doc}",
                    inputs=[], id_input="doc", fields={"body":"detail.text"}, _secret="private-fixture"),
        "unexpected":{"secret":"private-fixture"}
    })
    payload["result"] = {"sample":"private-fixture", "read_sample":"private-fixture"}
    page = dashboard("d"*32,payload)
    assert "private-fixture" not in page and attack not in page
    assert page.count("<script>")==1 and page.count("</script>")==1
    item = json.loads(unescape(re.search(r'data-initial="(.*?)"', page)[1]))["items"][0]
    assert item["read_only"] and set(item["operations"])=={"search","read"}
    search, read = item["operations"]["search"],item["operations"]["read"]
    assert search["fields"]=={"list":"data.rows","title":"name","cursor":"next"}
    assert search["attributes"] == [dict(label=attack,path="value.0")]
    assert "sample" not in search and "paths" not in search
    assert search["inputs"]==[{k:v for k,v in param.items() if k!="secret"}]
    assert read["id_input"]=="doc" and read["fields"]["body"]=="detail.text"


def test_discovery_and_trial_use_same_origin_and_read_only_review():
    page = dashboard("2"*32, dict(example(), items=[]))
    for field in ("specFile","discover","operation-search","operation-read","readOnly","conditions","samples"):
        assert f'id="{field}"' in page
    for label in ("명세 불러오기","도구 불러오기","입력 항목","자료형","필수 입력","기본값","반환 구조","목록 경로",
                  "원본 응답","서버 설정용 JSON 보기","읽기 전용 작업"):
        assert label in page
    assert page.count("fetch(")==1 and "fetch('/work/ops/connectors'" in page
    assert 'accept=".json,.yaml,.yml"' in page


@contextmanager
def screen(serve):
    """Chrome with synthetic responses only. CHROME_BIN can point to an installed browser."""
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        chrome = os.getenv("CHROME_BIN") or p.chromium.executable_path
        if not Path(chrome).is_file():
            pytest.skip("requires Chrome or CHROME_BIN")
        browser = p.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        page.goto("https://admin.test/work/ops/connectors")
        try:
            yield page
        finally:
            browser.close()


def test_openapi_source_change_never_pairs_new_credentials_with_old_operation():
    spec = "https://second.test/openapi.json"
    target = "https://second.test/search"

    def operation(address):
        return dict(name="lookup", method="GET", endpoint=address, inputs=[], fields={})

    original = "https://first.test/search"
    saved = dict(id="abc", revision=1, kind="openapi", name="기록 검색", endpoint=original,
                 auth="bearer", has_secret=True, audience="all", models=["luna"], read_only=True,
                 operations={"search":operation(original)})
    data = dict(example(), items=[saved], allow_public=False, routes=[original, spec, target])
    requests = []

    def serve(route):
        if route.request.url != "https://admin.test/work/ops/connectors":
            return route.abort()
        if route.request.method == "GET":
            return route.fulfill(body=dashboard("1"*32, data), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy":CSP})
        body = route.request.post_data_json
        requests.append(body)
        if body["action"] == "discover":
            return route.fulfill(json={"operations":[dict(operation(target),paths=[
                dict(type="array",path="rows"), dict(type="array",path="rows.schools"),
                dict(type="string",path="rows.schools.name",label="학교명")])]})
        return route.fulfill(json=dict(data, items=[dict(body["config"], has_secret=True)]))

    with screen(serve) as page:
        page.click("#modify")
        page.fill("#secret", "first-test-value")
        page.select_option("#route", spec)
        assert not page.input_value("#secret") and not page.is_checked("#readOnly")
        assert not page.locator("#search-endpoint").count()
        page.fill("#secret", "second-test-value")
        page.check("#readOnly")
        page.click("#editor button[type=submit]")
        assert not requests
        page.click("#discover")
        page.select_option("#operation-search", "0")
        page.select_option("#search-list-picker", "rows")
        assert "schools.0.name" in page.text_content("#search-candidates")
        page.check("#readOnly")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        discovery, save = requests
        assert discovery["endpoint"] == spec and save["config"]["endpoint"] == target
        assert discovery["secret"] == save["secret"] == "second-test-value"
        assert "second-test-value" not in page.text_content("#exportSettings")

        page.click("#modify")
        assert "학교명" in page.text_content("#search-candidates")
        assert "학교명" not in page.text_content("#exportSettings")
        page.fill("#secret", "different-test-value")
        page.set_input_files("#specFile", dict(name="spec.yaml", mimeType="text/yaml", buffer=b"openapi: 3.0.1"))
        assert not page.input_value("#secret") and not page.locator("#search-endpoint").count()
        page.fill("#secret", "file-test-value")
        page.click("#discover")
        page.select_option("#operation-search", "0")
        assert requests[-1]["auth"] == "none" and "secret" not in requests[-1]
        page.click("#clearSpec")
        assert not page.input_value("#secret") and not page.locator("#search-endpoint").count()


def test_admin_maps_nested_sample_into_ordered_fields_and_exports_without_trial_data():
    endpoint = "https://stats.test/observations"
    arg = {"name":"period", "label":"기간", "type":"string", "in":"query", "required":True}
    op = dict(name="stats", method="GET", endpoint=endpoint, inputs=[arg], fields={"body":"value"})
    saved = dict(id="abc", revision=1, kind="openapi", name="기관 통계", endpoint=endpoint,
                 auth="none", audience="all", models=["luna"], read_only=True,
                 operations={"search":op, "read":dict(op, id_input="period")})
    data = dict(example(), items=[saved], allow_public=False, routes=[endpoint])
    sample = [{"publisher":"가상청"}, [{"indicator":{"name":"교육"}, "period":"2025", "values":[42, 0]}]]
    requests = []

    def serve(route):
        if route.request.url != "https://admin.test/work/ops/connectors":
            return route.abort()
        if route.request.method == "GET":
            return route.fulfill(body=dashboard("1"*32, data), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy":CSP})
        body = route.request.post_data_json
        requests.append(body)
        if body["action"] == "test":
            first = len(requests)==1
            saved.update(tested=not first, error="필드 경로를 확인하세요." if first else "")
            result = dict(id=saved["id"], sample=sample)
            if not first:
                result["records"] = [dict(title="2025", body="지표 | 교육\\n값 | 42", version="2026-A",
                                          updated=1767225600, url="https://stats.test/42")]
            return route.fulfill(json=dict(data, result=result))
        saved.update(body["config"], revision=2, error="")
        return route.fulfill(json=dict(data, result={"id":saved["id"]}))

    with screen(serve) as page:
        page.set_viewport_size(dict(width=390,height=840))
        page.fill('#tester [data-name="period"]', "2024:2025")
        page.click("#tester button[type=submit]")
        page.click("#edit-sample-search")
        page.select_option("#search-list-picker", "1")
        page.fill("#search-filter", "교육")
        candidates = page.locator("#search-candidates")
        assert candidates.locator("button").count()==1
        candidates.locator("button").click()
        assert candidates.locator("button").is_disabled()
        page.fill("#search-filter", "")
        attributes = page.locator("#search-attributes .attribute")
        attributes.first.locator("[data-key=label]").fill("지표")
        candidates.locator('[data-path="@.0.publisher"] button').click()
        attributes.last.locator("[data-key=label]").fill("기관")
        attributes.last.locator(".up").click()
        candidates.locator('[data-path="values.1"] button').click()
        assert "0" in page.text_content("#search-preview")
        attributes.last.locator(".delete").click()
        for target,path in (("body","values.0"), ("id","period"), ("title","period")):
            page.select_option("#search-destination",target)
            candidates.locator(f'[data-path="{path}"] button').click()
            assert page.input_value("#search-"+target)==path
        preview = page.text_content("#search-preview")
        assert preview.index("가상청") < preview.index("교육") and "42" in preview
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#search-copy-to-read")
        assert page.input_value("#read-body")=="values.0"
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        ops = requests[-1]["config"]["operations"]
        assert ops["search"]["attributes"]==ops["read"]["attributes"]==[
            dict(label="기관",path="@.0.publisher"), dict(label="지표",path="indicator.name")]
        assert "교육" not in json.dumps(ops, ensure_ascii=False)
        exported = json.loads(page.text_content("#exportSettings pre"))
        assert exported["operations"]==ops
        assert page.input_value('#tester [data-name="period"]')=="2024:2025"
        page.click("#tester button[type=submit]")
        page.wait_for_selector("#records details")
        for value in ("지표 | 교육", "값 | 42", "2026-A", "https://stats.test/42"):
            assert value in page.text_content("#records")


def test_internal_web_app_editor_keeps_test_secrets_separate_and_limits_probes():
    base = "https://desk.internal:8443"
    member = "a"*32
    source = dict(id="source", name="자료원", revision=1, kind="get", endpoint=base+"/search",
                  auth="none", audience="all", models=["luna"])
    managed = dict(id="file-only", revision=0, managed=True, enabled=True, tested=False, error="",
                   config=dict(name="기존 웹앱",url=base+"/other"))
    options = dict(accounts={member:"동료"}, orgs=["가상 기관"], server_hosts=["desk.internal:8443"])
    items, requests = [managed], []

    def serve(route):
        if route.request.url != "https://admin.test/work/ops/connectors":
            return route.abort()
        if route.request.method == "GET":
            return route.fulfill(body=dashboard("1"*32, dict(example(),items=[source])),
                                 content_type="text/html; charset=utf-8", headers={"Content-Security-Policy":CSP})
        body = route.request.post_data_json
        requests.append(body)
        if body["action"] == "web.save":
            items[1:] = [dict(id="new", revision=body.get("revision",0)+1, managed=False,
                              enabled=False, tested=False, error="", config=body["config"])]
        if body["action"] == "web.test":
            items[1].update(revision=2, tested=True)
        return route.fulfill(json=dict(items=items, options=options, result=dict(id=items[-1]["id"])))

    with screen(serve) as page:
        page.set_viewport_size(dict(width=390,height=840))
        page.click("#web-tab")
        page.wait_for_selector("#web-managed")
        assert not page.is_visible("#web-modify") and not page.is_visible("#web-test")
        page.click("#web-new")
        page.fill("#web-name","내부 접수")
        page.fill("#web-url",base+"/desk")
        page.fill("#web-ip","10.99.0.10")
        page.select_option("#web-trust","server")
        page.select_option("#web-login","cookie")
        page.select_option("#web-encoding","form")
        page.fill("#web-login-path","/login")
        page.fill("#web-cookie-name","session_id")
        page.fill("#web-assets","/app.js\n/style.css")
        for index, (method,label,path) in enumerate([("GET","조회","/list"), ("POST","저장","/write")]):
            page.click("#web-add-api")
            row = page.locator("#web-apis .web-api").nth(index)
            row.locator("[data-key=method]").select_option(method)
            row.locator("[data-key=label]").fill(label)
            row.locator("[data-key=endpoint]").fill(path)
            if not index:
                row.locator("[data-key=query]").fill("q, year")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#web-save")
        assert "기관을 선택" in page.text_content("#notice")
        page.check("#web-users input")
        page.fill("#web-assets","https://other.internal/app.js")
        page.click("#web-save")
        assert len(requests)==1 and "같은 HTTPS" in page.text_content("#notice")
        page.fill("#web-assets","/app.js\n/style.css")
        page.click("#web-save")
        page.wait_for_selector("#web-tester")
        assert page.is_disabled("#web-enable")
        saved = requests[-1]["config"]
        assert saved["assets"] == [base+"/app.js", base+"/style.css"] and saved["users"] == [member]
        assert saved["login"]["endpoint"] == base+"/login" and saved["login"]["cookie_name"] == "session_id"
        assert saved["apis"][0]["query"] == ["q","year"] and saved["apis"][1]["method"] == "POST"
        assert page.locator("#web-probe option").count()==2
        page.fill("#web-username","fixture")
        page.fill("#web-password","trial-only")
        page.select_option("#web-probe",base+"/list")
        page.fill("#web-query [data-key=q]","a & b")
        page.click("#web-test")
        page.wait_for_selector("#web-enable:enabled")
        assert requests[-1] == dict(action="web.test",id="new",revision=1,
            credentials=dict(username="fixture",password="trial-only"),probe_url=base+"/list?q=a+%26+b")
        assert not page.input_value("#web-password") and not page.input_value("#web-username")
        page.click("#web-modify")
        assert page.input_value("#web-assets")=="/app.js\n/style.css"
        page.select_option("#web-login","none")
        page.select_option("#web-audience","all")
        page.locator("#web-apis .delete").first.click()
        page.locator("#web-apis .delete").first.click()
        page.fill("#web-assets","")
        page.click("#web-save")
        page.wait_for_selector("#web-test")
        saved = requests[-1]
        assert saved["revision"] == 2 and saved["id"] == "new" and "trial-only" not in str(saved)
        assert not saved["config"]["apis"] and not saved["config"].keys() & {"login", "users", "orgs"}
        assert not page.is_visible("#web-username")
        page.click("#source-tab")
        assert page.is_visible("#modify") and page.text_content("#title")=="자료원"


def test_retest_error_keeps_active_web_app_status():
    app = dict(id="running", revision=4, managed=False, enabled=True, tested=True, error="",
               config=dict(name="업무 대장", url="https://desk.internal/app"))
    options = dict(accounts={}, orgs=[], server_hosts=[])

    def serve(route):
        if route.request.url != "https://admin.test/work/ops/connectors":
            return route.abort()
        if route.request.method == "GET":
            initial = dict(example(), items=[], allow_public=False, presets={"get": dict(kind="get")})
            return route.fulfill(body=dashboard("1"*32, initial), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy": CSP})
        if route.request.post_data_json["action"] == "web.test":
            app.update(revision=app["revision"]+1, error="" if app["error"] else "GET 조회에 실패했습니다.")
        return route.fulfill(json=dict(items=[app], options=options, result=dict(id=app["id"])))

    with screen(serve) as page:
        page.click("#web-tab")
        page.click("#web-test")
        page.wait_for_selector("#web-status :text('활성 · 최근 시험 실패')")
        assert "활성 상태를 유지" in page.text_content("#web-error")
        assert "활성 · 최근 시험 실패" in page.text_content("#web-list")
        assert page.is_visible("#web-pause") and not page.is_visible("#web-enable")
        page.click("#web-test")
        page.wait_for_selector("#web-status :text-is('활성')")
        assert not page.text_content("#web-error")
