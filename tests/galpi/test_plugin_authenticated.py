"""Member, sharing, service consent and network policy meet at the plugin host."""
import json

import httpx
import pytest

from galpi.plugin_service import parse_apps
from tests.galpi.test_accounts import SECOND, SESSION, assert_not_stored, browsers, register
from tests.galpi.test_plugin_bridge import command
from tests.galpi.test_plugin_service import APP_CONFIG, APP, LOGIN, PERSON, READ, ROUTES, SCRIPT, TOKEN, WRITE, fake
from tests.galpi.test_plugins import FRAME, URL
from tests.galpi.test_website import site


def form(c, action, **kwargs):
    return c.post(URL, data=dict(dict(kind="url", name="업무", url=APP, action=action), **kwargs),
                  files={"file": ("app.html", b"", "text/html")})


def api(client, ticket, url=READ, method="GET", **extra):
    return client.post(URL, json=dict(action="service", run=ticket["run"], url=url, method=method, **extra))


def start(client, item, **kw):
    return command(client, item, "run", serviceUrl=APP, credentials=dict(PERSON, **kw)).json()


@pytest.fixture
def service(tmp_path, monkeypatch, request):
    filename = tmp_path/"webapps.json"
    filename.write_text(json.dumps(dict(routes=ROUTES, web_apps=[dict(APP_CONFIG, orgs=["총무과"])])))
    filename.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(filename))
    monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    browser = request.getfixturevalue("browsers")
    a, b = browser(), browser()
    register(a)
    register(b, SECOND, name="직원 을")
    host = a.web.plugins
    host.orgs.update({c.headers["X-Galpi-Workspace"]:"총무과" for c in [a,b]})
    calls = []

    def remote(req):
        calls.append((req.method, req.url.path))
        if req.url.path == "/login":
            credentials = json.loads(req.content)
            assert credentials["password"] == PERSON["password"]
            return httpx.Response(200, json={"session":{"access":TOKEN + credentials["username"]}})
        auth = req.headers.get("authorization", "")
        assert auth.startswith("Bearer " + TOKEN)
        user = auth.split(TOKEN)[1]
        if req.url.path == "/app":
            return httpx.Response(200, text='<script src="/script.js"></script>',
                                  headers={"Content-Type":"text/html"})
        if req.url.path == "/script.js":
            return httpx.Response(200, text='fetch("/list");', headers={"Content-Type":"text/javascript"})
        if req.url.params.get("q") == "expired":
            return httpx.Response(401, text=TOKEN)
        if req.url.path == "/save" and user != "user":
            return httpx.Response(403, text=TOKEN)
        return httpx.Response(200, json={"actor":user})
    fake(monkeypatch, remote)
    return a, b, host, calls


def test_compatibility_check_never_logs_in_or_fetches_internal_data(service):
    a, b, host, calls = service
    item = form(a, "create").json()
    assert command(a,item,"compatibility").json() == {"issues":[], "restoreScope":"unknown"}
    assert command(b,item,"compatibility").status_code == 403
    assert not calls


def test_login_is_per_launch_and_not_part_of_the_saved_edition(service):
    a, b, host, calls = service
    challenge = form(a, "preview").json()
    assert challenge["login"]["loginUrl"] == LOGIN and not calls
    for alt in (LOGIN, READ, WRITE, SCRIPT):
        assert form(a, "preview", url=alt).status_code == 403
    assert not calls
    assert form(a, "create", credentials=json.dumps(PERSON)).status_code == 400
    preview = form(a, "preview", serviceUrl=APP, credentials=json.dumps(PERSON)).json()
    assert api(a, preview).is_success
    assert api(a, preview, WRITE, "POST", approved=True, body="{}").status_code == 403
    assert ("POST", "/save") not in calls
    assert b.get(preview["src"], headers=FRAME).status_code == 403
    assert a.get(preview["src"], headers={"Sec-Fetch-Dest":"empty"}).status_code == 403
    page = a.get(preview["src"], headers=FRAME)
    assert "galpi.service.v1" in page.text and "galpi.plugin.v1" not in page.text and TOKEN not in page.text
    item = form(a, "create").json()
    assert item["url"] == APP and item["versions"][0]["url"] == APP
    assert command(a, item, "run").json() == challenge
    assert command(a, item, "run", credentials=PERSON, serviceUrl=LOGIN).status_code == 409
    assert calls.count(("POST", "/login")) == 1
    own = start(a, item)
    assert "service" in own and TOKEN not in json.dumps(own)
    assert api(a, own, WRITE, "POST", body="{}", approved=1).status_code == 403
    assert api(a, own, WRITE, "POST", body="{}", approved=True).json()["status"] == 200
    for args in [dict(url=LOGIN), dict(url=READ+"?other=1"), dict(headers={"Authorization":"test"}),
                 dict(url=APP), dict(url=WRITE, method="GET"), dict(method="DELETE")]:
        assert api(a, own, **args).status_code == 403
    with a.web.db() as db:
        assert_not_stored(db, TOKEN, PERSON["password"])
    assert a.delete(SESSION).is_success
    assert own["run"] not in host._runs and preview["run"] not in host._runs


def test_site_audience_and_service_authority_are_both_required(service):
    a, b, host, calls = service
    item = form(a, "create").json()
    users = a.post(URL, json=dict(action="people", query="직원 을")).json()["accounts"]
    assert len(users) == 1
    assert command(a, item, "share", users=list(users), orgs=[]).is_success
    uid = b.headers["X-Galpi-Workspace"]
    host.orgs[uid] = "영업과"
    assert not b.post(URL, json=dict(action="list")).json()["items"]
    assert command(b, item, "add", permissions=[]).status_code == 403
    assert form(b, "preview").status_code == 403
    assert not calls
    host.orgs[uid] = "총무과"
    assert command(b, item, "add", permissions=[]).is_success
    own = start(a, item)
    member = start(b, item, username="employee")
    assert api(b, own).status_code == 403 and api(a, member).status_code == 403
    assert json.loads(api(b, member).json()["body"]) == {"actor":"employee"}
    assert json.loads(api(a, own).json()["body"]) == {"actor":"user"}
    denied = api(b, member, WRITE, "POST", approved=True, body="{}")
    assert denied.json()["status"] == 403 and TOKEN not in denied.text
    n = len(calls)
    host.orgs[uid] = "영업과"
    assert api(b, member).status_code == 403
    assert command(b, item, "run").status_code == 403
    host.orgs[uid] = "총무과"
    assert command(a, item, "share", users=[], orgs=[]).is_success
    assert api(b, member).status_code == 403 and len(calls) == n
    expired = api(a, own, READ+"?q=expired")
    assert expired.json()["status"] == 401 and TOKEN not in expired.text
    assert api(a, own).status_code == 410


def test_missing_or_weakened_profile_never_falls_back_to_anonymous(service):
    a, b, host, calls = service
    item = form(a, "create").json()
    # Keep the private entry point pinned as in a partial configuration update.
    host.apps.clear()
    host.reserved = frozenset()
    assert command(a, item, "run").status_code == 403
    profile = {k:v for k,v in APP_CONFIG.items() if k != "login"}
    host.apps.update(parse_apps([profile], host.network))
    assert command(a, item, "run").status_code == 403
    assert not calls


def test_inflight_reply_requires_the_original_live_run(service, monkeypatch):
    a, _, host, calls = service
    ticket = start(a, form(a, "create").json())
    upstream = host._runs[ticket["run"]].upstream
    request = type(upstream).request

    def complete(self, *args):
        result = request(self, *args)
        host._forget(ticket["run"])
        return result

    monkeypatch.setattr(type(upstream), "request", complete)
    result = api(a, ticket)
    assert result.status_code == 410 and "actor" not in result.text


def test_anonymous_api_requires_explicit_connection_and_no_credentials(service, monkeypatch):
    a, _, host, calls = service
    profile = {k:v for k,v in APP_CONFIG.items() if k != "login"}
    host.apps.update(parse_apps([profile], host.network))

    def no_login(req):
        calls.append(req.url.path)
        assert not ({"cookie","authorization"} & set(req.headers))
        if req.url.path == "/app":
            return httpx.Response(200, text="<title>desk</title>", headers={"Content-Type":"text/html"})
        return httpx.Response(200, json={"public":True})

    fake(monkeypatch, no_login)
    item = form(a, "create").json()
    assert command(a, item, "run").json()["login"]["login"] is False and not calls
    assert command(a, item, "run", serviceUrl=APP, credentials=PERSON).status_code == 400
    ticket = command(a, item, "run", serviceUrl=APP, credentials={}).json()
    assert api(a, ticket).json()["status"] == 200 and calls == ["/app","/list"]


def test_draft_scope_after_reauthentication(service):
    a, _, host, _ = service
    item = form(a, "create").json()
    assert "resume" not in form(a, "preview", serviceUrl=APP, credentials=json.dumps(PERSON)).json()
    first = start(a, item)
    assert len(first["resume"]) == 64
    assert "galpi.work.v1" in a.get(first["src"], headers=FRAME).text
    host._forget(first["run"])
    assert not a.post(URL, json=dict(action="check", run=first["run"])).json()
    assert command(a, item, "run").json()["login"]["login"]
    again = start(a, item)
    other = start(a, item, username="employee")
    assert first["run"] != again["run"] and first["resume"] == again["resume"] != other["resume"]
    assert first["resume"] not in a.get(again["src"], headers=FRAME).text
    second = form(a, "publish", id=item["id"], version="1", latest="1").json()
    assert "previousWork" not in command(a, second, "run").json()
    updated = start(a, second)
    assert updated["previousWork"] == [dict(version=1, resume=first["resume"])]
    assert start(a, second, username="employee")["previousWork"] == [dict(version=1, resume=other["resume"])]
    assert first["resume"] not in a.get(updated["src"], headers=FRAME).text
    # A different service configuration at the same URL cannot read the earlier draft.
    host.apps.update(parse_apps([dict(APP_CONFIG, apis=APP_CONFIG["apis"][:1])], host.network))
    changed = start(a, second)
    assert changed["resume"] != updated["resume"] and first["resume"] not in str(changed)
