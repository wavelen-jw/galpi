"""Permission, temporary availability and revocation are separate states."""
import asyncio
import json
import socket
from unittest.mock import MagicMock, Mock

import httpx
import pytest

from galpi import connector_network as network, live
from galpi.connector_config import Configuration
from galpi.connectors import Registry
from tests.galpi.test_accounts import browsers
from tests.galpi.test_connector_admin import get_api, operator, post, save
from tests.galpi.test_connector_config import ENTRY, ROUTE, URL, remote, settings
from tests.galpi.test_connector_use import setup, user
from tests.galpi.test_website import site


@pytest.mark.parametrize("mode", ["default", "closed", "institution"])
def test_default_never_checks_external_connectivity(operator, monkeypatch, mode):
    monkeypatch.delenv("GALPI_CONNECTORS_FILE")
    if mode == "closed":
        monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    if mode == "institution":
        monkeypatch.setenv("GALPI_AUTH_MODE", "institution")
    reg = Registry(operator.web)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("unexpected DNS"))
    monkeypatch.setattr(reg, "_active_addresses", lambda: pytest.fail("started public monitor"))
    assert not reg.network.allow_public
    address = get_api()["endpoint"]
    with pytest.raises(ValueError, match="invalid_endpoint"):
        live.LiveSource(name="desk", description="확인", owner="test", workspace="",
                        destination="fixture", endpoint=address)

    async def check():
        async with reg.monitor():
            await reg.network.check([address])
            await asyncio.sleep(0)

    asyncio.run(check())
    with pytest.raises(ValueError, match="invalid_endpoint"):
        reg.network.transport(address)


def test_unset_switch_skips_public_declarations_and_live_bindings(operator, settings, remote, tmp_path, monkeypatch):
    c = operator
    manifest = tmp_path/"mixed.json"
    declared = [get_api(key="public", auto_enable=True, test_query="public"),
                dict(ENTRY, auto_enable=True, test_query="internal")]
    manifest.write_text(json.dumps(dict(routes=[ROUTE], connectors=declared)))
    manifest.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(manifest))
    c.web.connectors = Registry(c.web)
    assert not post(c, "list")["allow_public"]
    item, = user(c, "list")["items"]
    assert item["host"] == "directory.internal" and len(remote) == 1
    uid = c.headers["X-Galpi-Workspace"]
    binding = dict(account=uid, name="desk", description="확인", models=["luna"], endpoint=URL)
    path = tmp_path/"live.json"
    path.write_text(json.dumps([binding, dict(binding, name="public", endpoint=declared[0]["endpoint"])]))
    monkeypatch.setenv("GALPI_LIVE_SOURCES_FILE", str(path))
    source, = live.configured(c.web.models)
    assert source.name == "desk"
    monkeypatch.delenv("GALPI_CONNECTORS_FILE")
    assert not live.configured(c.web.models)


def test_tls_probe_uses_only_pinned_public_ip_and_original_host(monkeypatch):
    policy = network.NetworkPolicy([ROUTE], True, None)
    address = "https://api.example.org:8443/list?q=private"
    resolver = Mock(return_value=[(socket.AF_INET, 1, 6, "", ("93.184.216.34", 8443))])
    dial, tls = MagicMock(), MagicMock()
    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    monkeypatch.setattr(socket, "create_connection", dial)
    monkeypatch.setattr(httpx, "create_ssl_context", lambda *, trust_env: tls)
    asyncio.run(policy.check([URL, address, "https://api.example.org:8443/other"]))
    resolver.assert_called_once_with("api.example.org", 8443, type=socket.SOCK_STREAM)
    dial.assert_called_once_with(("93.184.216.34", 8443), timeout=3)
    tls.wrap_socket.assert_called_once_with(dial.return_value.__enter__.return_value, server_hostname="api.example.org")
    assert not tls.wrap_socket.return_value.__enter__.return_value.method_calls
    resolver.return_value.append((socket.AF_INET, 1, 6, "", ("10.0.0.1", 8443)))
    asyncio.run(policy.check([URL, address]))
    assert policy.offline(address) and not policy.offline(URL)
    with pytest.raises(ValueError, match="public_offline"):
        policy.transport(address)
    assert dial.call_count == 1 and resolver.call_count == 2


def test_outage_preserves_grants_and_does_not_probe_paused_or_internal(operator, monkeypatch):
    c = operator
    reg = c.web.connectors
    active, calls = setup(c)
    token = user(c, "search", active, query="one")["records"][0]["token"]
    save(c, get_api(endpoint="https://disabled.example.org/docs"))
    probe = Mock(return_value=False)
    monkeypatch.setattr(network, "_handshake", probe)
    asyncio.run(reg.network.check(reg._active_addresses()))
    probe.assert_called_once_with(b"example.org")
    affected = user(c, "list", tokens=[token])
    assert affected == dict(items=[], offline=True, valid=[token])
    assert user(c, "list", model="solar") == dict(items=[])
    user(c, "search", active, query="must not replay", status=503)
    item = next(r for r in post(c, "list")["items"] if r["id"] == active["id"])
    assert item["offline"] and item["enabled"] and item["tested"]
    probe.return_value = True
    asyncio.run(reg.network.check(reg._active_addresses()))
    restored, = user(c, "list")["items"]
    assert restored["revision"] == active["revision"] and len(calls) == 1
    user(c, "read", restored, token=token)
    assert len(calls) == 2
    post(c, "pause", active)
    asyncio.run(reg.network.check(reg._active_addresses()))
    assert probe.call_count == 2 and not user(c, "list", tokens=[token])["valid"]


def test_failed_connection_is_local_to_one_origin_and_http_errors_are_distinct(operator, monkeypatch):
    c = operator
    active, _ = setup(c)
    reg = c.web.connectors
    reg.transport = lambda _: httpx.MockTransport(lambda req: httpx.Response(503))
    user(c, "search", active, query="service error", status=502)
    assert user(c, "list")["items"]
    reg.transport = Mock(side_effect=socket.gaierror("no route"))
    user(c, "search", active, query="unreachable", status=503)
    assert user(c, "list")["offline"]
    probe = Mock(side_effect=lambda origin: origin != b"example.org")
    monkeypatch.setattr(network, "_handshake", probe)
    other = "https://second.example.org/docs"
    asyncio.run(reg.network.check([active["endpoint"], other]))
    assert reg.network.offline(active["endpoint"]) and not reg.network.offline(other)
    assert not reg.network.offline("https://example.org:8443/")
    assert reg.transport.call_count == 1


def test_live_binding_obeys_the_same_temporary_gate(operator, monkeypatch):
    from galpi.skills import Scope

    c = operator
    address = get_api()["endpoint"]
    source = live.LiveSource(name="desk", description="확인", owner="test", workspace="",
                             destination="fixture", endpoint=address)
    c.web.connectors.store.live_sources = (source,)
    reg = Registry(c.web)
    assert reg._active_addresses() == [address]
    probe = Mock(return_value=False)
    monkeypatch.setattr(network, "_handshake", probe)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("external DNS"))
    scope = Scope("test", "", "fixture", 0, False, False)
    asyncio.run(reg.network.check(reg._active_addresses()))
    with pytest.raises(ValueError, match="live_source_unavailable"):
        source.search(scope, "private")
    probe.return_value = True
    asyncio.run(reg.network.check(reg._active_addresses()))
    transport = Mock(return_value=httpx.MockTransport(lambda req: httpx.Response(200, json={"records": []})))
    monkeypatch.setattr(reg.network, "transport", transport)
    assert source.search(scope, "new request") == []
    transport.assert_called_once_with(address)


def test_closed_modes_never_accept_opt_in(tmp_path, monkeypatch):
    path = tmp_path/"public.json"
    path.write_text('{"allow_public":true}')
    path.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(path))
    for name, value in (("GALPI_AUTH_MODE","institution"), ("GALPI_CONNECTORS_MODE","closed")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match="^invalid_GALPI_CONNECTORS_FILE:routes$"):
            Configuration()
        monkeypatch.delenv(name)
