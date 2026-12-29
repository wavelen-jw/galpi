"""Built-in internet sources in the real member and operator routes. No public traffic."""
import json
import socket

import httpx
import pytest

from galpi import connector_datagokr as portal
from galpi.connector_network import NetworkPolicy
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import PAGE, get_api, post, save
from tests.galpi.test_connector_config import restart
from tests.galpi.test_connector_dashboard import screen
from tests.galpi.test_connector_datagokr import FORM, QUERY, card
from tests.galpi.test_connector_use import user
from tests.galpi.test_tool_market import account, market, find
from tests.galpi.test_website import site


@pytest.fixture
def admin(browsers, monkeypatch):
    client = browsers()
    register(client)
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(client))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: pytest.fail("unexpected DNS"))
    return client


def test_default_member_market_and_pause_are_durable(admin, browsers):
    member = browsers()
    register(member, SECOND)
    state = post(admin, "list")
    assert state["internet_defaults"] and not state["allow_public"]
    rows = {c["template"]: c for c in state["items"]}
    assert set(rows) == {"law", "law-cases", "law-interpretations", "public-data", "kosis-search", "kosis-data"}
    assert all(c["builtin"] and c["enabled"] and not c["tested"] and not c["checked_at"]
               and not c["has_secret"] and c["auth"] == "none" for c in rows.values())
    keys = {c["id"] for c in rows.values()}
    for model in ("luna", "solar"):
        assert {c["id"] for c in user(member, "list", model=model)["items"]} == keys
        for tab in ("전체", "내 도구"):
            cards = market(member, view=dict(type="connector", tab=tab), model=model)["items"]
            assert len(cards) == 3
            assert {c["sourceGroup"]: c["name"] for c in cards} == {
                "law": "국가법령정보", "data": "공공데이터", "kosis": "국가통계"}
            assert {f["id"] for c in cards for f in c["features"]} == keys
            assert all(c["automatic"] and c["id"] == c["features"][0]["id"] for c in cards)
            assert all(c["author"] == "행정안전부 정준우" for c in cards)
            assert all(c["builtin"] and c["installed"] and c["published"] and c["example"]
                       and c["available"] and c["authLabel"] == "별도 인증 없음" for c in cards)
    restart(admin)
    assert post(admin, "list")["items"] == state["items"]
    a, b = rows["law"], rows["law-cases"]
    post(admin, "delete", a, status=403)
    save(admin, a, status=403)
    market(admin, "stop", find(admin, b["id"], ops=True), ops=True)
    post(admin, "pause", a)
    restart(admin)
    assert not find(member, a["id"]) and not find(member, b["id"])
    remaining = rows["law-interpretations"]
    assert find(member, remaining["id"])["features"] == [dict(id=remaining["id"], name=remaining["name"])]
    assert "detail" not in market(member, view=dict(detail="connector/" + b["id"]))
    assert {c["id"] for c in user(member, "list")["items"]} == keys - {a["id"]}
    paused = next(c for c in post(admin, "list")["items"] if c["id"] == a["id"])
    post(admin, "enable", paused)
    assert find(member, a["id"])["available"] and not find(member, b["id"])
    user(member, "search", a, values=dict(query="법령"), status=409)


def test_default_only_allows_reviewed_operations_and_retries_on_demand(admin, browsers, monkeypatch):
    other = browsers()
    register(other, SECOND)
    public = next(c for c in post(admin, "list")["items"] if c["template"] == "public-data")
    for endpoint in (portal.ENDPOINT, "https://example.org/catalog"):
        save(admin, get_api(endpoint=endpoint), status=400)
        post(admin, "discover", kind="mcp", endpoint=endpoint, status=400)
    with pytest.raises(ValueError, match="invalid_endpoint"):
        admin.web.connectors.network.endpoint(portal.ENDPOINT + "/arbitrary")
    calls = []

    def transport(self, address):
        calls.append(address)
        if len(calls) == 1:
            raise socket.gaierror("unavailable")
        return httpx.MockTransport(lambda req: httpx.Response(200, text=FORM+card("/data/123/fileData.do")))

    monkeypatch.setattr(NetworkPolicy, "transport", transport)
    restart(admin)
    assert len(user(admin, "list")["items"]) == 6 and not calls
    user(admin, "search", public, values=dict(query=QUERY), status=503)
    result, = user(admin, "search", public, values=dict(query=QUERY))["records"]
    user(other, "read", public, token=result["token"], status=409)
    assert calls == [portal.ENDPOINT, portal.ENDPOINT]
    post(admin, "pause", public)
    assert user(admin, "list", tokens=[result["token"]])["valid"] == []


def test_explicit_policies_and_closed_modes_hide_defaults(admin, tmp_path, monkeypatch):
    original = post(admin, "list")["items"]
    entry = original[0]
    path = tmp_path/"policy.json"
    for flag, value in (("GALPI_CONNECTORS_MODE", "closed"), ("GALPI_AUTH_MODE", "institution"),
                        ("GALPI_CONNECTORS_FILE", {}), ("GALPI_CONNECTORS_FILE", {"allow_public": False}),
                        ("GALPI_CONNECTORS_FILE", {"allow_public": True, "connectors": []})):
        if isinstance(value, dict):
            path.write_text(json.dumps(value))
            path.chmod(0o600)
            value = str(path)
        monkeypatch.setenv(flag, value)
        restart(admin)
        assert not post(admin, "list")["items"] and not user(admin, "list")["items"]
        assert not find(admin, entry["id"], ops=True) and not find(admin, entry["id"])
        post(admin, "test", entry, status=403)
        user(admin, "search", entry, status=403)
        monkeypatch.delenv(flag)
    path.write_text('{"allow_public":true}')
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(path))
    restart(admin)
    assert post(admin, "list")["items"] == original


def test_default_admin_browser_shows_trials_and_guide_without_setup(admin):
    def serve(route):
        if route.request.url != "https://admin.test"+PAGE:
            return route.abort()
        if route.request.method == "GET":
            response = admin.get(PAGE)
            return route.fulfill(body=response.text, content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy": response.headers["content-security-policy"]})
        response = admin.post(PAGE, json=route.request.post_data_json)
        assert response.status_code == 200
        return route.fulfill(json=response.json())

    with screen(serve) as page:
        assert page.locator("#list .connection").count() == 6 and page.is_visible("#builtin")
        assert page.is_hidden("#modify") and page.is_hidden("#delete")
        page.click("#pause")
        page.wait_for_selector("#enable:enabled")
        page.click("#enable")
        page.wait_for_selector("#pause:enabled")
        page.click("#new")
        assert page.is_visible("#guideMode") and page.is_hidden("#save") and page.is_hidden("#discover")
        page.select_option("#template", "law-cases")
        assert "부당해고" in page.text_content("#guideFields")
        assert json.loads(page.text_content("#configExample pre"))["allow_public"]
