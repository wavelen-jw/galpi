"""Outbound boundary for public and explicitly pinned intranet HTTPS sources."""
from hashlib import sha256
import asyncio
import ipaddress
import os
from pathlib import Path
import re
import socket
import ssl
import stat
from urllib.parse import parse_qsl, quote, urlsplit

import httpx


_PRIVATE = tuple(ipaddress.ip_network(block) for block in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
))


def _public(raw):
    address = ipaddress.ip_address(raw)
    return (address.is_global and not address.is_multicast and not address.is_reserved
            and not address.is_loopback and not address.is_link_local
            and not (isinstance(address, ipaddress.IPv6Address)
                     and (address.ipv4_mapped or address.sixtofour or address.teredo)))


def _endpoint(value, private_ip=None):
    try:
        if not isinstance(value, str):
            raise ValueError
        url = httpx.URL(value)
        host = url.host.rstrip(".").lower()
        if (url.scheme != "https" or not host or url.userinfo or url.fragment
                or "\\" in value or not value.isprintable() or "%" in url.host
                or host.endswith(".localhost") or host == "localhost"
                or (private_ip is None and host.endswith((".internal", ".local")))
                or url.port == 0 or (url.port and url.port > 65535)):
            raise ValueError
        if private_ip is not None and (
            "#" in value or "@" in value.partition("://")[2].split("/", 1)[0] or any(c.isspace() for c in value)
        ):
            raise ValueError
        for key, _ in parse_qsl(url.query.decode("ascii"), keep_blank_values=True):
            if re.search(r"key|token|secret|password|signature|credential|authorization|auth|^sig$", key, re.I):
                raise ValueError
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            if private_ip is not None and (
                host in {"metadata.google.internal", "instance-data.ec2.internal"}
                or re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*", host)
                or not all(re.fullmatch(rb"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                           for part in url.raw_host.split(b"."))
            ):
                raise ValueError from None
        else:
            if ((private_ip is not None and literal != private_ip)
                    or (private_ip is None and not _public(literal))):
                raise ValueError
        return url
    except (TypeError, ValueError, httpx.InvalidURL):
        raise ValueError("invalid_endpoint") from None


def endpoint(value):
    return _endpoint(value)


class _PinnedTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """Keep HTTP Host and TLS name across API requests and the MCP session."""
    def __init__(self, url, ip, tls=None, *, fixed=False, cookie=None):
        self.url = url
        self.ip = ip
        self.options = dict(verify=tls) if tls else {}
        self.fixed = url.params if fixed else {}
        self._app_cookie = cookie
        self.diagnostic = False
        self.before_send = None
        self.sync = None
        self.asynchronous = None

    def _pin(self, request):
        # DNS resolution or MCP initialization may have outlived a turn.
        # Session cleanup carries no query and can still be completed.
        if self.before_send is not None and request.method != "DELETE":
            self.before_send()
        url = request.url
        if ((url.scheme, url.raw_host, url.port, url.raw_path.partition(b"?")[0]) !=
                (self.url.scheme, self.url.raw_host, self.url.port, self.url.raw_path.partition(b"?")[0])
                or url.userinfo or url.fragment or request.method not in ({"OPTIONS"} if self.diagnostic else {"GET", "POST", "DELETE"})
                or any(url.params.get_list(k) != self.url.params.get_list(k) for k in self.fixed)):
            raise ValueError("invalid_endpoint")
        request.headers["Host"] = self.url.netloc.decode("ascii")
        request.headers["Accept-Encoding"] = "identity"
        request.headers.pop("Cookie", None)
        if self._app_cookie is not None:
            request.headers["Cookie"] = self._app_cookie
        request.extensions["sni_hostname"] = self.url.raw_host.decode("ascii")
        request.url = url.copy_with(host=self.ip)

    def handle_request(self, request):
        self._pin(request)
        if self.sync is None:
            self.sync = httpx.HTTPTransport(trust_env=False, **self.options)
        return self.sync.handle_request(request)

    async def handle_async_request(self, request):
        self._pin(request)
        if self.asynchronous is None:
            self.asynchronous = httpx.AsyncHTTPTransport(trust_env=False, **self.options)
        return await self.asynchronous.handle_async_request(request)

    def close(self):
        if self.sync is not None:
            self.sync.close()

    async def aclose(self):
        if self.asynchronous is not None:
            await self.asynchronous.aclose()


class PublicTransport(_PinnedTransport):
    """Resolve once per operation and require every address to be public."""
    def __init__(self, address):
        url = endpoint(address)
        entries = socket.getaddrinfo(url.host, url.port or 443, type=socket.SOCK_STREAM)
        ips = [str(info[4][0]) for info in entries]
        if not ips or not all(_public(ip) for ip in ips):
            raise ValueError("not_public")
        super().__init__(url, min(ips, key=lambda ip: ":" in ip))


def _trust(directory, name):
    if not isinstance(name, str) or not name.strip():
        raise ValueError
    with os.fdopen(os.open(directory / name, os.O_RDONLY | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or info.st_size > 4 * 1024 * 1024:
            raise ValueError
        ca = stream.read()
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(cadata=ca.decode("ascii"))
    return tls, ca


def _public_ca(pem):
    """The dashboard accepts CA certificates only, never paths, keys or arbitrary PEM bundles."""
    if not isinstance(pem, str) or not 1 <= len(pem) <= 64 * 1024:
        raise ValueError
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----", pem)
    if not blocks or "".join(pem.split()) != "".join("".join(blocks).split()):
        raise ValueError
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(cadata=pem)
    # Reject end-entity certificates and trailing data hidden in a base64 block.
    if {ssl.PEM_cert_to_DER_cert(b) for b in blocks} != set(tls.get_ca_certs(binary_form=True)):
        raise ValueError
    return tls


def _handshake(origin: bytes) -> bool:
    """Use the request DNS guard, IP pin and trust store. Never send HTTP data."""
    try:
        target = PublicTransport("https://" + origin.decode("ascii"))
        tls = httpx.create_ssl_context(trust_env=False)
        with socket.create_connection((target.ip, target.url.port or 443), timeout=3) as sock:
            with tls.wrap_socket(sock, server_hostname=target.url.raw_host.decode("ascii")):
                return True
    except (OSError, ValueError, OverflowError):
        return False


class NetworkPolicy:
    """Private routes are pinned by server configuration or an isolated operator profile."""
    def __init__(self, routes, allow_public: bool, directory: Path, *, builtin_endpoints=()):
        if not isinstance(routes, list) or not isinstance(allow_public, bool):
            raise ValueError("invalid_route")
        self.allow_public = allow_public
        self._builtin_endpoints = frozenset(builtin_endpoints)
        self._offline: set[bytes] = set()
        self._routes = {}
        self._hosts = set()
        self._fingerprints = {}
        self._roots = {}
        seen = set()
        try:
            for route in routes:
                if not isinstance(route, dict) or route.keys() - {"endpoint", "ip", "ca_file"}:
                    raise ValueError
                value, raw = route["endpoint"], route["ip"]
                if not isinstance(raw, str) or "%" in raw:
                    raise ValueError
                ip = ipaddress.ip_address(raw)
                if not any(ip in block for block in _PRIVATE):
                    raise ValueError
                url = _endpoint(value, ip)
                if url in seen:
                    raise ValueError
                seen.add(url)
                tls, ca = _trust(directory, route["ca_file"]) if "ca_file" in route else (None, b"")
                # Hash the bytes that were actually trusted, never just the path.
                self._fingerprints[value] = sha256(b"\0".join((value.encode(), str(ip).encode(), ca))).hexdigest()
                self._routes[value] = (url, str(ip), tls)
                self._roots[value] = sha256(ca).hexdigest() if tls else ""
                self._hosts.add(url.raw_host.rstrip(b"."))
        except (KeyError, TypeError, ValueError, OSError):
            raise ValueError("invalid_route") from None

    def internal(self, value):
        return isinstance(value, str) and value in self._routes

    def server_hosts(self):
        return sorted({url.netloc.decode("ascii") for url, _, tls in self._routes.values() if tls})

    def binding(self, value):
        _, ip, tls = self._routes[value]
        return ip, "server" if tls else "system"

    def installed_roots(self, address):
        tls = self._routes[address][2]
        return tls.get_ca_certs(binary_form=True) if tls else []

    def scoped_transport(self, address, tls):
        # Retain the exact approved IP, HTTPS host, path and fixed query.
        url, ip, _ = self._routes[address]
        return _PinnedTransport(url, ip, tls, fixed=True)

    def app_policy(self, addresses, ip, trust, pem):
        """Never add app endpoints or trust roots to the shared API/MCP policy."""
        # Build route dictionaries here. No user-supplied ca_file may reach _trust.
        routes = [dict(endpoint=address, ip=ip) for address in addresses]
        app = NetworkPolicy(routes, False, Path("."))
        origin = app.endpoint(addresses[0]).netloc
        if any(url.netloc != origin for url, _, _ in app._routes.values()):
            raise ValueError
        existing = [(key, route) for key, route in self._routes.items() if route[0].netloc == origin]
        paths = {url.path for url, _, _ in app._routes.values()}
        if any(url.path in paths or address != ip for _, (url, address, _) in existing):
            raise ValueError
        roots = {self._roots[key]: ctx for key, (_, _, ctx) in existing if ctx}
        if trust == "system" and not roots:
            return app
        if trust == "server" and len(roots) == 1:
            root, tls = next(iter(roots.items()))
        elif trust == "pem" and not existing:
            tls = _public_ca(pem)
            root = sha256(pem.encode("ascii")).hexdigest()
        else:
            raise ValueError
        for key, (url, address, _) in app._routes.items():
            app._routes[key] = (url, address, tls)
            app._roots[key] = root
            app._fingerprints[key] = sha256((app._fingerprints[key] + root).encode()).hexdigest()
        return app

    def endpoint(self, value):
        if self.internal(value):
            return self._routes[value][0]
        if not self.allow_public and (not isinstance(value, str) or value not in self._builtin_endpoints):
            raise ValueError("invalid_endpoint")
        return self.public_endpoint(value)

    def public_endpoint(self, value):
        """Validate the shape without granting permission or resolving the host."""
        url = endpoint(value)
        # Never send a mismatched path on an intranet host to public DNS.
        if url.raw_host.rstrip(b".") in self._hosts:
            raise ValueError("invalid_endpoint")
        return url

    def fingerprint(self, value) -> str:
        self.endpoint(value)
        return self._fingerprints.get(value, "")

    def offline(self, address):
        # Availability never changes route fingerprints or citation permissions.
        return bool(self._offline and not self.internal(address)
                    and httpx.URL(address).netloc in self._offline)

    def disconnected(self, address):
        if self.allow_public and not self.internal(address):
            self._offline.add(self.endpoint(address).netloc)

    async def check(self, addresses):
        if not self.allow_public:
            return
        origins = {self.endpoint(a).netloc for a in addresses if not self.internal(a)}
        self._offline.intersection_update(origins)
        limit = asyncio.Semaphore(4)

        async def update(origin):
            async with limit:
                if await asyncio.to_thread(_handshake, origin):
                    self._offline.discard(origin)
                else:
                    self._offline.add(origin)

        await asyncio.gather(*(update(origin) for origin in origins))

    def app_transport(self, address, *, cookie=None):
        """A web app can send only its named login cookie on an exact private route."""
        if not self.internal(address) or (cookie is not None and (
                not isinstance(cookie, str)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}=[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]{1,4096}", cookie))):
            raise ValueError("invalid_endpoint")
        return _PinnedTransport(*self._routes[address], fixed=True, cookie=cookie)

    def transport(self, address):
        if self.internal(address):
            return _PinnedTransport(*self._routes[address], fixed=True)
        self.endpoint(address)
        if self.offline(address):
            raise ValueError("public_offline")
        return PublicTransport(address)


def operation_url(endpoint, parameters, transport=None):
    """Expand only approved whole path segments on this already-pinned operation."""
    parts = urlsplit(endpoint)
    if any(c in parts.netloc + parts.query for c in "{}") or re.search(r"%7[bd]", endpoint, re.I):
        raise ValueError("invalid_endpoint")
    names = set()

    def segment(part):
        match = re.fullmatch(r"\{([A-Za-z0-9_.-]{1,80})\}", part)
        if not match:
            if "{" in part or "}" in part or part in (".",".."):
                raise ValueError("invalid_endpoint")
            return part
        name = match[1]
        names.add(name)
        value = parameters.get(name)
        if type(value) is bool:
            value = str(value).lower()
        if (value is None or not re.fullmatch(r"[\w.~:-]+", str(value)) or str(value) in (".", "..")):
            raise ValueError("invalid_path_input")
        return quote(str(value),safe="-_.~")

    path = "/".join(segment(part) for part in parts.path.split("/"))
    if names != parameters.keys():
        raise ValueError("invalid_path_input")
    url = httpx.URL(parts._replace(path=path).geturl())
    if isinstance(transport, _PinnedTransport):
        if transport.url != httpx.URL(endpoint) or url.netloc != transport.url.netloc:
            raise ValueError("invalid_endpoint")
        # Each transport is per operation. Preserve its TLS/Host/IP and fixed
        # query checks and pin only the newly validated path for dispatch.
        transport.url = url
    return url
