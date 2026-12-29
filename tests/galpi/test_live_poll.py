"""Exercise the HTTPS editor relay with real team grants and an in-process peer."""

import asyncio
from contextlib import asynccontextmanager
import json

import pytest

from galpi import live_poll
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


@pytest.fixture
def relay(panel_host, site, monkeypatch):
    host = panel_host
    frames = []

    class Echo:
        def __init__(self):
            self.queue = asyncio.Queue()

        async def send(self, frame):
            frames.append(frame)
            await self.queue.put(frame)

        def __aiter__(self):
            return self

        async def __anext__(self):
            return await self.queue.get()

    @asynccontextmanager
    async def socket(room):
        assert room == host.room
        yield Echo()

    host.link.socket = socket

    def post(action, channel=None, seq=None, *, room=host.room, origin=FRAME, cookie=None, **body):
        headers = {"origin": origin, "x-galpi-live": action}
        if channel is not None:
            headers["x-galpi-channel"] = channel
        if seq is not None:
            headers["x-galpi-seq"] = str(seq)
        if cookie is not None:
            headers["cookie"] = cookie
        response = host.b.post(FRAME + "/r/" + room + "/live", headers=headers, **body)
        assert "no-store" in response.headers["cache-control"]
        return response

    # Share the fixture's event loop. Starting a second app lifespan would
    # also create and close a second history index on the same store.
    monkeypatch.setattr(host.b, "portal", site.portal)
    redeem(host, host.b, "editor")
    return post, frames


def enter(post):
    response = post("enter", json=ENTER)
    assert response.status_code == 201
    channel = response.headers["x-galpi-channel"]
    assert channel and channel != ENTER["ticket"] and not response.content
    return channel


def test_ordered_frames_and_close(relay, monkeypatch):
    post, frames = relay
    channel = enter(post)
    assert post("poll", channel).status_code == 409
    first = post("poll", channel, 1)
    assert first.status_code == 200 and first.headers["x-galpi-live"] == "text"
    assert first.json() == ENTER
    assert post("poll", channel, 1).status_code == 409
    with monkeypatch.context() as short:
        short.setattr(live_poll, "POLL_TIMEOUT", 0.01)
        assert post("poll", channel, 2).status_code == 204

    delta = b"\x00\xffdelta"
    cursor = '{"type":"cursor","text":"새 위치"}'.encode()
    assert post("binary", channel, 2, content=delta).status_code == 409
    assert post("text", channel, 1, json={"type": "alias", "alias": "other"}).status_code == 204
    assert post("binary", channel, 2, content=delta).status_code == 204
    assert post("binary", channel, 2, content=delta).status_code == 409
    assert post("text", channel, 3, content=cursor).status_code == 204
    for seq, kind, data in [(3, "binary", delta), (4, "text", cursor)]:
        response = post("poll", channel, seq)
        assert response.status_code == 200 and response.headers["x-galpi-live"] == kind
        assert response.content == data
    assert frames[1:] == [delta, cursor.decode()]
    assert post("close", channel).status_code == 204
    assert post("poll", channel, 5).status_code == 410


def test_channel_is_bound_to_room_and_browser(relay, panel_host):
    post, frames = relay
    host = panel_host
    assert post("enter", origin=HOST, json=ENTER).status_code == 403
    assert post("enter", cookie="", json=ENTER).status_code == 403
    assert post("enter", json=dict(ENTER, ticket="invalid")).status_code == 403
    assert not frames

    channel = enter(post)
    redeem(host, host.a, "owner")
    other = COOKIE + "=" + host.a.cookies.get(COOKIE)
    assert post("poll", seq=1).status_code == 410
    assert post("poll", "0" * 64, 1).status_code == 410
    assert post("poll", channel, 1, room="f" * 36).status_code == 403
    assert post("poll", channel, 1, origin=HOST).status_code == 403
    assert post("poll", channel, 1, cookie="").status_code == 403
    assert post("poll", channel, 1, cookie=other).status_code == 403
    assert post("binary", channel, 1, cookie=other, content=b"foreign").status_code == 403
    assert post("close", channel, cookie=other).status_code == 403
    assert post("poll", channel, 1).json() == ENTER
    assert post("close", channel).status_code == 204
    assert [json.loads(frame) for frame in frames] == [ENTER]


def test_revocation_blocks_queued_and_new_frames(relay, panel_host):
    post, frames = relay
    host = panel_host
    channel = enter(post)
    grant = host.b.get(API).json()[0]["grantId"]
    assert host.a.put(host.path + "/members/" + grant, json={"action": "remove"}).is_success
    assert post("poll", channel, 1).status_code in (403, 410)
    assert post("binary", channel, 1, content=b"revoked").status_code in (403, 410)
    assert [json.loads(frame) for frame in frames] == [ENTER]


def test_abandoned_browser_and_shutdown_release_connections(relay, panel_host, site):
    post, _ = relay
    link = panel_host.link
    channel = enter(post)

    async def abandon():
        socket = link.channels[channel]
        socket.deadline = 0
        await asyncio.wait_for(asyncio.shield(socket.task), 3)
        assert socket.closed and socket._check is None

    site.portal.call(abandon)
    assert post("poll", channel, 1).status_code == 410
    channel = enter(post)

    async def shutdown():
        async with live_poll.attached(link):
            assert channel in link.channels
        assert not link.channels

    site.portal.call(shutdown)
    assert post("poll", channel, 1).status_code == 410


def test_open_rejects_malformed_or_oversized_payloads(relay, monkeypatch):
    post, frames = relay
    assert post("enter", content=b"[" * 3000).status_code == 400
    assert post("enter", content=b"x" * 8193).status_code == 413
    monkeypatch.setattr(live_poll, "MAX_CHANNELS", 0)
    assert post("enter", json=ENTER).status_code == 503
    assert not frames
