"""Server-pinned HTTPS transport. These tests never connect to a real network."""
import json
from pathlib import Path
import socket
import ssl

import certifi
import httpx
import pytest

from galpi.connector_adapter import fetch
from galpi.connector_network import NetworkPolicy, endpoint


API = "https://files.internal:8443/api?catalog=1"
MCP = "https://search.local/mcp"
PUBLIC = "https://docs.example.invalid/api"
ROUTE = {"endpoint":API, "ip":"10.10.12.14"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("unexpected DNS lookup or external connection")
    monkeypatch.setattr(socket, "getaddrinfo", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)


@pytest.mark.parametrize("url", [
    "http://files.internal/", "https://localhost/", "https://foo.localhost/",
    "https://127.0.0.1/", "https://[::1]/", "https://metadata.google.internal/",
    "https://0x7f000001/", "https://@files.internal/a", "https://files.internal/a b",
    "https://169.254.169.254/", "https://10.10.12.15/", "https://example.invalid:65536/",
    "https://files.internal/#secret", "https://user@files.internal/",
    "https://files.internal/?to%6ben=demo", "https://files.internal/?X-API-key=demo",
])
def test_private_route_never_disables_url_checks(url, tmp_path):
    with pytest.raises(ValueError, match="^invalid_route$"):
        NetworkPolicy([dict(ROUTE,endpoint=url)], False, tmp_path)


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "0.0.0.0", "169.254.169.254", "100.64.0.1", "93.184.216.34", "224.0.0.1",
    "172.15.255.255", "172.32.0.0", "::1", "fe80::1", "fd00::1%eth0", "ff02::1", "::ffff:10.0.0.1",
    "2002:a00:1::1", "10.0.0.0/8", "files.internal", None, 42,
])
def test_private_pins_accept_only_rfc1918_and_ula(ip, tmp_path):
    with pytest.raises(ValueError, match="^invalid_route$"):
        NetworkPolicy([dict(ROUTE,ip=ip)], True, tmp_path)


def test_malformed_policy_fails_closed(tmp_path):
    (tmp_path/"bad.pem").write_text("not a certificate")
    for routes in [None, [None], [dict(ROUTE,verify=False)], [ROUTE,ROUTE], [{}],
                   [dict(ROUTE,ca_file="bad.pem")], [dict(ROUTE,ca_file="absent.pem")]]:
        with pytest.raises(ValueError, match="^invalid_route$"):
            NetworkPolicy(routes, False, tmp_path)
    with pytest.raises(ValueError):
        NetworkPolicy([], "false", tmp_path)


def test_policy_applies_before_dns_to_exact_route_only(tmp_path):
    route = dict(ROUTE,endpoint=PUBLIC)
    closed = NetworkPolicy([ROUTE,route],False,tmp_path)
    assert closed.internal(API) and closed.endpoint(API) == httpx.URL(API)
    with pytest.raises(ValueError):
        endpoint(API)  # no global change to the ordinary registration path
    for url in [PUBLIC+"-other", "https://another.example.invalid/", API.split("?")[0], API+"&q=other",
                API.replace("8443","9443"), "https://files.internal:8443/other?catalog=1"]:
        assert not closed.internal(url)
        for action in (closed.endpoint, closed.fingerprint, closed.transport):
            with pytest.raises(ValueError,match="^invalid_endpoint$"):
                action(url)
    mixed = NetworkPolicy([route],True,tmp_path)
    with pytest.raises(ValueError):
        mixed.transport(PUBLIC + "/other")  # no public fallback for this exact host
    assert mixed.fingerprint("https://other.example.invalid/") == ""
    assert NetworkPolicy([],True,tmp_path).endpoint(PUBLIC) == endpoint(PUBLIC)


@pytest.mark.parametrize("ip,host", [
    ("172.31.255.10","172.31.255.10"), ("192.168.0.7","192.168.0.7"), ("fd00::7","[fd00::7]"),
])
def test_private_ip_literals_must_match_pin(ip, host, tmp_path):
    url = f"https://{host}/api"
    transport = NetworkPolicy([dict(endpoint=url,ip=ip)],False,tmp_path).transport(url)
    assert transport.ip == ip
    for change in ["/other", "/%61pi", "/api?test=1#fragment"]:
        with pytest.raises(ValueError):
            transport.handle_request(httpx.Request("GET",f"https://{host}{change}"))


def test_group_writable_ca_file_is_not_trusted(tmp_path):
    ca = tmp_path/"writable.pem"
    ca.write_bytes(Path(certifi.where()).read_bytes())
    ca.chmod(0o664)
    with pytest.raises(ValueError, match="^invalid_route$"):
        NetworkPolicy([dict(ROUTE,ca_file=ca.name)],False,tmp_path)


def test_fingerprint_covers_exact_route_and_loaded_trust_material(tmp_path):
    ca = tmp_path/"internal.pem"
    ca.write_bytes(Path(certifi.where()).read_bytes())
    ca.chmod(0o644)
    route = dict(ROUTE, ca_file=ca.name)
    policy = NetworkPolicy([route],False,tmp_path)
    old = policy.fingerprint(API)
    assert len(old)==64 and old == NetworkPolicy([dict(route,ca_file=str(ca))],True,tmp_path).fingerprint(API)
    assert old != NetworkPolicy([dict(route,ip="10.10.12.15")],False,tmp_path).fingerprint(API)
    assert old != NetworkPolicy([dict(route,endpoint=MCP)],False,tmp_path).fingerprint(MCP)
    with ca.open("ab") as stream:
        stream.write(b"\n")
    assert old != NetworkPolicy([route],False,tmp_path).fingerprint(API)
    ca.unlink()
    assert policy.fingerprint(API) == old and policy.transport(API).ip == ROUTE["ip"]


def test_pinned_api_and_mcp_share_verified_transport_rules(tmp_path,monkeypatch):
    ca = tmp_path/"internal.pem"
    ca.write_bytes(Path(certifi.where()).read_bytes())
    ca.chmod(0o644)
    policy = NetworkPolicy([dict(ROUTE,ca_file=ca.name),dict(endpoint=MCP,ip="fd00::ab",ca_file=ca.name)],
                           False,tmp_path)
    ca.unlink()  # trust material is loaded during startup
    seen = []

    def dispatch(req):
        if req.method=="GET":
            assert req.url.host == ROUTE["ip"] and req.url.port == 8443
            assert req.headers["Host"]=="files.internal:8443"
            assert req.extensions["sni_hostname"]=="files.internal"
            assert dict(req.url.params)=={"catalog":"1","q":"질문"}
            return httpx.Response(200,json={"title":"시험", "text":"조회 결과"})
        assert req.url.host == "fd00::ab" and req.headers["Host"]=="search.local"
        assert req.extensions["sni_hostname"]=="search.local"
        if req.method=="DELETE":
            seen.append("cleanup")
            return httpx.Response(204)
        message = json.loads(req.content)
        seen.append(message["method"])
        if message["method"]=="initialize":
            return httpx.Response(200,json=dict(id=1,result=dict(protocolVersion="2025-03-26")),
                                  headers={"Mcp-Session-Id":"temporary"})
        if message["method"]=="notifications/initialized":
            return httpx.Response(202)
        return httpx.Response(200,json=dict(id=2,result=dict(content=[dict(type="text",text="조회 결과")])))

    def factory(*,trust_env,verify):
        assert trust_env is False and isinstance(verify, ssl.SSLContext)
        assert verify.check_hostname and verify.verify_mode==ssl.CERT_REQUIRED and verify.get_ca_certs()
        return httpx.MockTransport(dispatch)

    monkeypatch.setattr(httpx,"HTTPTransport",factory)
    monkeypatch.setattr(httpx,"AsyncHTTPTransport",factory)
    with pytest.raises(ValueError):
        policy.transport(API).handle_request(httpx.Request("GET",API+"&catalog=2"))
    for config in [dict(kind="get",endpoint=API,search_param="q"),dict(kind="mcp",endpoint=MCP,search_tool="query")]:
        rows = fetch(config,"search","질문",headers={},transport=policy.transport(config["endpoint"]))
        assert rows[0]["body"] == "조회 결과"
    assert seen == ["initialize","notifications/initialized","tools/call","cleanup"]
