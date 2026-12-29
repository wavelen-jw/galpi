"""Routing and parsing checks independent of passwords, email and the portal."""
import asyncio

import pytest
from starlette.exceptions import HTTPException
from starlette.requests import Request

from galpi.account_routes import channel, handles, read_payload


def test_only_exact_paths_reach_the_account_handler():
    for action in ("institution", "register", "recover", "recovery-code", "login"):
        assert handles("/work/account/" + action, members=True)
        assert not handles("/work/account/" + action, members=False)
    for members in (False, True):
        for action in ("send-code", "verify-code", "complete", "manage"):
            assert handles("/work/account/" + action, members=members)
        for path in ("/work/account", "/work/account/login/", "/work/account/a/manage", "/work/account/other"):
            assert not handles(path, members=members)


@pytest.mark.parametrize("action,local,mixed,mixed_id", [
    ("institution", 404, 404, 404),
    ("register", "account", 403, "account"),
    ("recover", "account", 403, "account"),
    ("recovery-code", "account", 403, "account"),
    ("login", "account", "email", "email"),
    ("send-code", 403, "email", "email"),
    ("verify-code", 403, "email", "email"),
    ("complete", 403, "email", "email"),
    ("manage", 403, "manage", "manage"),
])
def test_environment_matrix(action, local, mixed, mixed_id):
    def resolve(otp, data, portal=False):
        try:
            return channel(action, data, institution=portal, otp=otp)
        except HTTPException as exc:
            return exc.status_code

    assert resolve(False, {}) == local
    assert resolve(True, {"method": "password"}) == mixed
    assert resolve(True, []) == mixed
    assert resolve(True, {"method": "id"}) == mixed_id
    for otp in (True, False):
        assert resolve(otp, {"method": "id"}, True) == ("institution" if action == "institution" else 403)


def parse(*chunks, method="POST", media=b"Application/JSON; charset=utf-8"):
    parts = iter(chunks)

    async def receive():
        chunk = next(parts, None)
        return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}

    req = Request({"type": "http", "method": method, "headers": [(b"content-type", media)]}, receive)
    return asyncio.run(read_payload(req))


def test_payload_boundary_counts_bytes_across_chunks():
    assert parse(b" " * 2046, b"{}") == {}
    assert parse(b'[', b'1]') == [1]  # Validation belongs to the selected handler.
    for args, options, code in (
        ((), dict(method="GET", media=b""), 405),
        ((), dict(media=b"text/plain"), 415),
        ((b" " * 2047, b"{}"), {}, 413),
        ((b"{",), {}, 400),
    ):
        with pytest.raises(HTTPException) as error:
            parse(*args, **options)
        assert error.value.status_code == code
