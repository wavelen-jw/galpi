"""Private web app login never delegates routing, headers or credentials to a frame."""
import json
import socket
from urllib.parse import parse_qs

import httpx
import pytest
from starlette.exceptions import HTTPException

from galpi.connector_config import Configuration
from galpi.connector_network import NetworkPolicy
from galpi.plugin_service import parse_apps


HOST = "https://desk.internal:8443"
APP, SCRIPT, LOGIN, READ, WRITE = (HOST + path for path in ("/app", "/script.js", "/login", "/list", "/save"))
OTHER = "https://other.internal/login"
PUBLIC = "https://public.example.invalid/api"
TOKEN = "example-only-synthetic-token"
IP = "10.20.30.40"
ROUTES = [dict(endpoint=x, ip=IP) for x in [APP, SCRIPT, LOGIN, READ, WRITE, OTHER, HOST+"/other"]]
BEARER = dict(type="bearer", endpoint=LOGIN, token_field="session.access")
COOKIE = dict(type="cookie", endpoint=LOGIN, encoding="form", cookie_name="desk_session",
              username_field="uid", password_field="passcode")
FETCH = dict(endpoint=READ, method="GET", query=["q", "page"], label="조회")
SAVE = dict(endpoint=WRITE, method="POST", label="등록")
APP_CONFIG = dict(url=APP, name="업무 지원", login=BEARER, apis=[FETCH, SAVE], assets=[SCRIPT])
PERSON = dict(username="user", password="example-only-synthetic-password")


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    def stop(*args, **kwargs):
        pytest.fail("The network should remain offline.")
    monkeypatch.setattr(socket, "getaddrinfo", stop)
    monkeypatch.setattr(socket.socket, "connect", stop)


@pytest.fixture
def policy(tmp_path):
    return NetworkPolicy(ROUTES, True, tmp_path)


def fake(monkeypatch, handler):
    def request(req):
        assert req.url.host == IP and req.url.port == 8443
        assert req.headers["host"] == "desk.internal:8443"
        assert req.extensions["sni_hostname"] == "desk.internal"
        assert req.headers["accept-encoding"] == "identity"
        return handler(req)
    monkeypatch.setattr(httpx, "HTTPTransport", lambda **opts: httpx.MockTransport(request))


def test_file_scope_and_invalid_profile_fail_closed(monkeypatch, tmp_path):
    cfg = tmp_path/"private.json"
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(cfg))
    monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    config = dict(routes=ROUTES, web_apps=[dict(APP_CONFIG, users=["a"*32], orgs=["지원과"])])
    cfg.write_text(json.dumps(config))
    cfg.chmod(0o600)
    loaded = Configuration()
    assert not loaded.network.allow_public
    service = loaded.web_apps[APP]
    assert service.allowed("a"*32, None) and service.allowed("b"*32, "지원과")
    assert not service.allowed("b"*32, "영업과")
    assert service.endpoints == frozenset({APP, LOGIN, SCRIPT, READ, WRITE})
    for alt in (dict(api_key=TOKEN), dict(users=[]), dict(assets=[PUBLIC]),
                dict(login=dict(COOKIE, endpoint=OTHER)), dict(login=dict(BEARER, password=TOKEN)),
                dict(apis=[dict(FETCH,query=["token"])]), dict(apis=[dict(SAVE,method="DELETE")])):
        cfg.write_text(json.dumps(dict(config, web_apps=[dict(APP_CONFIG, **alt)])))
        with pytest.raises(ValueError, match="^invalid_GALPI_CONNECTORS_FILE:web_apps$"):
            Configuration()


@pytest.mark.parametrize("changes", [
    dict(login=dict(BEARER,endpoint=APP)),dict(login=dict(COOKIE,cookie_name="A,B")),
    dict(login=dict(COOKIE,endpoint=PUBLIC)),dict(login=dict(COOKIE,encoding="xml")),
    dict(apis=[dict(FETCH,endpoint=LOGIN)]),dict(apis=[dict(FETCH,endpoint=OTHER)]),
    dict(apis=[dict(FETCH,endpoint=PUBLIC)]),dict(assets=[READ]),dict(assets=[OTHER]),
    dict(users=["wrong"]),dict(apis=[FETCH,FETCH]),dict(login=dict(BEARER,username_field="password")),
])
def test_disallowed_profiles_fail_even_with_public_connectors(policy, changes):
    with pytest.raises(ValueError):
        parse_apps([dict(APP_CONFIG,**changes)],policy)


def test_roles_cannot_be_reassigned_by_another_profile(policy):
    second = dict(APP_CONFIG,url=HOST+"/other")
    assert len(parse_apps([APP_CONFIG,second],policy)) == 2
    for alt in [dict(url=LOGIN,login=COOKIE),dict(assets=[LOGIN]),dict(apis=[dict(FETCH,endpoint=SCRIPT)])]:
        with pytest.raises(ValueError):
            parse_apps([APP_CONFIG,dict(second,**alt)],policy)


def test_private_sessions_only_use_their_own_bearer(policy, monkeypatch):
    expected = []

    def handle(req):
        if req.url.path == "/login":
            assert req.method == "POST" and not {"cookie","authorization"}.intersection(req.headers)
            fields = json.loads(req.content)
            assert fields["password"] == PERSON["password"]
            return httpx.Response(200,json={"session":{"access":TOKEN + fields["username"]}})
        actor = expected.pop(0)
        assert req.headers["authorization"] == "Bearer " + TOKEN + actor and "cookie" not in req.headers
        if req.method == "GET":
            assert req.url.path == "/list" and dict(req.url.params) == {"q":"도서관","page":"2"}
            return httpx.Response(200,json={"account":actor},headers={"Set-Cookie":"wrong=discard"})
        assert req.url.path == "/save" and json.loads(req.content) == {"담당":actor}
        return httpx.Response(204)
    fake(monkeypatch, handle)
    service = parse_apps([APP_CONFIG],policy)[APP]
    people = ("creator","recipient")
    sessions = [service.login_user(policy,dict(PERSON,username=user)) for user in people]
    for user,session in zip(people,sessions):
        expected.extend([user,user])
        assert TOKEN not in repr(session) and PERSON["password"] not in repr(session)
        for url in (APP, SCRIPT, READ, WRITE):
            assert session.headers(url) == {"Authorization":"Bearer "+TOKEN+user}
        for url in (LOGIN, OTHER, PUBLIC, HOST+"/other", APP+"?q=1"):
            assert session.headers(url) == {}
        fetched = session.request(policy,"GET",READ+"?q=도서관&page=2",None)
        assert fetched["status"] == 200 and json.loads(fetched["body"]) == {"account":user}
        assert session.request(policy,"POST",WRITE,json.dumps({"담당":user}))["status"] == 204
    assert not expected


def test_cookie_session_drops_unrelated_cookies_and_respects_expiry(policy, monkeypatch):
    now = 100
    monkeypatch.setattr("galpi.plugin_service.time",lambda:now)
    def handle(req):
        if req.url.path == "/login":
            assert req.headers["content-type"] == "application/x-www-form-urlencoded"
            assert parse_qs(req.content.decode()) == {"uid":["user"], "passcode":[PERSON["password"]]}
            return httpx.Response(200,headers=[("Set-Cookie","staff=forbidden"),
                ("Set-Cookie",f"desk_session={TOKEN}; Path=/; Max-Age=2; Secure; HttpOnly")])
        assert req.headers["cookie"] == "desk_session=" + TOKEN and "authorization" not in req.headers
        return httpx.Response(403,text=TOKEN)
    fake(monkeypatch, handle)
    session = parse_apps([dict(APP_CONFIG,login=COOKIE)],policy)[APP].login_user(policy,PERSON)
    result = session.request(policy,"GET",READ,None)
    assert result["status"] == 403 and TOKEN not in str(result)
    now = 103
    with pytest.raises(HTTPException) as denied:
        session.request(policy,"GET",READ,None)
    assert denied.value.status_code == 401


def test_cookie_opt_in_is_never_implicit_for_ordinary_connectors(policy):
    request = httpx.Request("GET",READ,headers={"Cookie":"caller=private"})
    policy.transport(READ)._pin(request)
    assert "cookie" not in request.headers
    for url, cookie in ((PUBLIC,None),(READ,"two=first; caller=other"),(READ,"bad=1\r\nX-Role:admin")):
        with pytest.raises(ValueError):
            policy.app_transport(url,cookie=cookie)


def test_anonymous_service_and_rejected_inputs(policy,monkeypatch,tmp_path):
    service = parse_apps([dict(url=APP,name="공지",apis=[FETCH,SAVE])],policy)[APP]
    with pytest.raises(HTTPException):
        service.login_user(policy,PERSON)
    session = service.login_user(policy,{})
    for url in [READ+"?x=1", READ+"?q=%0a", READ+"#abc", READ+"?q=%zz", READ+"/../list",
                READ+"?q=a&auth=b", OTHER, PUBLIC, LOGIN, APP, WRITE]:
        with pytest.raises(HTTPException) as denied:
            session.request(policy,"GET",url,None)
        assert denied.value.status_code == 403
    for body in [None, "NaN", "1"*70000, "not json"]:
        with pytest.raises(HTTPException) as denied:
            session.request(policy,"POST",WRITE,body)
        assert denied.value.status_code == 400
    changed=NetworkPolicy(ROUTES,True,tmp_path)
    with pytest.raises(HTTPException):
        session.request(changed,"GET",READ,None)
    def handle(req):
        assert "authorization" not in req.headers and "cookie" not in req.headers
        return httpx.Response(200,text="공지")
    fake(monkeypatch, handle)
    assert session.request(policy,"GET",READ,None)["body"]=="공지"


@pytest.mark.parametrize("response",[
    httpx.Response(302,headers={"Location":PUBLIC}), httpx.Response(200,html=TOKEN),
    httpx.Response(200,json={"token":TOKEN}), httpx.Response(200,text="x"*(1024*1024+1)),
    httpx.Response(200,content=b'{"x":"\\u0065xample-only-synthetic-token"}',headers={"content-type":"application/json"}),
    httpx.Response(200,content=b"invalid",headers={"content-type":"application/json"}),
])
def test_untrusted_redirects_reflection_and_bad_responses(policy,monkeypatch,response):
    def handle(req):
        if req.url.path=="/login":
            return httpx.Response(200,json={"session":{"access":TOKEN}})
        return response
    fake(monkeypatch,handle)
    session=parse_apps([APP_CONFIG],policy)[APP].login_user(policy,PERSON)
    with pytest.raises(HTTPException) as failed:
        session.request(policy,"GET",READ,None)
    assert failed.value.status_code==502 and TOKEN not in str(failed.value)


@pytest.mark.parametrize("response,status",[
    (httpx.Response(401,text=TOKEN),401),(httpx.Response(403,text=TOKEN),401),
    (httpx.Response(200,json={"wrong":TOKEN}),502),(httpx.Response(302,headers={"Location":PUBLIC}),502),
    (httpx.Response(200,json={"session":{"access":TOKEN+"\n"}}),502),
])
def test_login_errors_do_not_disclose_credentials(policy,monkeypatch,response,status):
    fake(monkeypatch,lambda req:response)
    service=parse_apps([APP_CONFIG],policy)[APP]
    with pytest.raises(HTTPException) as failed:
        service.login_user(policy,PERSON)
    assert failed.value.status_code==status and TOKEN not in str(failed.value)
