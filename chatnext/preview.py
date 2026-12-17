"""Limits and request policy for the separately published, anonymous test website."""

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import UTC, datetime
from pathlib import Path

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse


COOKIE = "__Host-chatnext-preview"
ARCHIVE_COOKIE = "__Host-chatnext-archive"
ARCHIVE_AGE = 8 * 3600


def archive_key(code, salt):
    return hashlib.scrypt(code.encode(), salt=salt, n=16384, r=8, p=1)


class ConversationArchive:
    def __init__(self, data, access):
        self.path = Path(data)
        config = json.loads(Path(access).read_text(encoding="utf-8"))
        self.salt = bytes.fromhex(config["salt"])
        self.verifier = bytes.fromhex(config["verifier"])
        self.signing_key = bytes.fromhex(config["signing_key"])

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

    def grant(self, code):
        if not hmac.compare_digest(archive_key(code, self.salt), self.verifier):
            raise HTTPException(401, "archive_code_invalid")
        claims = f"{int(time.time())}.{secrets.token_hex(16)}"
        return claims + "." + self.sign(claims)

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
        self.archive = ConversationArchive(archive, os.environ["CHATNEXT_ARCHIVE_ACCESS_FILE"]) if archive else None
        self.examples = [] if self.archive else json.loads(Path(file).read_text(encoding="utf-8"))
        with store.db() as db:
            db.execute("create table if not exists preview_quota(key text primary key, used integer not null)")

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
