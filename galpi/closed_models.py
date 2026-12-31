"""Closed installations use only pinned loopback gateways. Never load cloud credentials."""
import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Callable, ContextManager
from urllib.parse import urlsplit

from starlette.exceptions import HTTPException

from .backend.local import Local
from .backend.runtime import GUIDE
from .models import Model

SETTING = "galpi.closed.setup.v1"
SLOTS = tuple(f"internal_{i}" for i in range(1, 9))


def state(db) -> dict:
    row = db.execute("SELECT value FROM settings WHERE name=?", (SETTING,)).fetchone()
    return json.loads(row[0]) if row else dict(revision="", done=[], active={}, tests={}, history=[], signup=True)


def signup_open(db):
    from .closed_env import enabled
    return not enabled() or state(db)["signup"]


def allow_signup(db):
    if not signup_open(db):
        from .account_mail import AccountError
        raise AccountError(403, "registration_paused")


class Documents:
    """A non-computing storage identity for authenticated account operations."""
    key = "closed/documents/v1"

    async def stream(self, *args, **kwargs):
        raise HTTPException(403, "ai_unavailable")


def completed(result: dict, model: str) -> bool:
    return (result.get("status") == "completed" and result.get("model") == model
            and any(p.get("type") == "output_text" and p.get("text", "").strip()
                    for m in result.get("output", []) if m.get("type") == "message"
                    for p in m.get("content", [])))


class Internal(Local):
    verify_model = True

    def __init__(self, spec):
        self.slot = spec["id"]
        super().__init__(spec["url"], spec["model"])
        self.protocol = spec["protocol"]
        self.summary_settings = {"protocol": self.protocol}
        self.instructions = GUIDE
        self.key = "closed/" + hashlib.sha256(json.dumps(
            [self.url, self.protocol, self.model, spec["revision"]], ensure_ascii=True
        ).encode()).hexdigest() + "/v1"
        self.db: Callable[[], ContextManager] | None = None

    def check(self):
        if self.db:
            with self.db() as db:
                if state(db)["active"].get(self.slot) == self.key:
                    return
        raise HTTPException(403, "model_unavailable")

    async def stream(self, *args, **kwargs):
        await asyncio.to_thread(self.check)
        async for event in super().stream(*args, **kwargs):
            yield event

    async def summarize(self, *args, **kwargs):
        await asyncio.to_thread(self.check)
        return await super().summarize(*args, **kwargs)

    async def probe(self):
        # No real conversation, system customizations, source, tools or user identity.
        import copy
        client = copy.copy(self)
        client.instructions = "Return only the requested test word."
        async with asyncio.timeout(20):
            async for kind, result in Local.stream(client, [
                    {"role": "user", "content": "Reply with OK"}], [], True, 64):
                if kind == "response" and isinstance(result, dict) and completed(result, self.model):
                    return
        raise ValueError("incomplete_model_probe")


def bindings():
    from .closed_env import validate_environment
    validate_environment()
    result: list[tuple[Model, Internal | Documents]] = [(Model("offline", "문서 전용", "기관 내부망", Documents.key), Documents())]
    source = os.getenv("GALPI_CLOSED_MODELS_FILE")
    if not source:
        return result
    try:
        path = Path(source)
        if not path.is_absolute() or not path.is_file() or path.stat().st_size > 32768:
            raise ValueError
        entries = json.loads(path.read_bytes())
        if not isinstance(entries, list) or len(entries) > len(SLOTS):
            raise ValueError
        for spec in entries:
            if (not isinstance(spec, dict) or set(spec) != {"id","name","protocol","url","model","revision"}
                    or not all(type(s) is str and s and s.isprintable() and s == s.strip() for s in spec.values())
                    or spec["id"] not in SLOTS or len(spec["name"]) > 40
                    or spec["protocol"] not in ("chat", "responses")
                    or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,150}", spec["model"])
                    or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", spec["revision"])
                    or not re.fullmatch(r"http://(?:127\.0\.0\.1|\[::1\]):[1-9]\d{0,4}/v1", spec["url"])
                    or not urlsplit(spec["url"]).port):
                raise ValueError
            adapter = Internal(spec)
            if any(s.id == adapter.slot or s.name == spec["name"] or s.destination == adapter.key
                   for s, _ in result):
                raise ValueError
            result.append((Model(adapter.slot, spec["name"], "기관 내부망", adapter.key), adapter))
        return result
    except (OSError, KeyError, ValueError, RecursionError, TypeError):
        raise ValueError("invalid_GALPI_CLOSED_MODELS_FILE") from None
