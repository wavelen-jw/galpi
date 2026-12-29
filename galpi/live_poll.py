"""HTTPS transport for editor frames when the browser cannot upgrade to WSS.

The relay still owns admission, per-frame access checks, lease renewal and
the only upstream connection. Channels live on the serving worker and expire
on disconnect. No document bytes, handles or credentials go into an URL.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import secrets
from time import monotonic

from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect
from starlette.responses import Response

from .backend.store import digest
from .team_access import require

MAX_FRAME = 16 << 20  # Same as the public WebSocket listener.
MAX_CHANNELS = 64
IDLE = 30
POLL_TIMEOUT = 10


@asynccontextmanager
async def attached(link):
    try:
        yield
    finally:
        if link and link.channels:
            tasks = [socket.task for socket in link.channels.values()]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


class PollSocket:
    """One editor, one ordered reader and writer. Never replay an ambiguous write."""

    task: asyncio.Task
    stage: str
    entry_trace: str

    def __init__(self, req, first):
        self.url, self.headers, self.cookies = req.url, req.headers, req.cookies
        self.first = first
        self.ready = asyncio.Event()
        self.incoming = asyncio.Queue(maxsize=1)
        self.outgoing = asyncio.Queue(maxsize=1)
        self.deadline = monotonic() + IDLE
        self.closed = False
        self.writing = self.reading = False
        self.sent = self.received = 0
        self.status = 503

    async def accept(self):
        pass  # HTTP 201 is deferred until the enter frame passes admission.

    async def receive_json(self):
        first, self.first = self.first, None
        return first

    def admitted(self, check, cookie):
        self._check = check
        self.cookie = cookie
        self.browser = digest(self.cookies[cookie].encode())
        self.ready.set()

    async def validate(self):
        check = self._check
        if self.closed or check is None:
            raise HTTPException(self.status)
        await check()
        require(not self.closed, self.status)

    async def receive(self):
        return await self.incoming.get()

    async def send_text(self, text):
        await self.outgoing.put(("text", text))

    async def send_bytes(self, data):
        await self.outgoing.put(("binary", data))

    async def close(self, code):
        self.closed = True
        # Break the relay closure's reference to the browser and discard any
        # buffered frame before waking an outstanding poll.
        self._check = None
        for queue in (self.incoming, self.outgoing):
            if not queue.empty():
                queue.get_nowait()
        self.status = 403 if code in (4003, 1008) else 503
        self.ready.set()
        self.outgoing.put_nowait(None)

    async def exchange(self, req, action):
        require(self.ready.is_set() and not self.closed, 410)
        require(self.url.path == req.url.path and
                self.browser == digest(req.cookies.get(self.cookie, "").encode()), 403)
        if action == "close":
            self.closed = True
            self.task.cancel()
            return Response(status_code=204)
        seq = req.headers.get("x-galpi-seq")
        if action == "poll":
            require(not self.reading and seq == str(self.received + 1), 409)
            self.reading = True
            self.received += 1
            self.deadline = monotonic() + IDLE
            try:
                try:
                    item = await asyncio.wait_for(self.outgoing.get(), POLL_TIMEOUT)
                except TimeoutError:
                    return Response(status_code=204)
                if item is None or self.closed:
                    raise HTTPException(self.status)
                # Revocation after queueing must also stop delivery.
                await self.validate()
                kind, frame = item
                return Response(frame, media_type="application/octet-stream",
                                headers={"X-Galpi-Live": kind})
            finally:
                self.reading = False
        require(action in ("text", "binary"), 400)
        require(not self.writing and seq == str(self.sent + 1), 409)
        self.writing = True
        self.sent += 1
        try:
            frame = await body(req, MAX_FRAME)
            await self.validate()
            message: dict[str, str | bytes] = {"type": "websocket.receive"}
            if action == "text":
                message["text"] = frame.decode()
            else:
                message["bytes"] = frame
            await asyncio.wait_for(self.incoming.put(message), 5)
            require(not self.closed, self.status)
            return Response(status_code=204)
        finally:
            self.writing = False


async def body(req, limit):
    length = req.headers.get("content-length", "")
    require(length.isdecimal() and 0 < int(length) <= limit, 413)
    try:
        data = await asyncio.wait_for(req.body(), 10)
    except ClientDisconnect:
        raise HTTPException(400) from None
    except TimeoutError:
        raise HTTPException(408) from None
    require(len(data) == int(length), 400)
    return data


async def transport(link, req):
    require(req.method == "POST" and not req.url.query, 404)
    require(req.headers.getlist("origin") == [link.config.editor], 403)
    action = req.headers.get("x-galpi-live")
    channels = link.channels
    if action != "enter":
        socket = channels.get(req.headers.get("x-galpi-channel"))
        require(socket is not None, 410)
        return await socket.exchange(req, action)

    try:
        first = json.loads(await body(req, 8192))
    except (ValueError, RecursionError):
        raise HTTPException(400) from None
    require(isinstance(first, dict) and first.get("type") == "enter", 403)
    require(len(channels) < MAX_CHANNELS, 503)
    key = secrets.token_hex(32)
    socket = PollSocket(req, first)
    channels[key] = socket
    socket.task = asyncio.create_task(link.serve_socket(socket))
    socket.task.add_done_callback(lambda _: channels.pop(key, None))
    try:
        await asyncio.wait_for(socket.ready.wait(), 10)
        require(not socket.closed, socket.status)
        return Response(status_code=201, headers={"X-Galpi-Channel": key})
    finally:
        if not socket.ready.is_set():
            socket.task.cancel()
