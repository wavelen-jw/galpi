"""Exercise the outbound boundary without opening sockets or resolving real names."""
import json
import socket
from unittest.mock import Mock

import httpx
import pytest

from galpi.connector_adapter import fetch
from galpi.connector_network import PublicTransport, endpoint

BASE = "https://docs.example.invalid:8443/api"
V4 = "93.184.216.34"
V6 = "2606:4700:4700::1111"
AUTH = {"Authorization": "Bearer synthetic-test-value"}


def addresses(*ips):
    return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM,
             socket.IPPROTO_TCP, "", (ip, 8443)) for ip in ips]


@pytest.fixture
def dns(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected socket or non-mocked transport")

    resolver = Mock(return_value=addresses(V4))
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(httpx, "HTTPTransport", forbidden)
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", forbidden)
    return resolver


@pytest.mark.parametrize("url", [
    "http://docs.example.invalid/api", "https://localhost./", "https://files.local/",
    "https://files.internal/", "https://admin:demo@docs.example.invalid/",
    BASE + "#section", BASE + "?API_KEY=example", BASE + "?to%6ben=example",
    BASE + "?Signature=example", BASE + "?password=example",
    "https://127.0.0.1/", "https://[::1]/", "https://169.254.169.254/",
])
def test_invalid_registration_rejected_before_resolution(url, dns):
    with pytest.raises(ValueError, match="^invalid_endpoint$"):
        endpoint(url)
    dns.assert_not_called()


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "0.0.0.0", "10.9.8.7", "100.64.0.1", "169.254.1.1",
    "224.0.0.1", "192.0.2.1", "::1", "fe80::1", "fd00::1",
    "ff02::1", "::ffff:93.184.216.34", "2002:5db8:d822::1",
])
def test_every_dns_answer_must_be_public_even_when_the_first_one_is_public(ip, dns):
    dns.return_value = addresses(V4, ip)
    with pytest.raises(ValueError, match="^not_public$"):
        PublicTransport(BASE)
    dns.assert_called_once()


def test_dns_failure_or_empty_answer_never_selects_a_fallback(dns):
    dns.return_value = []
    with pytest.raises(ValueError, match="^not_public$"):
        PublicTransport(BASE)
    dns.side_effect = socket.gaierror(socket.EAI_NONAME, "unknown synthetic host")
    with pytest.raises(socket.gaierror):
        PublicTransport(BASE)
    assert dns.call_count == 2


@pytest.mark.parametrize(("method", "url"), [
    ("POST", "https://other.example.invalid:8443/api"),
    ("GET", "https://docs.example.invalid/api"),
    ("GET", "http://docs.example.invalid:8443/api"),
    ("GET", "https://user@docs.example.invalid:8443/api"),
    ("POST", BASE + "/other"), ("PUT", BASE), ("PATCH", BASE),
])
def test_transport_rejects_changed_destination_or_method_before_dispatch(dns, method, url):
    transport = PublicTransport(BASE)
    request = httpx.Request(method, url, headers=AUTH)
    with pytest.raises(ValueError, match="^invalid_endpoint$"):
        transport.handle_request(request)
    dns.assert_called_once()


@pytest.mark.parametrize("answers,chosen", [((V6, V4), V4), ((V6,), V6)])
def test_get_pins_ip_and_preserves_host_tls_and_query_without_cookies(dns, monkeypatch, answers, chosen):
    dns.return_value = addresses(*answers)
    transport = PublicTransport(BASE)
    dns.side_effect = AssertionError("must not resolve again")

    def handle(req):
        assert req.url.host == chosen and req.url.port == 8443
        assert req.headers["Host"] == "docs.example.invalid:8443"
        assert req.extensions["sni_hostname"] == "docs.example.invalid"
        assert req.headers["Authorization"] == AUTH["Authorization"]
        assert req.headers["Accept-Encoding"] == "identity" and "cookie" not in req.headers
        assert dict(req.url.params) == {"q":"문서 검색"}
        return httpx.Response(200, json={"ok":True})

    factory = Mock(return_value=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "HTTPTransport", factory)
    with httpx.Client(transport=transport, trust_env=False) as client:
        res = client.get(BASE, params={"q":"문서 검색"},
                         headers={**AUTH, "Host":"ignored", "Cookie":"ignored"})
        assert res.json()["ok"]
    factory.assert_called_once_with(trust_env=False)
    dns.assert_called_once_with("docs.example.invalid", 8443, type=socket.SOCK_STREAM)


def test_mcp_pins_one_resolution_through_session_cleanup(dns, monkeypatch):
    calls = []

    def handle(req):
        assert req.url.host == V4 and req.url.path == "/api"
        assert req.extensions["sni_hostname"] == "docs.example.invalid"
        assert req.headers["Host"] == "docs.example.invalid:8443"
        assert req.headers["Authorization"] == AUTH["Authorization"] and "cookie" not in req.headers
        if calls:
            assert req.headers["Mcp-Session-Id"] == "temporary"
        if req.method == "DELETE":
            calls.append("cleanup")
            return httpx.Response(204)
        message = json.loads(req.content)
        calls.append(message["method"])
        if message["method"] == "initialize":
            return httpx.Response(200, json=dict(id=1, result=dict(protocolVersion="2025-03-26")),
                                  headers={"Mcp-Session-Id":"temporary", "Set-Cookie":"session=ignored; Path=/"})
        if message["method"] == "notifications/initialized":
            return httpx.Response(202)
        return httpx.Response(200, json=dict(id=2, result=dict(content=[dict(type="text",text="결과")])))

    factory = Mock(return_value=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", factory)
    rows = fetch(dict(kind="mcp", endpoint=BASE, search_tool="lookup"), "search", "검색",
                 headers=AUTH, transport=PublicTransport(BASE))
    assert rows[0]["body"] == "결과"
    assert calls == ["initialize", "notifications/initialized", "tools/call", "cleanup"]
    factory.assert_called_once_with(trust_env=False)
    dns.assert_called_once()


def test_redirect_does_not_forward_credentials(dns, monkeypatch):
    calls = []

    def handle(req):
        calls.append(req.url.host)
        return httpx.Response(302, headers={"Location":"https://other.example.invalid/api"})

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **_:httpx.MockTransport(handle))
    with pytest.raises(ValueError, match="^remote_http_302$"):
        fetch(dict(kind="get", endpoint=BASE), "search", "", headers=AUTH, transport=PublicTransport(BASE))
    assert calls == [V4]
    dns.assert_called_once()
