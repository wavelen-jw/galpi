"""Limits and request policy for the separately published, anonymous test website."""

import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse


COOKIE = "__Host-chatnext-preview"
ARCHIVE_COOKIE = "__Host-chatnext-archive"
ARCHIVE_AGE = 8 * 3600
_ACCESS_CODE = re.compile(r"[A-Za-z0-9_-]{32}")
_ARCHIVE_HASH_SLOTS = threading.BoundedSemaphore(2)
_ARCHIVE_LIMIT_SECONDS = 300
_ARCHIVE_PEER_LIMIT = 8
_ARCHIVE_GLOBAL_LIMIT = 120
_LOG = logging.getLogger(__name__)


def archive_key(code, salt):
    return hashlib.scrypt(code.encode(), salt=salt, n=16384, r=8, p=1)


class ConversationArchive:
    def __init__(self, data, access):
        self.path = Path(data)
        config = json.loads(Path(access).read_text(encoding="utf-8"))
        try:
            if config["version"] != 2:
                raise ValueError
            self.salt = bytes.fromhex(config["salt"])
            self.verifier = bytes.fromhex(config["verifier"])
            self.registration_salt = bytes.fromhex(config["registration_salt"])
            self.registration_verifier = bytes.fromhex(config["registration_verifier"])
            self.signing_key = bytes.fromhex(config["signing_key"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("archive_access_credentials_must_be_rotated") from None
        if any(len(value) != size for value, size in (
                (self.salt, 16), (self.verifier, 64),
                (self.registration_salt, 16), (self.registration_verifier, 64),
                (self.signing_key, 32))):
            raise ValueError("invalid_archive_access_credentials")

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def attachment(self, file_id):
        if not re.fullmatch(r"[a-f0-9]{64}", file_id):
            raise HTTPException(404, "archive_attachment_not_found")
        for conversation in self.read():
            if conversation.get("kind") != "reference":
                continue
            for turn in conversation["turns"]:
                for file in turn.get("archive_files", []):
                    if file["id"] == file_id:
                        path = self.path.parent / "files" / file_id
                        if path.is_file() and not path.is_symlink():
                            return path, file["name"]
        raise HTTPException(404, "archive_attachment_not_found")

    def sign(self, claims):
        return hmac.new(self.signing_key, claims.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _matches(code, salt, verifier):
        return bool(_ACCESS_CODE.fullmatch(code)) and hmac.compare_digest(
            archive_key(code, salt), verifier
        )

    def grant(self, code):
        if not self._matches(code, self.salt, self.verifier):
            raise HTTPException(401, "archive_code_invalid")
        claims = f"{int(time.time())}.{secrets.token_hex(16)}"
        return claims + "." + self.sign(claims)

    def authorize_registration(self, code):
        if not self._matches(code, self.registration_salt, self.registration_verifier):
            raise HTTPException(403, "registration_code_invalid")

    def check(self, cookie):
        claims, _, signature = cookie.rpartition(".")
        if not claims or not signature.isascii() or not hmac.compare_digest(signature, self.sign(claims)):
            raise HTTPException(401, "archive_locked")
        issued, _, _ = claims.partition(".")
        if not 0 <= time.time() - int(issued) < ARCHIVE_AGE:
            raise HTTPException(401, "archive_locked")


class Preview:
    def __init__(self, store, file):
        archive = os.getenv("CHATNEXT_PREVIEW_ARCHIVE")
        self.db = store.db
        self.archive = ConversationArchive(archive, os.environ["CHATNEXT_ARCHIVE_ACCESS_FILE"]) if archive else None
        self.examples = [] if self.archive else json.loads(Path(file).read_text(encoding="utf-8"))
        with store.db() as db:
            db.execute("create table if not exists preview_quota(key text primary key, used integer not null)")
            db.execute("""create table if not exists preview_archive_attempts(
                id integer primary key, peer text not null, attempted integer not null,
                failed integer not null default 0)""")
            db.execute("""create index if not exists preview_archive_attempts_time
                on preview_archive_attempts(attempted)""")
            db.execute("""create index if not exists preview_archive_attempts_peer_time
                on preview_archive_attempts(peer, attempted)""")

    @staticmethod
    def _peer_key(peer):
        return hashlib.sha256(peer.encode("utf-8", "surrogatepass")).hexdigest()

    def _reserve_archive_attempt(self, peer):
        now = int(time.time())
        peer_key = self._peer_key(peer)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM preview_archive_attempts WHERE attempted<=?",
                       (now - _ARCHIVE_LIMIT_SECONDS,))
            global_count = db.execute(
                "SELECT count(*) FROM preview_archive_attempts"
            ).fetchone()[0]
            peer_count, failures, last_failure = db.execute(
                """SELECT count(*), coalesce(sum(failed),0),
                    coalesce(max(CASE WHEN failed=1 THEN attempted END),0)
                    FROM preview_archive_attempts WHERE peer=?""", (peer_key,)
            ).fetchone()
            delay = min(60, 1 << (failures - 3)) if failures >= 3 else 0
            if (global_count >= _ARCHIVE_GLOBAL_LIMIT or peer_count >= _ARCHIVE_PEER_LIMIT
                    or last_failure + delay > now):
                _LOG.warning("archive unlock throttled for source %s", peer_key[:12])
                raise HTTPException(429, "archive_unlock_limited")
            attempt = db.execute(
                "INSERT INTO preview_archive_attempts(peer,attempted) VALUES(?,?)",
                (peer_key, now),
            ).lastrowid
        return attempt, peer_key

    def _finish_archive_attempt(self, attempt, peer, success):
        with self.db() as db:
            if success:
                db.execute("DELETE FROM preview_archive_attempts WHERE peer=?", (peer,))
            else:
                db.execute("UPDATE preview_archive_attempts SET failed=1 WHERE id=?", (attempt,))

    def unlock_archive(self, peer, code):
        if not _ARCHIVE_HASH_SLOTS.acquire(blocking=False):
            _LOG.warning("archive unlock verifier capacity reached")
            raise HTTPException(429, "archive_unlock_limited")
        try:
            attempt, peer_key = self._reserve_archive_attempt(peer)
            try:
                grant = self.archive.grant(code)
            except HTTPException:
                self._finish_archive_attempt(attempt, peer_key, False)
                raise
            self._finish_archive_attempt(attempt, peer_key, True)
            return grant
        finally:
            _ARCHIVE_HASH_SLOTS.release()

    @staticmethod
    def use(db, key, limit):
        used = db.execute(
            """insert into preview_quota values(?,1) on conflict(key) do update
            set used=used+1 where used<? returning used""",
            (key, limit),
        ).fetchone()
        if not used:
            raise HTTPException(429, "preview_limit")

    def start_session(self, db):
        self.use(db, "sessions", 500)

    def start_message(self, db, owner):
        day = datetime.now(UTC).date().isoformat()
        self.use(db, "messages", 500)
        self.use(db, f"messages:{day}", 100)
        self.use(db, f"messages:{day}:{owner}", 16)

    @staticmethod
    async def boundary(request: Request, call_next):
        path = request.url.path
        if request.method not in {"GET", "HEAD"} and request.headers.get(
            "sec-fetch-site", "none"
        ) not in {"same-origin", "none"}:
            return JSONResponse({"detail": "cross_origin_request"}, status_code=403)
        if request.method == "POST" and path.endswith(("/send", "/branch", "/archive/unlock")):
            length = request.headers.get("content-length", "")
            limit = 1024 if path.endswith("/archive/unlock") else 48000
            if not length.isascii() or not length.isdecimal() or len(length) > 5 or int(length) > limit:
                return JSONResponse({"detail": "preview_request_too_large"}, status_code=413)
        # Public visitors can browse bundled synthetic files and use conversational chat.
        if path.startswith(("/api/files", "/api/memories", "/api/embedding-index", "/api/personalize")):
            if request.method == "GET" and path in {"/api/files", "/api/memories"}:
                return JSONResponse([], headers={"Cache-Control": "no-store"})
            return JSONResponse({"detail": "preview_feature_disabled"}, status_code=403)
        response = await call_next(request)
        if path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
