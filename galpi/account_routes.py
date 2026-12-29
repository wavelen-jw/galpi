"""HTTP boundary for account actions. Authentication and sessions stay with their owners."""
import json
from typing import Literal

from starlette.exceptions import HTTPException
from starlette.requests import Request

_ID_ACTIONS = frozenset({"register", "recover", "recovery-code"})
_MEMBER_ACTIONS = _ID_ACTIONS | {"institution", "login"}
_EMAIL_ACTIONS = frozenset({"send-code", "verify-code", "complete", "manage"})
_MEMBER_PATHS = frozenset("/work/account/" + action for action in _MEMBER_ACTIONS)
_EMAIL_PATHS = frozenset("/work/account/" + action for action in _EMAIL_ACTIONS)


def handles(path: str, *, members: bool) -> bool:
    # Without accounts, only the email endpoints still parse requests before their 404.
    return path in _EMAIL_PATHS or (members and path in _MEMBER_PATHS)


async def read_payload(req: Request) -> object:
    if req.method != "POST":
        raise HTTPException(405)
    if req.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415)
    raw = bytearray()
    async for part in req.stream():
        if len(raw) + len(part) > 2048:
            raise HTTPException(413)
        raw.extend(part)
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise HTTPException(400) from None


def channel(action: str, data: object, *, institution: bool, otp: bool) -> Literal[
    "institution", "account", "email", "manage"
]:
    if institution:
        if action != "institution":
            raise HTTPException(403)
        return "institution"
    if action == "institution" or action not in _MEMBER_ACTIONS | _EMAIL_ACTIONS:
        raise HTTPException(404)
    if not otp:
        if action in _EMAIL_ACTIONS:
            raise HTTPException(403)
        return "account"
    if action in _ID_ACTIONS:
        if isinstance(data, dict) and data.get("method") == "id":
            return "account"
        raise HTTPException(403)
    # In mixed mode both old and new passwords must go through email_login.login.
    return "manage" if action == "manage" else "email"
