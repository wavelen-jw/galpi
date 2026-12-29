"""Galpi authorizes live HTTP requests. Onedit owns the transport protocol."""

import asyncio
import json
import secrets

import httpx
import pytest

from galpi.backend.store import digest
from galpi.team_link import COOKIE
from tests.galpi.test_teams import API, browsers, panel_host, site
from tests.galpi.test_website import FRAME, HOST

ENTER = {"type": "enter", "ticket": "ws-key"}


def redeem(host, client, sid):
    ticket = host.join(client, sid).json()["ticket"]
    assert client.post(FRAME + "/link/open", data={"ticket": ticket}).is_success
    response = client.post(
        FRAME + "/r/" + host.room + "/shared/redeem",
        headers={"origin": FRAME, "X-Onedit-Room": "1", "Authorization": "Bearer embed"},
        json={"sessionId": sid, "origin": HOST},
    )
    assert response.content == host.first


class Peer:
    """Private upstream, with no frame parser, sequence counter or queue."""

    def __init__(self, host):
        self.endpoint = host.link.endpoint(host.room)
        self.url = self.endpoint + "/r/" + host.room + "/live"
        self.channel = secrets.token_hex(32)
        self.requests = []
        self.reply = None

    def build_request(self, method, url, *, content, headers):
        return httpx.Request(method, url, content=content, headers=headers)

    async def post(self, url, *, content, headers):
        return await self.send(self.build_request("POST", url, content=content, headers=headers), stream=False)

    async def send(self, req, *, stream):
        self.requests.append(req)
        assert req.method == "POST" and str(req.url) == self.url and req.headers["origin"] == self.endpoint
        assert "cookie" not in req.headers and "authorization" not in req.headers
        action = req.headers["x-galpi-live"]
        assert stream == (action == "poll" and req.headers.get("x-galpi-stream") == "1")
        if action == "close":
            return httpx.Response(204)
        if self.reply:
            return await self.reply(req)
        if action == "enter":
            opened = {"X-Galpi-Channel": self.channel}
            if req.headers.get("x-galpi-batch") == "1":
                opened["X-Galpi-Batch"] = "1"
                if req.headers.get("x-galpi-stream") == "1":
                    opened["X-Galpi-Stream"] = "1"
            return httpx.Response(201, headers=opened)
        return httpx.Response(204)

    @property
    def actions(self):
        return [req.headers["x-galpi-live"] for req in self.requests]


@pytest.fixture
def proxy(panel_host, site, monkeypatch):
    host = panel_host
    # Share the fixture loop without starting a second app lifespan.
    monkeypatch.setattr(host.b, "portal", site.portal)
    monkeypatch.setattr(host.link, "native_live_https", True)
    redeem(host, host.b, "editor")
    peer = Peer(host)
    monkeypatch.setattr(host.link, "live_http", peer)

    def post(action, channel=None, seq=None, *, room=host.room, origin=FRAME,
             cookie=None, batch=None, stream=None, content=b""):
        headers = {"origin": origin, "x-galpi-live": action, "content-type": "application/octet-stream"}
        if batch:
            headers["x-galpi-batch"] = batch
        if stream:
            headers["x-galpi-stream"] = stream
        if channel is not None:
            headers["x-galpi-channel"] = channel
        if seq is not None:
            headers["x-galpi-seq"] = str(seq)
        if cookie is not None:
            headers["cookie"] = cookie
        response = host.b.post(FRAME + "/r/" + room + "/live", headers=headers, content=content)
        assert "no-store" in response.headers["cache-control"]
        return response

    return post, peer


def enter(proxy, batch=None, stream=None):
    post, peer = proxy
    body = json.dumps(ENTER, indent=2).encode()
    response = post("enter", content=body, batch=batch, stream=stream)
    assert response.status_code == 201 and not response.content
    assert peer.requests[-1].content == body
    assert response.headers["x-galpi-channel"] == peer.channel
    assert response.headers.get("x-galpi-batch") == batch
    assert response.headers.get("x-galpi-stream") == stream
    return peer.channel


def test_transparent_data_and_explicit_close(proxy, panel_host):
    post, peer = proxy
    channel = enter(proxy, "1")
    assert channel in panel_host.link.channels
    for kind, data in [
        ("text", '{"type":"cursor", "name":"가"}'.encode()),
        ("binary", b"\x00\xffdelta"),
        ("batch", b"\xffopaque upstream payload"),
    ]:
        assert post(kind, channel, 37, content=data).status_code == 204
        req = peer.requests[-1]
        assert req.headers["x-galpi-live"] == kind
        assert req.headers["x-galpi-channel"] == channel and req.headers["x-galpi-seq"] == "37"
        assert req.content == data

    assert post("poll", channel, 55).status_code == 204

    async def reply(req):
        assert req.headers["x-galpi-seq"] == "56" and req.headers["x-galpi-channel"] == channel
        return httpx.Response(200, content=b"\xffserver bytes", headers={
            "X-Galpi-Live": "batch", "Set-Cookie": "upstream=private", "X-Private": "local",
        })

    peer.reply = reply
    response = post("poll", channel, 56)
    assert response.status_code == 200 and response.headers["x-galpi-live"] == "batch"
    assert response.content == b"\xffserver bytes"
    assert "x-private" not in response.headers
    assert "upstream=private" not in response.headers.get("set-cookie", "")
    assert post("close", channel).status_code == 204
    assert channel not in panel_host.link.channels
    assert post("close", channel).status_code == 204
    assert post("poll", channel, 57).status_code == 410
    assert peer.actions == ["enter", "text", "binary", "batch", "poll", "poll", "close"]


@pytest.mark.parametrize("has_data", [False, True])
def test_explicit_close_while_poll_is_pending(proxy, panel_host, has_data):
    post, peer = proxy
    channel = enter(proxy)

    async def pending(req):
        closed = await asyncio.to_thread(post, "close", channel)
        assert closed.status_code == 204 and peer.actions[-1] == "close"
        if has_data:
            return httpx.Response(200, headers={"X-Galpi-Live": "binary"}, content=b"after close")
        return httpx.Response(204)

    peer.reply = pending
    response = post("poll", channel, 1)
    assert response.status_code == (403 if has_data else 204)
    assert b"after close" not in response.content
    assert peer.actions == ["enter", "poll", "close"]
    assert channel not in panel_host.link.channels


def test_enter_validates_body_and_upstream_channel(proxy, panel_host):
    post, peer = proxy
    assert post("enter", content=b"[" * 3000).status_code == 400
    assert post("enter", content=b"x" * 8193).status_code == 413
    assert not peer.requests
    peer.channel = "invalid"
    response = post("enter", content=json.dumps(ENTER).encode())
    assert response.status_code == 502 and "x-galpi-channel" not in response.headers
    assert not panel_host.link.channels


def test_batch_needs_both_client_and_server_support(proxy):
    post, peer = proxy

    async def decline_or_offer_unrequested_batch(req):
        headers = {"X-Galpi-Channel": peer.channel}
        if "x-galpi-batch" not in req.headers:
            headers["X-Galpi-Batch"] = "1"
        return httpx.Response(201, headers=headers)

    peer.reply = decline_or_offer_unrequested_batch
    for offer in ("1", None):
        response = post("enter", batch=offer, content=json.dumps(ENTER).encode())
        assert peer.requests[-1].headers.get("x-galpi-batch") == offer
        assert response.status_code == 201 and "x-galpi-batch" not in response.headers
        assert post("close", peer.channel).status_code == 204


def test_channel_is_bound_to_room_and_browser(proxy, panel_host):
    post, peer = proxy
    host = panel_host
    assert post("enter", origin=HOST, content=json.dumps(ENTER).encode()).status_code == 403
    assert post("enter", cookie="", content=json.dumps(ENTER).encode()).status_code == 403
    assert post("enter", content=b'{"type":"enter","ticket":"wrong"}').status_code == 403
    assert not peer.requests
    channel = enter(proxy)
    redeem(host, host.a, "owner")
    other = COOKIE + "=" + host.a.cookies.get(COOKIE)
    assert post("poll", "0" * 64, 1).status_code == 410
    assert post("poll", channel, 1, room="f" * 36).status_code == 403
    assert post("poll", channel, 1, origin=HOST).status_code == 403
    assert post("poll", channel, 1, cookie="").status_code == 403
    assert post("poll", channel, 1, cookie=other).status_code == 403
    assert post("binary", channel, 1, cookie=other, content=b"foreign").status_code == 403
    assert post("close", channel, cookie=other).status_code == 403
    assert peer.actions == ["enter"]
    assert post("poll", channel, 1).status_code == 204
    assert post("close", channel).status_code == 204


def test_replaced_credential_blocks_write(proxy, panel_host):
    post, peer = proxy
    channel = enter(proxy)
    with panel_host.link.store.db() as db:
        db.execute("UPDATE team_connections SET credential=? WHERE credential=?",
                   (digest(b"new-ticket"), digest(ENTER["ticket"].encode())))
    assert post("binary", channel, 1, content=b"after replacement").status_code == 403
    assert "binary" not in peer.actions


def test_recheck_after_waiting_for_poll(proxy, panel_host):
    post, peer = proxy
    host = panel_host
    channel = enter(proxy)
    grant = host.b.get(API).json()[0]["grantId"]

    async def revoke_before_delivery(req):
        # Revocation takes place strictly inside the pending upstream request.
        removed = await asyncio.to_thread(host.a.put, host.path + "/members/" + grant, json={"action": "remove"})
        assert removed.is_success
        return httpx.Response(200, headers={"X-Galpi-Live": "binary"}, content=b"must not escape")

    peer.reply = revoke_before_delivery
    response = post("poll", channel, 1)
    assert response.status_code == 403 and b"must not escape" not in response.content
    assert peer.actions.count("poll") == 1
    assert post("text", channel, 1, content=b"revoked").status_code in (403, 410)
    assert "text" not in peer.actions


@pytest.mark.parametrize("revoke", [False, True])
def test_streaming_poll_rechecks_access_between_chunks(proxy, panel_host, revoke):
    post, peer = proxy
    host = panel_host
    channel = enter(proxy, batch="1", stream="1")
    # The first poll still has ordinary semantics after negotiating streaming.
    assert post("poll", channel, 1).status_code == 204
    assert "x-galpi-stream" not in peer.requests[-1].headers
    grant = host.b.get(API).json()[0]["grantId"]

    class Chunks(httpx.AsyncByteStream):
        closed = False
        revoked = False

        async def __aiter__(self):
            # HTTP chunks deliberately do not align with Onedit records.
            yield b"\x02\x00"
            if revoke:
                removed = await asyncio.to_thread(
                    host.a.put, host.path + "/members/" + grant, json={"action": "remove"}
                )
                assert removed.is_success
                self.revoked = True
            yield b"\x00\x00\x03abc" + bytes(5)

        async def aclose(self):
            self.closed = True

    chunks = Chunks()

    async def stream_reply(req):
        assert req.headers["x-galpi-stream"] == "1" and req.headers["x-galpi-seq"] == "2"
        assert req.headers["x-galpi-channel"] == channel
        return httpx.Response(200, request=req, stream=chunks, headers={
            "X-Galpi-Live": "stream", "Content-Type": "application/octet-stream",
            "Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no",
        })

    peer.reply = stream_reply
    response = post("poll", channel, 2, stream="1")
    assert response.status_code == 200 and response.headers["x-galpi-live"] == "stream"
    assert response.headers["x-accel-buffering"] == "no"
    assert "no-transform" in response.headers["cache-control"]
    assert response.content == b"\x02\x00" + (b"" if revoke else b"\x00\x00\x03abc" + bytes(5))
    assert chunks.closed and chunks.revoked == revoke
    assert peer.actions.count("poll") == 2
    assert post("close", channel).status_code == 204


def test_no_admission_on_upstream_failure(proxy, panel_host):
    post, peer = proxy
    for code in (403, 503, 409):
        async def rejected(req):
            return httpx.Response(code, headers={"X-Galpi-Close": "4009"} if code == 409 else {})

        peer.reply = rejected
        response = post("enter", content=json.dumps(ENTER).encode())
        assert response.status_code == code
        assert "x-galpi-channel" not in response.headers
        assert response.headers.get("x-galpi-close") == ("4009" if code == 409 else None)
        assert not panel_host.link.channels
    assert peer.actions == ["enter"] * 3


def test_poll_passes_upstream_close(proxy):
    post, peer = proxy
    channel = enter(proxy)

    async def closed(req):
        return httpx.Response(409, headers={"X-Galpi-Close": "4009"})

    peer.reply = closed
    response = post("poll", channel, 1)
    assert response.status_code == 409 and response.headers["x-galpi-close"] == "4009"
    assert peer.actions.count("poll") == 1
    assert post("close", channel).status_code == 204


def test_uncertain_write_is_never_replayed(proxy):
    post, peer = proxy
    channel = enter(proxy)

    async def lost_ack(req):
        raise httpx.ReadTimeout("no acknowledgement", request=req)

    peer.reply = lost_ack
    assert post("binary", channel, 1, content=b"only once").status_code == 503
    assert peer.actions.count("binary") == 1
    assert post("close", channel).status_code == 204


def test_unsupported_kit_does_not_route_http(proxy, panel_host, monkeypatch):
    post, peer = proxy
    monkeypatch.setattr(panel_host.link, "native_live_https", False)
    assert post("enter", content=json.dumps(ENTER).encode()).status_code == 404
    assert not peer.requests and not panel_host.link.channels
