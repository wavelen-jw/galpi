"""Outbound boundary for operator-registered, public HTTPS sources."""
import ipaddress
import re
import socket
from urllib.parse import parse_qsl

import httpx


def _public(raw):
    address = ipaddress.ip_address(raw)
    return (address.is_global and not address.is_multicast and not address.is_reserved
            and not address.is_loopback and not address.is_link_local
            and not (isinstance(address, ipaddress.IPv6Address)
                     and (address.ipv4_mapped or address.sixtofour or address.teredo)))


def endpoint(value):
    try:
        url = httpx.URL(value)
        if (url.scheme != "https" or not url.host or url.userinfo or url.fragment
                or "\\" in value or not value.isprintable() or "%" in url.host
                or url.host.rstrip(".").lower().endswith((".internal", ".localhost", ".local"))
                or url.host.rstrip(".").lower() == "localhost"
                or url.port == 0 or (url.port and url.port > 65535)):
            raise ValueError
        for key, _ in parse_qsl(url.query.decode("ascii"), keep_blank_values=True):
            if re.search(r"key|token|secret|password|signature|credential|authorization|auth|^sig$", key, re.I):
                raise ValueError
        try:
            ipaddress.ip_address(url.host)
        except ValueError:
            pass
        else:
            if not _public(url.host):
                raise ValueError
        return url
    except (TypeError, ValueError, httpx.InvalidURL):
        raise ValueError("invalid_endpoint") from None


class PublicTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """Resolve once per operation, verify every result and pin the dialled IP.

    Keep the registered HTTP Host and TLS server name, including across
    initialize, tools/call and MCP session cleanup. Never use system proxies.
    """
    def __init__(self, address):
        self.url = endpoint(address)
        entries = socket.getaddrinfo(self.url.host, self.url.port or 443, type=socket.SOCK_STREAM)
        ips = [str(info[4][0]) for info in entries]
        if not ips or not all(_public(ip) for ip in ips):
            raise ValueError("not_public")
        self.ip = min(ips, key=lambda ip: ":" in ip)
        self.sync = None
        self.asynchronous = None

    def _pin(self, request):
        url = request.url
        if ((url.scheme, url.raw_host, url.port, url.path) !=
                (self.url.scheme, self.url.raw_host, self.url.port, self.url.path)
                or url.userinfo or request.method not in {"GET", "POST", "DELETE"}):
            raise ValueError("invalid_endpoint")
        request.headers["Host"] = self.url.netloc.decode("ascii")
        request.headers["Accept-Encoding"] = "identity"
        request.headers.pop("Cookie", None)
        request.extensions["sni_hostname"] = self.url.raw_host.decode("ascii")
        request.url = url.copy_with(host=self.ip)

    def handle_request(self, request):
        self._pin(request)
        if self.sync is None:
            self.sync = httpx.HTTPTransport(trust_env=False)
        return self.sync.handle_request(request)

    async def handle_async_request(self, request):
        self._pin(request)
        if self.asynchronous is None:
            self.asynchronous = httpx.AsyncHTTPTransport(trust_env=False)
        return await self.asynchronous.handle_async_request(request)

    def close(self):
        if self.sync is not None:
            self.sync.close()

    async def aclose(self):
        if self.asynchronous is not None:
            await self.asynchronous.aclose()
