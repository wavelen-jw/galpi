"""Limits and request policy for the separately published, anonymous test website."""

import hashlib
import hmac
import json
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
_ACCESS_SLOTS = threading.BoundedSemaphore(2)
_WINDOW = 300


def archive_key(code, salt):
    return hashlib.scrypt(code.encode(), salt=salt, n=16384, r=8, p=1)


def new_access_codes():
    """Create independent credentials with 256 bits of randomness each."""
    codes = {kind: f"galpi-{kind}-{secrets.token_urlsafe(32)}" for kind in ("archive", "invite")}
    signing_key = secrets.token_hex(32)
    verifiers: dict[str, dict[str, str]] = {}
    for kind, code in codes.items():
        salt = secrets.token_bytes(16)
        verifiers[kind] = {"salt": salt.hex(), "verifier": archive_key(code, salt).hex()}
    # Pinned preview distributions still load these keys to serve signed reads.
    config = {"signing_key": signing_key, **verifiers, **verifiers["archive"]}
    return config, codes


def _reserve_access(db, kind, peer):
    # Atomically bound attempts across workers, including different IPs/email addresses.
    peer_key = hashlib.sha256(peer.encode()).hexdigest()
    now = int(time.time())
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS access_attempts(
            bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, expires INTEGER NOT NULL)""")
        conn.execute("DELETE FROM access_attempts WHERE expires<=?", (now,))
        for bucket, limit in ((f"{kind}:{peer_key}", 12), (kind, 80)):
            changed = conn.execute("""INSERT INTO access_attempts VALUES (?,1,?)
                ON CONFLICT(bucket) DO UPDATE SET count=access_attempts.count+1 WHERE access_attempts.count<?""", (bucket, now + _WINDOW, limit))
            if not changed.rowcount:
                raise HTTPException(429, "access_attempt_limit")


class ConversationArchive:
    def __init__(self, data, access):
        self.path = Path(data)
        config = json.loads(Path(access).read_text(encoding="utf-8"))
        self.signing_key = bytes.fromhex(config["signing_key"])
        self.credentials = {}
        entries = {kind: config[kind] for kind in ("archive", "invite") if kind in config}
        if not entries and {"salt", "verifier"} <= config.keys():
            # Already provisioned installations keep their original grants.
            entries["legacy"] = config
        for kind, entry in entries.items():
            salt, verifier = bytes.fromhex(entry["salt"]), bytes.fromhex(entry["verifier"])
            if not salt or (kind != "legacy" and len(salt) != 16) or len(verifier) != 64:
                raise ValueError("invalid_access_credentials")
            self.credentials[kind] = salt, verifier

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

    def _verify(self, kind, code, db, peer):
        if "legacy" in self.credentials:
            # Both endpoints use the same attempt bucket while a shared
            # verifier is installed. They cannot double the guessing budget.
            kind = "legacy"
            valid = 1 <= len(code) <= 128 and not re.search(r"[\ud800-\udfff]", code)
        else:
            valid = re.fullmatch(rf"galpi-{kind}-[A-Za-z0-9_-]{{43}}", code)
        if kind not in self.credentials:
            raise HTTPException(503, "access_code_not_configured")
        if not valid:
            raise HTTPException(401, "access_code_invalid")
        if not _ACCESS_SLOTS.acquire(blocking=False):
            raise HTTPException(429, "access_attempt_limit")
        try:
            _reserve_access(db, kind, peer)
            salt, verifier = self.credentials[kind]
            if not hmac.compare_digest(archive_key(code, salt), verifier):
                raise HTTPException(401, "access_code_invalid")
        finally:
            _ACCESS_SLOTS.release()

    def invite(self, code, db, peer):
        self._verify("invite", code, db, peer)

    def unlock(self, code, db, peer):
        self._verify("archive", code, db, peer)
        claims = f"{int(time.time())}.{secrets.token_hex(16)}"
        return claims + "." + self.sign(claims)

    def check(self, cookie):
        if not self.credentials.keys() & {"archive", "legacy"}:
            raise HTTPException(401, "archive_locked")
        claims, _, signature = cookie.rpartition(".")
        if not claims or not signature.isascii() or not hmac.compare_digest(signature, self.sign(claims)):
            raise HTTPException(401, "archive_locked")
        issued, _, _ = claims.partition(".")
        if not 0 <= time.time() - int(issued) < ARCHIVE_AGE:
            raise HTTPException(401, "archive_locked")


class Preview:
    def __init__(self, store, file):
        archive = os.getenv("CHATNEXT_PREVIEW_ARCHIVE")
        self.archive = ConversationArchive(archive, os.environ["CHATNEXT_ARCHIVE_ACCESS_FILE"]) if archive else None
        self.examples = [] if self.archive else json.loads(Path(file).read_text(encoding="utf-8"))
        with store.db() as db:
            db.require_tables("preview_quota")
            if db.execute("SELECT 1 FROM galpi_accounts LIMIT 1").fetchone():
                raise ValueError("separate_guest_postgres_store_required")

    @staticmethod
    def use(db, key, limit):
        used = db.execute(
            """insert into preview_quota values(?,1) on conflict(key) do update
            set used=preview_quota.used+1 where preview_quota.used<? returning used""",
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
