"""Rendering tests for the server-only connector administration page."""
import base64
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
                      inputs=[param], fields={"list":"data.rows","title":"name","auth":"private-fixture"},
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
    assert search["fields"]=={"list":"data.rows","title":"name"}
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


def test_openapi_source_change_never_pairs_new_credentials_with_old_operation():
    """Chrome with synthetic responses only. CHROME_BIN can point to an installed browser."""
    playwright = pytest.importorskip("playwright.sync_api")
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
            return route.fulfill(json={"operations":[operation(target)]})
        return route.fulfill(json=dict(data, items=[dict(body["config"], has_secret=True)]))

    with playwright.sync_playwright() as p:
        chrome = os.getenv("CHROME_BIN") or p.chromium.executable_path
        if not Path(chrome).is_file():
            pytest.skip("requires Chrome or CHROME_BIN")
        browser = p.chromium.launch(executable_path=chrome)
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.route("**/*", serve)
        page.goto("https://admin.test/work/ops/connectors")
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
        page.check("#readOnly")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        discovery, save = requests
        assert discovery["endpoint"] == spec and save["config"]["endpoint"] == target
        assert discovery["secret"] == save["secret"] == "second-test-value"
        assert "second-test-value" not in page.text_content("#exportSettings")

        page.click("#modify")
        page.fill("#secret", "different-test-value")
        page.set_input_files("#specFile", dict(name="spec.yaml", mimeType="text/yaml", buffer=b"openapi: 3.0.1"))
        assert not page.input_value("#secret") and not page.locator("#search-endpoint").count()
        page.fill("#secret", "file-test-value")
        page.click("#discover")
        page.select_option("#operation-search", "0")
        assert requests[-1]["auth"] == "none" and "secret" not in requests[-1]
        page.click("#clearSpec")
        assert not page.input_value("#secret") and not page.locator("#search-endpoint").count()
        browser.close()
