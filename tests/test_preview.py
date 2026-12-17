import json
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from chatnext.api import create_app
from chatnext.preview import COOKIE
from test_chat import Wire


def test_public_examples_and_login_free_browser_sessions(tmp_path, monkeypatch):
    public = [{"id": "case", "title": "Published fixture", "turns": []}]
    examples = tmp_path / "examples.json"
    examples.write_text(json.dumps(public))
    monkeypatch.setenv("CHATNEXT_PREVIEW_EXAMPLES", str(examples))
    app = create_app(tmp_path / "isolated", Wire())
    with TestClient(app, base_url="https://testserver") as browser:
        assert browser.get("/api/demo").json() == {"enabled": True, "examples": public}
        assert browser.get("/api/chats").status_code == 401
        session = browser.post("/api/demo/session")
        assert session.status_code == 200
        assert all(x in session.headers["set-cookie"] for x in ("HttpOnly", "Secure", "SameSite=strict"))
        cid = browser.post("/api/chats").json()["id"]
        assert browser.post(f"/api/chats/{cid}/send", json={"text": "question"}).status_code == 403
        assert browser.post(f"/api/chats/{cid}/send", json={"text": "question", "approve": True, "web": True}).status_code == 422
        assert browser.post("/api/files", content=b"input").status_code == 403
        assert browser.post("/api/chats", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert '"status":"completed"' in browser.post(f"/api/chats/{cid}/send", json={"text": "question", "approve": True}).text
        assert browser.get("/api/chats?q=question").json()[0]["id"] == cid
        assert browser.get("/api/chats").headers["cache-control"] == "no-store"
        old_cookie = browser.cookies[COOKIE]
        browser.post("/api/demo/session")
        assert browser.cookies[COOKIE] == old_cookie
        browser.cookies.clear()
        browser.post("/api/demo/session").raise_for_status()
        assert browser.get("/api/chats").json() == []
        assert browser.get(f"/api/chats/{cid}").status_code == 404


def test_provided_archive_requires_an_independent_read_cookie(tmp_path, monkeypatch):
    from chatnext.preview import ARCHIVE_COOKIE, archive_key

    archive_code = "a" * 32
    registration_code = "b" * 32
    source = tmp_path / "archive.json"
    source.write_text(json.dumps([{"id": "reference-case", "turns": [{"answer": "private fixture"}]}]))
    access = tmp_path / "access.json"
    salt = b"fixed test salt!"
    registration_salt = b"registration sal"
    access.write_text(json.dumps({
        "version": 2,
        "salt": salt.hex(), "verifier": archive_key(archive_code, salt).hex(),
        "registration_salt": registration_salt.hex(),
        "registration_verifier": archive_key(registration_code, registration_salt).hex(),
        "signing_key": (b"s" * 32).hex(),
    }))
    monkeypatch.setenv("CHATNEXT_PREVIEW_EXAMPLES", str(tmp_path / "unused.json"))
    monkeypatch.setenv("CHATNEXT_PREVIEW_ARCHIVE", str(source))
    monkeypatch.setenv("CHATNEXT_ARCHIVE_ACCESS_FILE", str(access))
    app = create_app(tmp_path / "isolated", Wire())
    with TestClient(app, base_url="https://testserver") as browser:
        assert browser.get("/api/demo").json() == {"enabled": True, "archive": True, "examples": []}
        assert browser.post("/api/demo/session").status_code == 200
        assert browser.get("/api/demo/archive").status_code == 401
        assert browser.post("/api/demo/archive/unlock", json={"code": "wrong"}).status_code == 401
        result = browser.post("/api/demo/archive/unlock", json={"code": archive_code})
        assert result.status_code == 200
        assert all(x in result.headers["set-cookie"] for x in ("HttpOnly", "Secure", "SameSite=strict"))
        granted = browser.cookies[ARCHIVE_COOKIE]
        items = browser.get("/api/demo/archive")
        assert items.status_code == 200 and "private fixture" in items.text
        assert items.headers["Cache-Control"] == "no-store"
        assert browser.post("/api/demo/archive/lock").status_code == 200
        assert browser.get("/api/demo/archive").status_code == 401
        browser.cookies.set(ARCHIVE_COOKIE, granted[:-1] + ("b" if granted[-1] == "a" else "a"))
        assert browser.get("/api/demo/archive").status_code == 401


def test_archive_attachment_checks_cookie_and_reference_listing(tmp_path, monkeypatch):
    from hashlib import sha256

    from chatnext.preview import archive_key

    data = b"test attachment bytes"
    file_id = sha256(data).hexdigest()
    unlisted_id = sha256(b"unlisted").hexdigest()
    files = tmp_path / "files"
    files.mkdir()
    (files / file_id).write_bytes(data)
    (files / unlisted_id).write_bytes(b"unlisted")
    archive = tmp_path / "archive.json"
    archive.write_text(json.dumps([
        {"kind": "reference", "turns": [{"archive_files": [{"id": file_id, "name": "붙임.hwpx"}]}]},
        {"kind": "luna", "turns": [{"archive_files": [{"id": unlisted_id, "name": "미공개.hwpx"}]}]},
    ]))
    archive_code = "a" * 32
    registration_code = "b" * 32
    salt = b"archive salt 123"
    registration_salt = b"register salt 12"
    access = tmp_path / "access.json"
    access.write_text(json.dumps({
        "version": 2,
        "salt": salt.hex(), "verifier": archive_key(archive_code, salt).hex(),
        "registration_salt": registration_salt.hex(),
        "registration_verifier": archive_key(registration_code, registration_salt).hex(),
        "signing_key": (b"s" * 32).hex(),
    }))
    monkeypatch.setenv("CHATNEXT_PREVIEW_EXAMPLES", str(tmp_path / "unused.json"))
    monkeypatch.setenv("CHATNEXT_PREVIEW_ARCHIVE", str(archive))
    monkeypatch.setenv("CHATNEXT_ARCHIVE_ACCESS_FILE", str(access))
    with TestClient(create_app(tmp_path / "isolated", Wire()), base_url="https://testserver") as browser:
        url = "/api/demo/archive/files/" + file_id
        assert browser.get(url).status_code == 401
        assert browser.post("/api/demo/archive/unlock", json={"code": archive_code}).status_code == 200
        file = browser.get(url)
        assert file.status_code == 200 and file.content == data
        assert file.headers["cache-control"] == "no-store"
        assert "%EB%B6%99%EC%9E%84.hwpx" in file.headers["content-disposition"]
        assert browser.get("/api/demo/archive/files/" + unlisted_id).status_code == 404
        assert browser.get("/api/demo/archive/files/access.json").status_code == 404


def test_legacy_shared_archive_credential_is_rejected(tmp_path):
    from chatnext.preview import ConversationArchive, archive_key

    salt = b"fixed test salt!"
    access = tmp_path / "access.json"
    access.write_text(json.dumps({
        "salt": salt.hex(), "verifier": archive_key("a" * 32, salt).hex(),
        "signing_key": (b"s" * 32).hex(),
    }))
    archive = tmp_path / "archive.json"
    archive.write_text("[]")
    with pytest.raises(ValueError, match="must_be_rotated"):
        ConversationArchive(archive, access)


def test_archive_unlock_backoff_limits_repeated_guesses(tmp_path, monkeypatch):
    from chatnext.preview import archive_key

    archive_code = "a" * 32
    registration_code = "b" * 32
    salt = b"archive salt 123"
    registration_salt = b"register salt 12"
    archive = tmp_path / "archive.json"
    archive.write_text("[]")
    access = tmp_path / "access.json"
    access.write_text(json.dumps({
        "version": 2,
        "salt": salt.hex(), "verifier": archive_key(archive_code, salt).hex(),
        "registration_salt": registration_salt.hex(),
        "registration_verifier": archive_key(registration_code, registration_salt).hex(),
        "signing_key": (b"s" * 32).hex(),
    }))
    monkeypatch.setenv("CHATNEXT_PREVIEW_EXAMPLES", str(tmp_path / "unused.json"))
    monkeypatch.setenv("CHATNEXT_PREVIEW_ARCHIVE", str(archive))
    monkeypatch.setenv("CHATNEXT_ARCHIVE_ACCESS_FILE", str(access))
    with patch("chatnext.preview.time.time", return_value=1000), TestClient(
            create_app(tmp_path / "isolated", Wire()), base_url="https://testserver") as browser:
        for _ in range(3):
            assert browser.post("/api/demo/archive/unlock", json={"code": "c" * 32}).status_code == 401
        assert browser.post("/api/demo/archive/unlock", json={"code": "c" * 32}).status_code == 429
        with patch("chatnext.preview.time.time", return_value=1001):
            assert browser.post("/api/demo/archive/unlock", json={"code": archive_code}).status_code == 200
