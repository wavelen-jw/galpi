"""Operator-only private web apps. Test with disposable PostgreSQL and synthetic HTTPS replies."""
from concurrent.futures import ThreadPoolExecutor
import json
import ssl
from threading import Event

import httpx
import pytest

from galpi import plugin_admin
from galpi.connectors import Registry
from tests.galpi.test_accounts import SECOND, assert_not_stored, browsers, register
from tests.galpi.test_connector_admin import PAGE, post
from tests.galpi.test_pg_backup import restored_store
from tests.galpi.test_plugin_authenticated import api, form
from tests.galpi.test_plugin_bridge import command
from tests.galpi.test_plugin_service import (
    APP, APP_CONFIG, HOST, IP, LOGIN, PERSON, READ, ROUTES, SCRIPT, TOKEN, WRITE, fake,
)
from tests.galpi.test_website import site

CONFIG = dict(APP_CONFIG, ip=IP, trust="system")
PROBE = READ + "?q=private-payload"


@pytest.fixture
def clients(browsers, monkeypatch):
    c, member = browsers(), browsers()
    register(c)
    register(member, SECOND)
    uid = c.headers["X-Galpi-Workspace"]
    monkeypatch.setenv("GALPI_OPS_ADMINS", uid)
    c.web.connectors.organizations[uid] = "인사부"
    return c, member


def remote(monkeypatch, gate=None):
    calls = []

    def handle(req):
        calls.append(req.url.path)
        if req.url.path == "/login":
            assert req.method == "POST" and "authorization" not in req.headers
            if json.loads(req.content) != PERSON:
                return httpx.Response(401, text="private-payload")
            return httpx.Response(200, json={"session": {"access": TOKEN}})
        assert req.method == "GET" and req.headers["authorization"] == "Bearer " + TOKEN
        if req.url.path == "/app":
            if gate:
                gate()
            return httpx.Response(200, text='<script src="/script.js"></script>',
                                  headers={"Content-Type": "text/html"})
        if req.url.path == "/script.js":
            return httpx.Response(200, text='fetch("/list")', headers={"Content-Type": "text/javascript"})
        assert req.url.path == "/list" and req.url.params["q"] == "private-payload"
        return httpx.Response(200, json={"value": "private-payload"})

    fake(monkeypatch, handle)
    return calls


def change(c, action, item=None, **kw):
    response = post(c, "web." + action, item, **kw)
    row, = response["items"]
    assert row["id"] == response["result"]["id"]
    assert not any(s in json.dumps(response) for s in [TOKEN, PERSON["password"], "private-payload"])
    return row


def check(c):
    with c.web.db() as db:
        return plugin_admin.profiles(db, c.web.connectors)


def test_scope_private_login_probe_restart_revision_and_revoke(clients, monkeypatch):
    c, member = clients
    assert member.post(PAGE, json=dict(action="web.list")).status_code == 403
    options = post(c, "web.list")["options"]
    assert options["orgs"] == ["인사부"] and len(options["accounts"]) == 2
    calls = remote(monkeypatch)
    first = change(c, "save", config=dict(CONFIG, orgs=["인사부"]))
    assert check(c) == ({}, frozenset([APP, LOGIN, SCRIPT, READ, WRITE]))
    post(c, "web.enable", first, status=400)
    for url in (LOGIN, WRITE, READ + "?unknown=x", "https://public.example.org/api"):
        post(c, "web.test", first, credentials=PERSON, probe_url=url, status=400)
    assert not calls
    bad = change(c, "test", first, credentials=dict(PERSON, password="bad"))
    assert bad["error"] and not bad["tested"] and not bad["enabled"] and calls == ["/login"]
    passed = change(c, "test", bad, credentials=PERSON, probe_url=PROBE)
    assert passed["tested"] and not passed["enabled"] and not passed["error"]
    assert calls[1:] == ["/login", "/app", "/script.js", "/list"]
    post(c, "web.enable", bad, status=409)
    active = change(c, "enable", passed)
    assert active["enabled"]
    assert not c.web.connectors.network.internal(APP)
    with c.web.db() as db:
        assert_not_stored(db, TOKEN, PERSON["password"], "private-payload")
    restarted = Registry(c.web)
    with c.web.db() as db:
        services, _ = plugin_admin.profiles(db, restarted)
    assert services[APP].revision and not services[APP].network.allow_public
    assert form(member, "preview").status_code == 403
    revision = form(c, "preview").json()["login"]["revision"]
    ticket = form(c, "preview", serviceUrl=APP, serviceRevision=revision,
                  credentials=json.dumps(PERSON)).json()
    assert api(c, ticket, PROBE).is_success
    paused = change(c, "pause", active)
    assert not check(c)[0] and APP in check(c)[1]
    assert api(c, ticket, PROBE).status_code == 403
    resumed = change(c, "enable", paused)
    count = len(calls)
    assert form(c, "preview", serviceUrl=APP, serviceRevision=revision,
                credentials=json.dumps(PERSON)).status_code == 409
    assert api(c, ticket, PROBE).status_code == 403 and len(calls) == count
    edited = change(c, "save", resumed, config=dict(CONFIG, users=[member.headers["X-Galpi-Workspace"]]))
    assert not edited["enabled"] and not edited["tested"]
    post(c, "web.enable", edited, status=400)
    assert not post(c, "web.delete", edited)["items"]
    assert check(c) == ({}, frozenset())


def test_retest_keeps_live_runs_challenges_and_drafts_until_real_pause(clients, monkeypatch):
    c, member = clients
    remote(monkeypatch)
    saved = change(c, "save", config=CONFIG)
    active = change(c, "enable", change(c, "test", saved, credentials=PERSON))
    item = form(member, "create").json()
    revision = command(member, item, "run").json()["login"]["revision"]

    def launch():
        return command(member, item, "run", serviceUrl=APP, serviceRevision=revision, credentials=PERSON)

    ticket = launch().json()
    for bad in (False, True, False, True):
        credentials = dict(PERSON, password="bad") if bad else PERSON
        current = change(c, "test", active, credentials=credentials)
        assert current["enabled"] and bool(current["error"]) is bad and "_activation" not in current
        assert current["revision"] > active["revision"]
        assert command(member, item, "check", run=ticket["run"]).json() is True
        assert api(member, ticket, PROBE).is_success
        assert launch().json()["resume"] == ticket["resume"]
        active = current

    paused = change(c, "pause", active)
    assert not paused["enabled"] and not paused["tested"]
    assert not command(member, item, "check", run=ticket["run"]).json()
    post(c, "web.enable", paused, status=400)
    change(c, "enable", change(c, "test", paused, credentials=PERSON))
    assert api(member, ticket, PROBE).status_code == 403 and launch().status_code == 409
    fresh = command(member, item, "run").json()["login"]["revision"]
    assert fresh != revision
    assert command(member, item, "run", serviceUrl=APP, serviceRevision=fresh,
                   credentials=PERSON).json()["resume"] != ticket["resume"]


def test_late_retest_cannot_clear_a_newer_error_or_revoke_a_running_app(clients, monkeypatch):
    c, member = clients
    remote(monkeypatch)
    saved = change(c, "save", config=CONFIG)
    active = change(c, "enable", change(c, "test", saved, credentials=PERSON))
    revision = form(member, "preview").json()["login"]["revision"]
    live = form(member, "preview", serviceUrl=APP, serviceRevision=revision,
                credentials=json.dumps(PERSON)).json()
    started, release = Event(), Event()

    def wait():
        started.set()
        assert release.wait(10)

    remote(monkeypatch, wait)
    with ThreadPoolExecutor(1) as pool:
        probe = pool.submit(post, c, "web.test", active, credentials=PERSON, status=409)
        try:
            assert started.wait(5)
            failed = change(c, "test", active, credentials=dict(PERSON, password="bad"))
            assert failed["error"] and failed["enabled"]
        finally:
            release.set()
        assert probe.result()["error"]
    assert post(c, "web.list")["items"] == [failed]
    assert api(member, live, PROBE).is_success


def test_private_addresses_audience_ca_and_file_ownership(clients, monkeypatch, tmp_path):
    c, _ = clients
    roots = ssl.create_default_context().get_ca_certs(binary_form=True)
    pem = ssl.DER_cert_to_PEM_cert(roots[0])
    for overrides in (dict(ip="8.8.8.8"), dict(ip="169.254.169.254"), dict(ip="127.0.0.1"),
                      dict(url="http://desk.internal/app"), dict(url="https://192.168.0.1/app"),
                      dict(assets=["https://outside.example.org/x.js"]), dict(users=[]),
                      dict(orgs=["없는 조직"]), dict(users=["a" * 32]), dict(ca_file="/etc/example"),
                      dict(trust="server"), dict(trust="pem", ca_pem=pem + "not a certificate"),
                      dict(trust="pem", ca_pem=pem + "-----BEGIN PRIVATE KEY-----"),
                      dict(trust="pem", ca_pem="cert.pem"), dict(trust="system", ca_pem=pem),
                      dict(login=dict(CONFIG["login"], password=PERSON["password"]))):
        post(c, "web.save", config=dict(CONFIG, **overrides), status=400)
    assert post(c, "web.list")["items"] == []
    saved = change(c, "save", config=dict(CONFIG, trust="pem", ca_pem=pem))
    post(c, "web.save", config=dict(CONFIG, url=HOST+"/another"), status=400)
    post(c, "web.delete", saved)
    root = tmp_path/"internal.pem"
    root.write_text(pem)
    root.chmod(0o600)
    path = tmp_path/"private.json"
    path.write_text(json.dumps(dict(routes=[dict(endpoint=HOST+"/file", ip=IP, ca_file=root.name)])))
    path.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(path))
    c.web.connectors = Registry(c.web)
    assert post(c, "web.list")["options"]["server_hosts"] == ["desk.internal:8443"]
    for overrides in (dict(trust="system"), dict(ip="10.11.12.13"), dict(url=HOST+"/file")):
        post(c, "web.save", config={**CONFIG, "trust": "server", **overrides}, status=400)
    remote(monkeypatch)
    saved = change(c, "save", config=dict(CONFIG, trust="server"))
    tested = change(c, "test", saved, credentials=PERSON)
    active = change(c, "enable", tested)
    assert APP in check(c)[0]
    root.write_text(ssl.DER_cert_to_PEM_cert(roots[1]))
    c.web.connectors = Registry(c.web)
    assert not check(c)[0] and APP in check(c)[1]
    post(c, "web.enable", active, status=400)
    post(c, "web.delete", active)
    path.write_text(json.dumps(dict(routes=ROUTES, web_apps=[APP_CONFIG])))
    c.web.connectors = Registry(c.web)
    managed, = post(c, "web.list")["items"]
    assert managed["managed"]
    post(c, "web.delete", managed, status=403)
    post(c, "web.save", config=CONFIG, status=400)


def test_stale_probe_cannot_overwrite_an_edit(clients, monkeypatch):
    c, _ = clients
    started, release = Event(), Event()
    def wait():
        started.set()
        assert release.wait(10)
    remote(monkeypatch, wait)
    saved = change(c, "save", config=CONFIG)
    with ThreadPoolExecutor(1) as pool:
        probe = pool.submit(post, c, "web.test", saved, credentials=PERSON, status=409)
        try:
            assert started.wait(5)
            changed = change(c, "save", saved, config=dict(CONFIG, name="변경 후"))
        finally:
            release.set()
        assert probe.result()["error"]
    assert post(c, "web.list")["items"] == [changed] and not changed["tested"]


def test_restored_standalone_app_requires_new_connection_test(clients, monkeypatch, tmp_path):
    c, _ = clients
    fake(monkeypatch, lambda req: httpx.Response(200, text="<html></html>", headers={"Content-Type":"text/html"}))
    saved = change(c, "save", config=dict(ip=IP, url=APP, name="별도 인증 없는 화면"))
    active = change(c, "enable", change(c, "test", saved))
    assert APP in check(c)[0]
    with restored_store(c.web.work.state.store.root, tmp_path, monkeypatch) as store, store.db() as db:
        assert plugin_admin.profiles(db, c.web.connectors) == ({}, frozenset([APP]))
        restored = plugin_admin._rows(db)[active["id"]]
        assert restored["revision"] > active["revision"] and not restored["tested"]
