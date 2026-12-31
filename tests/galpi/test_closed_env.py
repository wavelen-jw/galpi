"""Offline startup checks. Never read the test runner's provider configuration."""
import json
import os
import socket

import pytest

from galpi.closed_env import enabled, validate_environment


@pytest.fixture
def closed(monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("startup validation must not contact the network")

    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(os, "environ", dict(GALPI_CLOSED_MODE="1", GALPI_CONNECTORS_MODE="closed"))
    return os.environ


def test_default_and_public_installation_are_unchanged(closed):
    closed.clear()
    closed.update(GALPI_ACCOUNT_DELIVERY="gmail", OPENAI_API_KEY="dummy", UPSTAGE_API_KEY="dummy")
    assert not enabled()
    assert validate_environment() is None
    closed["GALPI_CLOSED_MODE"] = "0"
    assert not enabled()
    assert validate_environment() is None


@pytest.mark.parametrize("flag", ["", "true", "no", "2", "1 ", " 0"])
def test_never_guess_mode(closed, flag):
    closed["GALPI_CLOSED_MODE"] = flag
    for check in (enabled, validate_environment):
        with pytest.raises(ValueError, match="^invalid_GALPI_CLOSED_MODE$"):
            check()


@pytest.mark.parametrize("mode", [None, "", "public", "Closed"])
def test_requires_connector_boundary_even_for_institution_login(closed, mode):
    closed["GALPI_AUTH_MODE"] = "institution"
    closed.pop("GALPI_CONNECTORS_MODE")
    if mode is not None:
        closed["GALPI_CONNECTORS_MODE"] = mode
    with pytest.raises(ValueError, match="^closed_requires_GALPI_CONNECTORS_MODE$"):
        validate_environment()


@pytest.mark.parametrize("name", [
    "OPENAI_API_KEY", "UPSTAGE_API_KEY", "OPENROUTER_API_KEY", "CHATNEXT_APPROVED_KEY_FILE",
    "GALPI_GEMMA_KEY_FILE", "GALPI_INKLING_KEY_FILE", "GALPI_INKLING_ACCOUNTS", "GALPI_INKLING_ROUTE",
    "CHATNEXT_LOCAL_URL", "GALPI_WEB_SEARCH_URL", "GALPI_WEB_SEARCH_TOKEN",
    "GALPI_COLLECTION_WORKS_FILE", "GALPI_COLLECTION_IMAP_FILE", "GALPI_LIVE_SOURCES_FILE",
    "GALPI_EMBED_API_URL", "GALPI_EMBED_API_TOKEN_FILE",
])
def test_reject_provider_and_credential_fallbacks_without_disclosing_values(closed, name):
    closed[name] = "/not-a-real-path/confidential-example"
    with pytest.raises(ValueError, match=f"^closed_conflict:{name}$"):
        validate_environment()


def test_all_conflicts_are_reported_even_for_empty_search_url(closed):
    closed.update(GALPI_ACCOUNT_DELIVERY="gmail", GALPI_WEB_SEARCH_URL="", CHATNEXT_EMBED_DEVICE="api")
    with pytest.raises(ValueError) as error:
        validate_environment()
    assert str(error.value) == "closed_conflict:GALPI_WEB_SEARCH_URL,CHATNEXT_EMBED_DEVICE,GALPI_ACCOUNT_DELIVERY"


@pytest.mark.parametrize("delivery", ["smtp", "smtp-otp"])
def test_approved_relay_without_public_fallback(closed, delivery):
    closed["GALPI_ACCOUNT_DELIVERY"] = delivery
    for host in ("smtp.issuer.internal", "192.168.4.8", "fc00::1", "127.0.0.1", "localhost"):
        closed["GALPI_SMTP_HOST"] = host
        assert validate_environment() is None
    closed["GALPI_SMTP_HOST"] = "mail.agency.example"
    with pytest.raises(ValueError, match="^closed_conflict:GALPI_SMTP_HOST$"):
        validate_environment()
    closed["GALPI_CLOSED_SMTP_HOST"] = "mail.agency.example"
    assert validate_environment() is None
    closed["GALPI_SMTP_HOST"] = "other.agency.example"
    with pytest.raises(ValueError, match="^closed_conflict:GALPI_SMTP_HOST$"):
        validate_environment()


@pytest.mark.parametrize("host", [
    "", "SMTP.GMAIL.COM.", "smtp-relay.gmail.com", "smtp.googlemail.com",
    "8.8.8.8", "::ffff:8.8.8.8", "0x08080808", "relay:465", "smtp://private.internal",
])
def test_public_mail_and_invalid_hosts_cannot_be_approved(closed, host):
    closed.update(GALPI_ACCOUNT_DELIVERY="smtp-otp", GALPI_SMTP_HOST=host, GALPI_CLOSED_SMTP_HOST=host)
    with pytest.raises(ValueError, match="^closed_conflict:GALPI_SMTP_HOST$"):
        validate_environment()


def test_local_search_and_institution_mcp_keep_existing_private_policy(closed, tmp_path):
    from galpi.connector_config import Configuration

    assert enabled()
    assert validate_environment() is None
    assert not Configuration().internet_defaults
    manifest = tmp_path / "connectors.json"
    url = "https://archive.internal/mcp"
    manifest.write_text(json.dumps(dict(routes=[dict(endpoint=url, ip="10.10.10.10")])))
    manifest.chmod(0o600)
    closed.update(GALPI_AUTH_MODE="institution", GALPI_ACCOUNT_DELIVERY="screen",
                  GALPI_CONNECTORS_FILE=str(manifest), CHATNEXT_EMBEDDING="lexical")
    assert validate_environment() is None
    policy = Configuration()
    assert policy.network.internal(url)
    assert not policy.network.allow_public
    manifest.write_text(json.dumps(dict(allow_public=True)))
    with pytest.raises(ValueError, match="invalid_GALPI_CONNECTORS_FILE"):
        Configuration()
