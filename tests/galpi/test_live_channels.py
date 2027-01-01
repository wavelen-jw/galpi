"""Loopback peer and synthetic Galpi users on one disposable PostgreSQL primary."""

import asyncio

import httpx
import pytest

from galpi import live_channels, team_link
from tests.galpi.test_live_proxy import browsers, enter, panel_host, proxy, site, API


@pytest.fixture
def switched(proxy, panel_host, monkeypatch):
    host = panel_host
    monkeypatch.setenv("GALPI_LIVE_SHARED", "1")
    monkeypatch.setattr(host.link, "shared_channels", True)
    key = enter(proxy, "1", "1")
    second = team_link.configured(host.a.web)
    second.native_live_https, second.live_http = True, proxy[1]
    monkeypatch.setattr(host.a.web, "team_link", second)
    assert not host.link.channels and not second.channels
    return key


def test_other_web_recovers_without_ticket_replay(switched, proxy, panel_host, monkeypatch):
    post, peer = proxy
    host = panel_host
    assert post("poll", switched, 1, cookie="").status_code == 403
    assert post("close", switched, room="b" * 36).status_code == 403
    assert post("poll", switched, 1, stream="1").status_code == 204
    assert peer.requests[-1].headers["x-galpi-stream"] == "1"
    with host.link.store.db() as db:
        row = db.execute("SELECT * FROM editor_transient WHERE sid LIKE '!live.%'").fetchone()
        assert row and not row["ticket"] and not row["cookie"]
        for secret in [switched, host.b.cookies.get(team_link.COOKIE), host.room, "ws-key"]:
            assert secret not in str(tuple(row))
    assert post("binary", switched, 1, content=b"synthetic").status_code == 204
    monkeypatch.setattr(host.a.web, "team_link", host.link)
    assert post("close", switched).status_code == 204
    assert post("poll", switched, 2).status_code == 410
    assert peer.actions == ["enter", "poll", "binary", "close"]


def test_other_web_refuses_expired_channel(switched, proxy, monkeypatch):
    post, peer = proxy
    stamp = live_channels.ms()
    monkeypatch.setattr(live_channels, "ms", lambda: stamp + live_channels.IDLE_MS)
    assert post("binary", switched, 1, content=b"late").status_code == 410
    assert peer.actions == ["enter"]


@pytest.mark.parametrize("close", [False, True])
def test_close_or_revoke_during_cross_node_poll(switched, proxy, panel_host, monkeypatch, close):
    post, peer = proxy
    host = panel_host
    grant = host.b.get(API).json()[0]["grantId"]

    async def pending(request):
        monkeypatch.setattr(host.a.web, "team_link", host.link)
        if close:
            assert (await asyncio.to_thread(post, "close", switched)).status_code == 204
        else:
            r = await asyncio.to_thread(host.a.put, host.path + "/members/" + grant, json={"action":"remove"})
            assert r.is_success
        return httpx.Response(200, content=b"private")

    peer.reply = pending
    response = post("poll", switched, 1)
    assert response.status_code == 403 and b"private" not in response.content
    assert post("text", switched, 2, content=b"late").status_code == 410
    assert peer.actions == ["enter", "poll", "close"]


def test_uncertain_shared_write_still_sent_once(switched, proxy):
    post, peer = proxy

    async def timeout(request):
        raise httpx.ReadTimeout("lost acknowledgement", request=request)

    peer.reply = timeout
    assert post("binary", switched, 1, content=b"once").status_code == 503
    assert peer.actions == ["enter", "binary"]


def test_changed_peer_is_not_a_route_to_old_channel(switched, proxy, panel_host, monkeypatch):
    post, peer = proxy
    monkeypatch.setattr(panel_host.a.web.team_link, "nodes", {})
    assert post("binary", switched, 1, content=b"private").status_code == 503
    assert peer.actions == ["enter"]


def test_busy_peer_renews_only_once_across_nodes(switched, proxy, panel_host, monkeypatch):
    post, _ = proxy
    host = panel_host
    stamp = live_channels.ms()
    observed = []

    async def refresh(link, current, guest):
        observed.append(current["sid"])

    monkeypatch.setattr(team_link.Link, "refresh_due", lambda *_: True)
    monkeypatch.setattr(team_link.Link, "refresh_live", refresh)
    monkeypatch.setattr(live_channels, "ms", lambda: stamp + 15_000)
    assert post("poll", switched, 1).status_code == 204
    monkeypatch.setattr(host.a.web, "team_link", host.link)
    assert post("poll", switched, 2).status_code == 204
    assert observed == ["editor"]
    monkeypatch.setattr(live_channels, "ms", lambda: stamp + 35_000)
    assert post("poll", switched, 3).status_code == 204


def test_replaced_credential_does_not_inherit_live_channel(switched, proxy, panel_host):
    post, peer = proxy
    with panel_host.link.store.db() as db:
        db.execute("UPDATE team_connections SET credential='new'")
    assert post("binary", switched, 1, content=b"replacement").status_code == 403
    assert peer.actions == ["enter", "close"]


def test_revoke_shared_guest_does_not_fall_back_to_account(proxy, panel_host, monkeypatch):
    import json
    from galpi.backend.store import digest

    post, peer = proxy
    host = panel_host
    guest_cookie = "__Host-galpi-guest-" + host.room + "=synthetic-browser"
    with host.link.store.db() as db:
        doc, owner = db.execute(
            """SELECT r.doc,m.grant_id FROM team_rooms r JOIN team_docs d ON d.id=r.doc
               JOIN team_members m ON m.team=d.team WHERE m.role='owner' AND r.room=?""",
            (host.room,),
        ).fetchone()
        guest = dict(browser=digest(b"synthetic-browser"), ticket=digest(b"guest-ticket"),
                     room=host.room, until=live_channels.ms()+3600000)
        state = dict(grant=owner, hash="fixture", expires=None, sessions={"guest-session": guest})
        db.execute("INSERT INTO settings VALUES(?,?)", ("galpi.guest." + doc, json.dumps(state)))
    monkeypatch.setattr(host.link, "shared_channels", True)
    response = post("enter", cookie=guest_cookie, content=b'{"type":"enter","ticket":"guest-ticket"}')
    assert response.status_code == 201
    assert post("poll", peer.channel, 1, cookie=guest_cookie).status_code == 204
    assert post("text", peer.channel, 1, content=b"wrong session").status_code == 403
    with host.link.store.db() as db:
        db.execute("DELETE FROM settings WHERE name=?", ("galpi.guest." + doc,))
    assert post("text", peer.channel, 1, cookie=guest_cookie, content=b"revoked").status_code == 403
    assert peer.actions == ["enter", "poll", "close"]
