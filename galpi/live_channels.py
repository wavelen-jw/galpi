"""Shared authorization for native HTTPS channels. Onedit still owns the transport.

Rows are unlogged, excluded from backups, and have no editor ticket or cookie.
The '!' namespace cannot be used as an editor session ID. Never persist a live
handle, cookie, login, document, upstream URL or the contents of a frame.
"""
import asyncio
import json
import re
import secrets

from .backend.store import digest
from .onedit.policy import ms
from .team_access import require

IDLE_MS = 30_000


def _sid(key):
    return "!live." + digest(key.encode())


def _identity(grant):
    return digest(json.dumps([grant.get(k) for k in (
        "seat", "session", "sid", "credential", "account", "role", "doc",
    )]).encode())


def _scope(link, path, browser):
    return digest(json.dumps([link.config.host, link.config.editor, path, browser]).encode())


def register(link, binding, grant, guest):
    # Node tokens identify the same private server behind different local ports.
    peer = next(k for k, (url, _) in link.nodes.items() if url == binding.endpoint)
    data = json.dumps(dict(
        scope=_scope(link, binding.path, binding.browser), identity=_identity(grant),
        guest=guest, peer=peer, stream=binding.stream, generation=secrets.token_hex(16),
    ))
    stamp = ms()
    with link.store.db() as db:
        db.execute("DELETE FROM editor_transient WHERE expires<=? AND sid LIKE '!live.%'", (stamp,))
        require(db.execute(
            """INSERT INTO editor_transient(sid,expires,data) VALUES(?,?,?)
               ON CONFLICT(sid) DO NOTHING""",
            (_sid(binding.key), stamp + IDLE_MS, data),
        ).rowcount, 502)
    return Channel(link, binding.key, data, grant["room"], binding.browser)


class Channel:
    def __init__(self, link, key, data, room, browser):
        self.link, self.sid, self.data = link, _sid(key), data
        self.meta = json.loads(data)
        self.room, self.browser = room, browser

    def retire(self):
        with self.link.store.db() as db:
            return db.execute("DELETE FROM editor_transient WHERE sid=? AND data=?",
                              (self.sid, self.data)).rowcount

    def renew(self):
        link = self.link
        # Revalidate after every upstream wait and between stream chunks. Only
        # one request across all nodes can extend the same idle lease.
        with link.store.db() as db:
            stamp = ms()
            row = db.execute(
                """SELECT expires FROM editor_transient WHERE sid=? AND data=? AND expires>?
                   AND EXISTS(SELECT 1 FROM team_routes WHERE room=? AND node=?)""",
                (self.sid, self.data, stamp, self.room, self.meta["peer"]),
            ).fetchone()
            require(row, 403)
            if row[0] > stamp + 20_000:
                return False
            if db.execute(
                "UPDATE editor_transient SET expires=? WHERE sid=? AND data=? AND expires=?",
                (stamp + IDLE_MS, self.sid, self.data, row[0]),
            ).rowcount:
                return True
            # A concurrent close wins over a renewal.
            require(db.execute("SELECT 1 FROM editor_transient WHERE sid=? AND data=? AND expires>?",
                               (self.sid, self.data, ms())).fetchone(), 403)
            return False

    def verify(self):
        renewed = self.renew()
        current = self.link.current_live_access(self.room, self.browser, self.meta["guest"])
        require(_identity(current) == self.meta["identity"], 403)
        return current if renewed else None

    async def check(self):
        current = await asyncio.to_thread(self.verify)
        if current is not None and self.link.refresh_due(current):
            await self.link.refresh_live(current, self.meta["guest"])
            await asyncio.to_thread(self.verify)


def lookup(link, req, room, key):
    from .live_proxy import Binding
    from .team_link import COOKIE

    if not key or not re.fullmatch("[a-f0-9]{64}", key):
        return None
    with link.store.db() as db:
        row = db.execute("SELECT data FROM editor_transient WHERE sid=? AND expires>?",
                         (_sid(key), ms())).fetchone()
    if not row:
        return None
    cookie = "__Host-galpi-guest-" + room if json.loads(row[0])["guest"] else COOKIE
    browser = digest(req.cookies.get(cookie, "").encode())
    channel = Channel(link, key, row[0], room, browser)
    require(channel.meta["scope"] == _scope(link, req.url.path, browser), 403)
    peer = link.nodes.get(channel.meta["peer"])
    require(peer, 503)
    binding = Binding(peer[0], req.url.path, key, cookie, browser, channel.check)
    binding.stream = channel.meta["stream"]
    binding.shared = channel
    return binding
