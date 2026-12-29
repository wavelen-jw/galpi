"""Signed-in operator routes, disposable PostgreSQL and synthetic remote services."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event

import httpx
import pytest

from galpi.connector_dashboard import CSP
from galpi.connectors import BANK, LEARN, Registry
from tests.galpi.test_accounts import EMAIL, SECOND, assert_not_stored, browsers, register
from tests.galpi.test_website import site

PAGE = "/work/ops/connectors"
FIRST = "synthetic-bearer-fixture"
NEXT = "synthetic-header-fixture"


@pytest.fixture
def operator(browsers, monkeypatch, tmp_path):
    c = browsers()
    register(c)
    monkeypatch.setenv("GALPI_OPS_ADMINS", c.headers["X-Galpi-Workspace"])
    # Only the mock public-connector scenarios opt in. The site was built before this fixture.
    policy = tmp_path/"public-connectors.json"
    policy.write_text('{"allow_public":true,"connectors":[]}')
    policy.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(policy))
    c.web.connectors = Registry(c.web)
    c.web.connectors.transport = lambda address: pytest.fail("unexpected connection")
    return c


def post(c, action, item=None, *, status=200, **data):
    if item:
        data.update(id=item["id"], revision=item["revision"])
    response = c.post(PAGE, json=dict(action=action, **data))
    assert response.status_code == status
    assert "no-store" in response.headers["cache-control"]
    assert all(s not in response.text for s in (FIRST, NEXT, '"_secret"', "private-payload", EMAIL, SECOND))
    return response.json()


def save(c, config, secret="", status=200):
    payload = post(c, "save", config=config, secret=secret, status=status)
    if status != 200:
        assert payload["error"]
        return
    saved = next(row for row in payload["items"] if row["id"] == payload["result"]["id"])
    assert not saved["enabled"] and not saved["tested"] and not saved["error"]
    return saved


def get_api(**kw):
    return dict(dict(name="합성 자료", kind="get", endpoint="https://example.org/source",
                     audience="all", models=["luna"], auth="none"), **kw)


def response_bank():
    return httpx.Response(200, json=[
        dict(lastupdated="2026-01-01", total=1),
        [dict(date="2023", countryiso3code="KOR", country=dict(value="Korea, Rep."),
              indicator=dict(id="SP.POP.TOTL", value="Population, total"), value=12345)],
    ])


def test_operator_only_no_forged_headers_or_cross_site_mutations(operator, browsers, monkeypatch):
    c, member = operator, browsers()
    assert member.get(PAGE).status_code == 403
    register(member, SECOND)
    assert member.get(PAGE).status_code == 403
    assert member.post(PAGE, json={"action":"list"}).status_code == 403
    for client, uid in ((c, member.headers["X-Galpi-Workspace"]), (member, c.headers["X-Galpi-Workspace"])):
        r = client.post(PAGE, json=dict(action="save", config=get_api()), headers={"X-Galpi-Workspace":uid})
        assert r.status_code == 403
    assert c.post(PAGE, json={"action":"list"}, headers={"Origin":"https://other.example.org"}).status_code == 403
    assert c.post(PAGE, content="not-json", headers={"Content-Type":"text/plain"}).status_code == 415
    assert c.post(PAGE, json=[]).status_code == 400
    assert c.post(PAGE, json={"action":"save", "padding":"x"*512_000}).status_code == 413
    assert PAGE in c.get("/work/ops").text
    page = c.get(PAGE)
    assert page.status_code == 200 and page.headers["content-security-policy"] == CSP
    assert "no-store" in page.headers["cache-control"]
    assert all(value not in page.text for value in (BANK, LEARN, EMAIL, SECOND))
    assert post(c, "list")["items"] == []
    monkeypatch.delenv("GALPI_OPS_ADMINS")
    assert c.get(PAGE).status_code == c.post(PAGE, json={"action":"list"}).status_code == 403


def test_legacy_public_source_lifecycle_audience_and_revision(operator, browsers):
    c, colleague = operator, browsers()
    register(colleague, SECOND)
    other = colleague.headers["X-Galpi-Workspace"]
    c.web.connectors.organizations[other] = "가상기관"
    listing = post(c, "list")
    assert listing["orgs"] == ["가상기관"] and set(listing["accounts"]) == {other, c.headers["X-Galpi-Workspace"]}
    assert set(listing["presets"]) == {"openapi", "get", "json", "mcp"}
    bank = get_api(kind="worldbank", endpoint=BANK)
    item = save(c, dict(bank, audience="selected", orgs=["가상기관"], users=[other],
                        models=["solar"], enabled=True, tested=True))
    assert item["orgs"] == ["가상기관"] and item["users"] == [other] and item["models"] == ["solar"]
    post(c, "enable", item, status=400)
    post(c, "test", item, query="x"*501, status=400)
    calls = []

    def remote(request):
        calls.append(request)
        return response_bank()

    c.web.connectors.transport = lambda address: httpx.MockTransport(remote)
    result = post(c, "test", item, query="2023")
    assert len(calls) == 1 and str(calls[0].url) == BANK + "&date=2023"
    assert calls[0].method == "GET" and not calls[0].headers.get("Authorization")
    tested, = result["items"]
    assert tested["tested"] and tested["checked_at"] and not tested["enabled"]
    record, = result["result"]["records"]
    assert "12,345" in record["body"] and record["url"].startswith(BANK) and "locator" not in record
    active, = post(c, "enable", tested)["items"]
    assert active["enabled"] and active["revision"] > tested["revision"]
    post(c, "delete", tested, status=409)
    post(c, "test", tested, status=409)
    save(c, dict(tested, name="다른 탭"), status=409)
    paused, = post(c, "pause", active)["items"]
    assert not paused["enabled"] and paused["revision"] > active["revision"]
    changed = save(c, dict(paused, name="새 이름", models=["luna"], users=[], audience="all", orgs=[]))
    assert changed["id"] == item["id"] and changed["revision"] > paused["revision"]
    post(c, "enable", changed, status=400)
    assert post(c, "delete", changed)["items"] == []
    assert len(calls) == 1


def test_invalid_configurations_cannot_create_or_start_connections(operator):
    c = operator
    for overrides in (
        dict(models=[]), dict(models=["missing"]), dict(models="solar"), dict(audience="external"),
        dict(audience="selected"), dict(audience="selected", users=["f"*32]),
        dict(audience="selected", orgs=["없는 기관"]), dict(endpoint="http://example.org"),
        dict(endpoint="https://example.org/?api_key="+FIRST), dict(endpoint="https://127.0.0.1"),
        dict(kind="learn"), dict(kind="worldbank"), dict(kind="mcp", search_tool=""),
        dict(kind="mcp", search_tool="invalid tool"), dict(auth="header",header="Cookie"),
        dict(auth="header",header="Authorization"), dict(auth="bearer"), dict(auth="unknown"),
    ):
        save(c, get_api(**overrides), status=400)
    save(c, get_api(auth="bearer"), "test\r\nvalue", status=400)
    assert post(c,"list")["items"] == []


def test_private_credentials_preserve_rotate_sanitize_and_retire(operator):
    c = operator
    item = save(c, get_api(auth="bearer"), FIRST)
    folder = c.web.work.state.store.objects / "connector-secrets"
    file, = folder.iterdir()
    assert not folder.stat().st_mode & 0o077 and not file.stat().st_mode & 0o077
    assert item["has_secret"] and file.read_text() == FIRST
    assert file.name not in str(item)
    page = c.get(PAGE)
    assert FIRST not in page.text and file.name not in page.text
    calls = []

    def remote(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(401, text=FIRST+"private-payload")
        if len(calls) == 2:
            return httpx.Response(200, json={"body":NEXT})
        return httpx.Response(200, json={"title":"합성 자료", "body":"정상 응답"})

    c.web.connectors.transport = lambda address: httpx.MockTransport(remote)
    edited = save(c, dict(item, name="수정"))
    assert list(folder.iterdir()) == [file] and file.read_text() == FIRST
    failure, = post(c, "test", edited, query="")["items"]
    assert calls[0].headers["Authorization"] == "Bearer "+FIRST and "401" in failure["error"]
    assert not failure["tested"]
    post(c, "enable", failure, status=400)
    for override in (dict(endpoint="https://example.org/other"), dict(auth="header", header="X-API-Key"),
                     dict(kind="json")):
        save(c, dict(failure, **override), status=400)
    rotated = save(c, dict(failure, auth="header", header="X-API-Key"), NEXT)
    assert not file.exists()
    replacement, = folder.iterdir()
    assert replacement.read_text() == NEXT
    offline = replacement.rename(folder / "offline")
    missing = post(c, "test", rotated, query="")
    assert not missing["items"][0]["tested"] and "인증정보" in missing["items"][0]["error"]
    assert len(calls) == 1
    offline.rename(replacement)
    echo = post(c, "test", rotated, query="")
    assert calls[1].headers["X-API-Key"] == NEXT and not calls[1].headers.get("Authorization")
    assert not echo["items"][0]["tested"] and not echo["result"]["records"]
    success = post(c, "test", echo["items"][0], query="")
    assert success["items"][0]["tested"]
    assert success["result"]["records"][0]["body"] == "정상 응답"
    with c.web.db() as db:
        assert_not_stored(db, FIRST, NEXT, "private-payload")
        assert not db.execute("SELECT 1 FROM galpi_connector_results").fetchone()
    assert all(value not in str(c.web.ops.q.queue) for value in (FIRST, NEXT, "private-payload"))
    post(c, "delete", success["items"][0])
    assert not list(folder.iterdir())


def test_mcp_tools_are_configurable_and_bound_to_saved_revision(operator):
    c = operator
    config = dict(post(c,"list")["presets"]["mcp"], endpoint="https://example.org/mcp",
                  name="공개 문서",search_tool="public_search",read_tool="public_read",
                  search_param="phrase", read_param="id")
    item = save(c, config)
    methods = []

    def remote(request):
        rpc = json.loads(request.content)
        methods.append(rpc)
        if rpc["method"] == "notifications/initialized":
            return httpx.Response(202)
        if rpc["method"] == "initialize":
            result = dict(protocolVersion="2025-03-26", capabilities={})
        else:
            result = {"content":[{"type":"text","text":"공개 자료"}]}
        return httpx.Response(200,json=dict(jsonrpc="2.0",id=rpc["id"],result=result))

    c.web.connectors.transport = lambda address: httpx.MockTransport(remote)
    test = post(c, "test", item, query="합성 검색어", search_tool="other", endpoint="https://example.org/other")
    assert test["items"][0]["tested"]
    assert test["result"]["records"][0]["body"] == "공개 자료"
    assert [m["method"] for m in methods] == ["initialize","notifications/initialized","tools/call"]
    assert methods[2]["params"] == dict(name="public_search", arguments={"phrase":"합성 검색어"})


def test_edited_or_revoked_during_test_does_not_return_results(operator, monkeypatch):
    c = operator
    item = save(c, get_api())
    started, release = Event(), Event()

    def remote(request):
        started.set()
        assert release.wait(10)
        return httpx.Response(200,json=dict(body="private-payload"))

    c.web.connectors.transport = lambda address: httpx.MockTransport(remote)
    with ThreadPoolExecutor(1) as pool:
        blocked = pool.submit(post, c, "test", item, status=409)
        try:
            assert started.wait(10)
            newer = save(c, dict(item,name="새 설정"))
        finally:
            release.set()
        blocked.result()
    assert not post(c, "list")["items"][0]["tested"]

    def revoke(request):
        monkeypatch.delenv("GALPI_OPS_ADMINS")
        return httpx.Response(200,json=dict(body="private-payload"))

    c.web.connectors.transport = lambda address: httpx.MockTransport(revoke)
    response = c.post(PAGE,json=dict(action="test",id=newer["id"],revision=newer["revision"]))
    assert response.status_code == 403 and "private-payload" not in response.text
