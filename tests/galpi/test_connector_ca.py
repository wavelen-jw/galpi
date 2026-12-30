"""Local TLS peer, throwaway CA material and an isolated member store. No external DNS."""

from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import socket
import ssl
import threading
from types import SimpleNamespace

import anyio
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
import httpx
import pytest

from galpi import connector_ca as ca
from tests.galpi.test_connector_control import (
    lab,
    notes_lab,
    browsers,
    settings,
    site,
    post,
    user,
    apply,
    connect,
    stages,
    FIRST,
)

PEM = serialization.Encoding.PEM
HOSTNAME = "archive.internal"


def issue(key, name, days, parent=None):
    instant = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    signer, issuer = parent if parent else (key, subject)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(instant - timedelta(days=3))
        .not_valid_after(instant + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=not parent, path_length=None), critical=True)
    )
    if parent:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
    return builder.sign(signer, hashes.SHA256())


def root(days=90, key=None):
    key = key or ec.generate_private_key(ec.SECP256R1())
    cert = issue(key, "Synthetic Authority", days)
    return SimpleNamespace(
        key=key,
        cert=cert,
        pem=cert.public_bytes(PEM).decode(),
        fingerprint=cert.fingerprint(hashes.SHA256()).hex().upper(),
    )


def trust(authority):
    return dict(mode="pem", pem=authority.pem)


@pytest.fixture
def peer(lab, tmp_path, monkeypatch):
    client, _, portal, _, _, restart, _ = lab
    seen, names = [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_OPTIONS(self):
            assert "Authorization" not in self.headers
            self.send_response(204)
            self.end_headers()

        def do_POST(self):
            assert self.headers["Host"] == "catalog.internal" and self.path == "/mcp"
            rpc = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(rpc["method"])
            if rpc["method"] == "notifications/initialized":
                self.send_response(202)
                self.end_headers()
                return
            if rpc["method"] == "initialize":
                result = dict(protocolVersion="2025-03-26", capabilities={})
            else:
                assert rpc["method"] == "tools/call" and rpc["params"]["name"] == "catalog_search"
                result = dict(content=[dict(type="text", text="합성 자료")])
            self.reply(httpx.Response(200, json=dict(jsonrpc="2.0", id=rpc["id"], result=result)))

        def do_GET(self):
            host = self.headers["Host"]
            seen.append(host)
            if host == HOSTNAME:
                assert self.headers["Authorization"] == "Bearer " + FIRST
                response = httpx.Response(200, json=[{"title": "검증", "body": "기관 자료"}])
            else:
                response = portal.notes(
                    httpx.Request("GET", "https://" + host + self.path, headers=dict(self.headers))
                )
            self.reply(response)

        def reply(self, response):
            self.send_response(response.status_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response.content)))
            self.end_headers()
            self.wfile.write(response.content)

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.set_servername_callback(lambda sock, name, ctx: names.append(name))
    a = root(9)
    b = root(120, a.key)  # renewed issuer, same signing key and distinct validity/fingerprint

    def serve(authority, host=HOSTNAME):
        key = ec.generate_private_key(ec.SECP256R1())
        cert = issue(key, host, 7, (authority.key, authority.cert.subject))
        cert_file = tmp_path / "peer.crt"
        cert_file.write_bytes(cert.public_bytes(PEM))
        key_file = tmp_path / "peer.key"
        key_file.write_bytes(
            key.private_bytes(PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        )
        key_file.chmod(0o600)
        tls.load_cert_chain(cert_file, key_file)
        key_file.unlink()
        return cert_file.read_text()

    leaf = serve(a)
    server = HTTPServer(("127.0.0.1", 0), Handler)
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    real_connect = socket.create_connection

    def route(address, *args, **kwargs):
        assert address in (("10.246.144.12", 443), ("10.246.144.11", 443))
        return real_connect(server.server_address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", route)
    real_async = anyio.connect_tcp

    async def async_route(remote_host, remote_port, **kwargs):
        assert (remote_host, remote_port) == ("10.246.144.13", 443)
        return await real_async(*server.server_address, **kwargs)

    monkeypatch.setattr(anyio, "connect_tcp", async_route)
    config = tmp_path / "connectors.json"
    data = json.loads(config.read_text())
    (tmp_path / "installation.pem").write_text(a.pem)
    data["routes"][-1]["ca_file"] = "installation.pem"
    data["routes"].append(dict(endpoint="https://catalog.internal/mcp", ip="10.246.144.13"))
    data["admin_profiles"].append(
        dict(
            ref="catalog",
            org=portal.issuer,
            kind="mcp",
            endpoint="https://catalog.internal/mcp",
            tools=["catalog_search"],
        )
    )
    config.write_text(json.dumps(data))

    def reboot():
        reg = restart()
        # The inherited lab mocks network.transport. Use the real IP-pinning path for the API.
        reg.transport = lambda address: reg.network.scoped_transport(address, reg.network._routes[address][2])
        return reg

    reboot()
    try:
        yield SimpleNamespace(a=a, b=b, leaf=leaf, serve=serve, reboot=reboot, seen=seen, names=names)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_chain_boundaries(lab, peer):
    c, member, portal, _, _, _, draft = lab
    raw = draft("archive")
    original = apply(c, raw)
    assert post(c, "office.list")["items"][0]["trust"] == {"mode": "server"}
    for cfg in (dict(mode="system"), trust(root())):
        assert not post(c, "office.test", original, config=dict(raw, trust=cfg), query="시험")["ok"]
    assert peer.seen == [HOSTNAME]
    assert user(c, "search", original, query="정상")["records"]
    peer.serve(peer.a, "wrong.internal")
    config = dict(raw, trust=trust(peer.a))
    assert not post(c, "office.test", original, config=config, query="시험")["ok"]
    assert peer.seen == [HOSTNAME] * 2 and set(peer.names) == {HOSTNAME}
    peer.serve(peer.a)
    proof = post(c, "office.test", original, config=config, query="시험")["proof"]
    post(c, "office.apply", original, config=dict(raw, trust=trust(peer.b)), proof=proof, status=409)
    assert user(c, "search", original, query="정상")["records"]
    active = post(c, "office.apply", original, config=config, proof=proof)
    peer.reboot()
    assert user(c, "search", active, query="정상")["records"]
    assert "BEGIN CERTIFICATE" not in json.dumps(user(c, "list"))
    assert post(c, "office.list")["items"][0]["certificates"][0]["fingerprint"] == peer.a.fingerprint
    # A new issuer must not extend a parallel connection on the same URL.
    separate = apply(c, raw)
    other = root()
    peer.serve(other)
    changed = apply(c, dict(raw, trust=trust(other)), active)
    assert user(c, "search", changed, query="공개")["records"]
    assert not post(c, "office.test", separate, config=raw, query="시험")["ok"]
    assert post(c, "office.history", separate)["items"] == []
    post(c, "office.restore", separate, version=1, status=400)
    b = member("other")
    post(b, "office.inspect", pem=peer.a.pem, status=403)
    post(b, "office.history", changed, status=403)
    reg = c.web.connectors
    uid = c.headers["X-Galpi-Workspace"]
    reg.organizations[uid] = "another institution"
    state = post(c, "office.list")
    assert not state["items"] and not state["audit"]
    for action in ("office.history", "office.restore", "office.test", "office.apply"):
        post(c, action, changed, version=1, status=403)


def test_bad_inputs_and_expiration(lab, peer, monkeypatch):
    c, _, _, _, _, _, draft = lab
    conf = dict(draft("archive"), trust=trust(peer.a))
    key = "-----BEGIN PRIVATE KEY-----\nnever-retain-this\n-----END PRIVATE KEY-----"
    for invalid in [
        key,
        peer.a.pem + key,
        peer.a.pem + peer.b.pem,
        root(-1).pem,
        peer.leaf,
        "-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----",
        "x" * 16385,
    ]:
        post(c, "office.inspect", pem=invalid, status=400)
        post(
            c, "office.test", config=dict(conf, trust=dict(mode="pem", pem=invalid)), query="시험", status=400
        )
    assert not peer.seen
    with c.web.db() as db:
        for table in (
            "galpi_connector_results",
            "galpi_connectors",
            "galpi_connector_history",
            "galpi_market_events",
        ):
            assert "never-retain-this" not in str(db.execute("SELECT * FROM " + table).fetchall())
    active = apply(c, conf)
    proof = post(c, "office.test", active, config=conf, query="시험")["proof"]
    monkeypatch.setattr(ca, "now", lambda: int(peer.a.cert.not_valid_after_utc.timestamp()) + 1)
    assert post(c, "office.list")["items"][0]["blocked"]
    assert not user(c, "list")["items"]
    post(c, "office.test", active, config=conf, query="시험", status=400)
    post(c, "office.apply", active, config=conf, proof=proof, status=400)
    assert len(peer.seen) == 2
    renewed = apply(c, dict(conf, trust=trust(peer.b)), active)
    post(c, "office.restore", renewed, version=1, status=400)
    assert user(c, "search", renewed, query="정상")["records"]


def test_clovanote_scoped_ca(lab, peer):
    c, member, portal, _, _, _, draft = lab
    peer.serve(peer.a, "notes.internal")
    active = apply(c, dict(draft(), trust=trust(peer.a)))
    assert not portal.calls and not peer.seen
    account = member()
    item = connect(account)
    _, _, selected = stages(account, item)
    assert selected["token"] and len(peer.seen) == 3
    user(account, "search", item, query="회의")
    assert all(name == "notes.internal" for name in peer.names) and len(peer.seen) == 4
    apply(c, dict(draft(), trust=trust(peer.b)), active)
    assert not user(account, "list", tokens=[selected["token"]])["valid"]


@pytest.mark.skipif(not os.getenv("OFFICE_CHROME"), reason="requires local Chrome")
def test_ca_browser(lab, peer, tmp_path):
    from playwright.sync_api import expect
    from tests.galpi.test_connector_control import office_browser

    def exercise(page, ui, shot):
        def upload(text):
            ui("file").set_input_files(
                dict(name="ca.pem", mimeType="application/x-pem-file", buffer=text.encode())
            )

        def fingerprint(cert):
            expect(ui("certificates").locator("code")).to_have_text(
                ":".join(cert.fingerprint[i : i + 2] for i in range(0, 64, 2))
            )

        def test_apply(revision):
            ui("test").click()
            expect(ui("apply")).to_be_enabled()
            ui("apply").click()
            expect(ui("title")).to_contain_text(str(revision) + "판")
            expect(ui("state")).to_have_text("활성")

        ui("kind").select_option("get")
        ui("name").fill("기록관리시스템")
        ui("models").locator('input[value="luna"]').check()
        expect(ui("trust")).to_have_value("server")
        fingerprint(peer.a)
        ui("trust").select_option("pem")
        upload(peer.a.pem + "-----BEGIN PRIVATE KEY-----\nnot-a-key\n-----END PRIVATE KEY-----")
        expect(page.locator("#notice")).to_contain_text("개인키 없이")
        expect(ui("apply")).to_be_disabled()
        upload(peer.a.pem)
        fingerprint(peer.a)
        expect(ui("certificates")).to_contain_text("교체 준비")
        ui("test").click()
        expect(ui("apply")).to_be_enabled()
        shot("ca-trial")
        ui("trust").select_option("system")
        expect(ui("apply")).to_be_disabled()
        ui("trust").select_option("pem")
        test_apply(1)
        expect(ui("list")).to_contain_text("교체 준비")
        expect(ui("audit")).to_contain_text("기관 연결 적용")
        shot("ca-applied")
        wrong = root()
        upload(wrong.pem)
        fingerprint(wrong)
        ui("test").click()
        expect(ui("report")).to_contain_text("기존 설정은 유지")
        expect(ui("apply")).to_be_disabled()
        expect(ui("title")).to_contain_text("1판")
        shot("ca-retained")
        upload(peer.b.pem)
        fingerprint(peer.b)
        ui("name").fill("기록관리시스템 갱신")
        test_apply(2)
        expect(ui("list")).not_to_contain_text("교체 준비")
        peer.reboot()
        page.reload()
        fingerprint(peer.b)
        ui("versions").click()
        button = ui("history").get_by_role("button", name="1판 불러오기", exact=False)
        expect(button).to_be_visible()
        shot("ca-history")
        button.click()
        fingerprint(peer.a)
        expect(ui("apply")).to_be_disabled()
        expect(ui("name")).to_have_value("기록관리시스템")
        test_apply(3)
        peer.reboot()
        page.reload()
        expect(ui("title")).to_have_text("기록관리시스템 · 3판")
        fingerprint(peer.a)
        expect(ui("audit")).to_contain_text("기관 연결 적용 (3판)")
        shot("ca-restored")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        shot("ca-mobile")

    office_browser(lab, tmp_path, exercise)


def test_mcp_tls(lab, peer):
    c, _, _, _, _, _, draft = lab
    peer.serve(peer.a, "catalog.internal")
    cfg = dict(
        draft("archive"),
        profile="catalog",
        endpoint="https://catalog.internal/mcp",
        search_tool="catalog_search",
        search_param="phrase",
        trust=trust(peer.a),
    )
    assert not post(c, "office.test", config=dict(cfg, trust=trust(root())), query="시험")["ok"]
    assert not peer.seen
    item = apply(c, cfg)
    assert user(c, "search", item, query="회의")["records"][0]["body"] == "합성 자료"
    assert peer.seen.count("tools/call") == 2 and set(peer.names) == {"catalog.internal"}


def test_restoration_rechecks_installation(lab, peer, tmp_path):
    c, _, _, _, _, _, draft = lab
    cfg = draft("archive")
    first = apply(c, cfg)
    second = apply(c, dict(cfg, trust=trust(peer.b)), first)
    previous = post(c, "office.restore", second, version=1)
    assert previous["trust"] == {"mode": "server"}
    assert previous["certificates"][0]["fingerprint"] == peer.a.fingerprint
    # A changed installation may never silently restore a superseded trust source.
    (tmp_path / "installation.pem").write_text(peer.b.pem)
    peer.reboot()
    (latest,) = post(c, "office.list")["items"]
    assert latest["blocked"] and latest["revision"] > second["revision"]
    post(c, "office.restore", latest, version=1, status=409)
    with c.web.db() as db:
        for table in ("galpi_connectors", "galpi_connector_history", "galpi_market_events"):
            rows = str(db.execute("SELECT * FROM " + table).fetchall())
            assert FIRST not in rows and "private.token" not in rows and "PRIVATE KEY" not in rows
