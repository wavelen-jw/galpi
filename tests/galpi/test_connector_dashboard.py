"""Rendering tests for the server-only connector administration page."""
import base64
import hashlib
from html import unescape
import json
import re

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
