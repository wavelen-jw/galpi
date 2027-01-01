"""Enforce Galpi access at the boundary of Onedit's native live endpoint.

Onedit alone owns the transport, including admission, sequencing, queues,
message encoding, disconnects and acknowledgments. The proxy binds an
upstream handle to a Galpi session and never inspects editor traffic.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import re
from time import monotonic

import httpx
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect
from starlette.responses import Response, StreamingResponse

from . import live_channels
from .backend.store import digest
from .team_access import require


@asynccontextmanager
async def attached(link):
    if not link or not link.native_live_https:
        yield
        return
    async with httpx.AsyncClient(trust_env=False, timeout=20,
                                 limits=httpx.Limits(max_connections=160)) as client:
        link.live_http = client
        try:
            yield
        finally:
            await asyncio.gather(*(binding.release(link) for binding in list(link.channels.values())))
            link.live_http = None


class Binding:
    """Only authorization state. No editor or transport state is kept here."""

    def __init__(self, endpoint, path, key, cookie, browser, check):
        self.endpoint, self.path, self.key = endpoint, path, key
        self.cookie, self.browser, self.check = cookie, browser, check
        self.shared: live_channels.Channel | None = None
        self.stream = False
        self.last_access = monotonic()
        self.watcher: asyncio.Task | None = None

    async def watch(self, link, guest):
        try:
            await link.watch_live(self.check, guest, lambda: monotonic() - self.last_access > 30)
        except (HTTPException, OSError, httpx.HTTPError):
            pass
        finally:
            await self.release(link)

    def available(self, link):
        # Shared leases are checked in the database by check() itself.
        return self.shared is not None or link.channels.get(self.key) is self

    async def release(self, link, *, notify=True):
        if self.shared is not None:
            if not await asyncio.to_thread(self.shared.retire):
                return
        elif link.channels.get(self.key) is self:
            del link.channels[self.key]
        else:
            return
        if self.watcher and self.watcher is not asyncio.current_task():
            self.watcher.cancel()
            await asyncio.gather(self.watcher, return_exceptions=True)
        if notify:
            try:
                await asyncio.wait_for(link.live_http.post(
                    self.endpoint + self.path, content=b"",
                    headers={"Origin": self.endpoint, "X-Galpi-Live": "close",
                             "X-Galpi-Channel": self.key}), 2)
            except (httpx.HTTPError, OSError):
                pass  # Never retry a POST. Onedit also expires abandoned handles.


async def body(req, limit):
    length = req.headers.get("content-length", "0")
    require(length.isdecimal() and 0 <= int(length) <= limit, 413)
    try:
        data = await asyncio.wait_for(req.body(), 10)
    except ClientDisconnect:
        raise HTTPException(400) from None
    except TimeoutError:
        raise HTTPException(408) from None
    require(len(data) == int(length), 400)
    return data


def response(upstream):
    # No forwarding of cookies, internal redirects, diagnostic bodies or arbitrary headers.
    headers = {name: upstream.headers[name] for name in ("x-galpi-close", "x-galpi-live")
               if name in upstream.headers}
    return Response(upstream.content if upstream.status_code == 200 else b"",
                    status_code=upstream.status_code, headers=headers,
                    media_type="application/octet-stream")


class AuthorizedStream(StreamingResponse):
    """Pass opaque chunks through without buffering or interpreting records."""

    def __init__(self, upstream, link, binding):
        self.upstream = upstream
        self.link = link
        self.binding = binding
        super().__init__(self.chunks(), media_type="application/octet-stream", headers={
            "X-Galpi-Live": "stream", "Cache-Control": "no-store, no-transform",
            "X-Accel-Buffering": "no",
        })

    async def chunks(self):
        try:
            async for chunk in self.upstream.aiter_raw():
                await self.binding.check()
                if not self.binding.available(self.link):
                    return
                yield chunk
        except (HTTPException, httpx.HTTPError, OSError):
            # A truncated stream is a failed read to Onedit. Never forge an ACK.
            await self.binding.release(self.link)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.upstream.aclose()


async def enter(link, req, room):
    from .team_link import COOKIE

    guest, grant = link.live_grant(req, room)
    trace = link.entry_trace(grant["sid"])
    status = 503
    try:
        data = await body(req, 8192)
        try:
            first = json.loads(data.decode())
        except (ValueError, RecursionError):
            raise HTTPException(400) from None
        require(isinstance(first, dict) and first.get("type") == "enter", 403)
        grant, check, guest_seat = link.verify_live_ticket(req, room, first, guest, grant)
        await check()
        endpoint = link.endpoint(room)
        headers = {"Origin": endpoint, "X-Galpi-Live": "enter"}
        offered = req.headers.getlist("x-galpi-batch") == ["1"]
        if offered:
            headers["X-Galpi-Batch"] = "1"
            if req.headers.getlist("x-galpi-stream") == ["1"]:
                headers["X-Galpi-Stream"] = "1"
        upstream = await link.live_http.post(endpoint + req.url.path, headers=headers, content=data)
        if upstream.status_code != 201:
            status = upstream.status_code
            return response(upstream)
        key = upstream.headers.get("x-galpi-channel", "")
        require(re.fullmatch("[a-f0-9]{64}", key) and key not in link.channels, 502)
        cookie = "__Host-galpi-guest-" + room if guest_seat else COOKIE
        binding = Binding(endpoint, req.url.path, key, cookie, digest(req.cookies[cookie].encode()), check)
        reply = {"X-Galpi-Channel": key}
        if offered and upstream.headers.get("x-galpi-batch") == "1":
            reply["X-Galpi-Batch"] = "1"
            if "X-Galpi-Stream" in headers and upstream.headers.get("x-galpi-stream") == "1":
                reply["X-Galpi-Stream"] = "1"
                binding.stream = True
        if link.shared_channels:
            binding.shared = await asyncio.to_thread(live_channels.register, link, binding, grant, guest_seat)
            binding.check = binding.shared.check
        else:
            link.channels[key] = binding
        try:
            await binding.check()
        except BaseException:
            await binding.release(link)
            raise
        if not binding.shared:
            binding.watcher = asyncio.create_task(binding.watch(link, guest_seat))
        status = 201
        return Response(status_code=201, headers=reply)
    except HTTPException as exc:
        status = exc.status_code
        raise
    finally:
        if link.store.ops.enabled:
            link.store.ops.record("live.https.ready" if status == 201 else "live.https.upstream",
                                  trace=trace, status=200 if status == 201 else status)


async def forward(link, req, room):
    require(req.method == "POST" and not req.url.query, 404)
    require(req.headers.getlist("origin") == [link.config.editor], 403)
    require(link.live_http is not None, 503)
    action = req.headers.get("x-galpi-live")
    if action == "enter":
        return await enter(link, req, room)
    key = req.headers.get("x-galpi-channel")
    if link.shared_channels:
        binding = await asyncio.to_thread(live_channels.lookup, link, req, room, key)
    else:
        binding = link.channels.get(key)
    if binding is None:
        if action == "close":
            return Response(status_code=204)
        raise HTTPException(410, "team_unavailable")
    require(binding.path == req.url.path and
            binding.browser == digest(req.cookies.get(binding.cookie, "").encode()), 403)
    if action == "close":
        await binding.release(link)
        return Response(status_code=204)

    require(action in ("text", "binary", "batch", "poll"), 400)
    data = await body(req, 0 if action == "poll" else 16 << 20)
    headers = {"Origin": binding.endpoint, "X-Galpi-Channel": key, "X-Galpi-Live": action}
    if "x-galpi-seq" in req.headers:
        headers["X-Galpi-Seq"] = req.headers["x-galpi-seq"]
    try:
        await binding.check()
        require(binding.available(link), 410)
        binding.last_access = monotonic()
        url = binding.endpoint + binding.path
        if action == "poll" and binding.stream and req.headers.getlist("x-galpi-stream") == ["1"]:
            headers.update({"X-Galpi-Stream": "1", "Accept-Encoding": "identity"})
            request = link.live_http.build_request("POST", url, headers=headers, content=data)
            upstream = await link.live_http.send(request, stream=True)
            if upstream.status_code == 200 and upstream.headers.get("x-galpi-live") == "stream":
                return AuthorizedStream(upstream, link, binding)
            try:
                await upstream.aread()
            finally:
                await upstream.aclose()
        else:
            upstream = await link.live_http.post(url, headers=headers, content=data)
        if upstream.status_code in (401, 403, 410):
            await binding.release(link, notify=False)
        elif upstream.status_code == 200:
            # A poll may have waited while the document or session was revoked.
            await binding.check()
            require(binding.available(link), 403)
            if upstream.headers.get("x-galpi-close") == "1000":
                await binding.release(link, notify=False)
        return response(upstream)
    except HTTPException:
        await binding.release(link)
        raise
