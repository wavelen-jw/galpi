import secrets
import pytest
from fastapi import HTTPException
from galpi.standalone import initialize, rotate_access
from chatnext.preview import ConversationArchive


def test_init_once(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    archive_code, registration_code = initialize()
    archive = ConversationArchive(root / "empty.json", root / "access.json")
    assert archive.grant(archive_code) and archive.read() == []
    assert archive.authorize_registration(registration_code) is None
    with pytest.raises(HTTPException):
        archive.grant(registration_code)
    with pytest.raises(HTTPException):
        archive.authorize_registration(archive_code)
    stored = (root / "access.json").read_text()
    assert archive_code not in stored and registration_code not in stored
    with pytest.raises(FileExistsError):
        initialize()


def test_built_site(tmp_path, monkeypatch):
    import re
    from pathlib import Path
    from fastapi.testclient import TestClient
    from galpi.standalone import create_site
    if not Path("dist/onedit.json").is_file():
        pytest.skip("Build the web application first")
    host = "https://chat.example.org"
    for name, value in dict(GALPI_HOME=str(tmp_path / "state"),
                            GALPI_ONEDIT_HOST_ORIGIN=host,
                            GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.example.org",
                            CHATNEXT_EMBEDDING="lexical", GALPI_ACCOUNT_DELIVERY="screen",
                            OPENAI_API_KEY=secrets.token_hex(), UPSTAGE_API_KEY=secrets.token_hex()).items():
        monkeypatch.setenv(name, value)
    for key in ("CHATNEXT_DATA", "GALPI_WORK_DATA", "CHATNEXT_PREVIEW_EXAMPLES",
                "CHATNEXT_PREVIEW_ARCHIVE", "CHATNEXT_ARCHIVE_ACCESS_FILE", "GALPI_PREVIEW_DIR"):
        monkeypatch.setenv(key, "")
    _, registration_code = initialize()
    with TestClient(create_site(), base_url=host, headers={"Origin": host}) as client:
        page = client.get("/")
        assert page.status_code == 200
        asset = re.search(r'src="(/work/assets/[^"]+\.js)"', page.text)
        assert asset and client.get(asset[1]).status_code == 200
        assert client.get("/work/solar/api/chats").status_code in (401, 403)
        assert client.post("/work/account/register",
                           json=dict(name="시험 사용자", email="sample@example.org",
                                     code=registration_code)).status_code == 201
        state = client.get("/work/session").json()
        assert state["workspace"] and set(state["models"]) == {"solar", "luna"}
        client.headers["X-Galpi-Workspace"] = state["workspace"]
        assert client.get("/work/solar/api/chats").json() == []


def test_access_codes_are_server_generated(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    archive_code, registration_code = initialize()
    assert len(archive_code) == len(registration_code) == 32
    assert archive_code != registration_code
    assert all(code.replace("-", "").replace("_", "").isalnum()
               for code in (archive_code, registration_code))


def test_access_rotation_preserves_data_and_invalidates_old_codes(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    old_archive, old_registration = initialize()
    marker = root / "preserved"
    marker.write_text("account data")
    archive_code, registration_code = rotate_access()
    archive = ConversationArchive(root / "empty.json", root / "access.json")
    assert marker.read_text() == "account data"
    assert archive.grant(archive_code)
    assert archive.authorize_registration(registration_code) is None
    for code, authorize in ((old_archive, archive.grant),
                            (old_registration, archive.authorize_registration)):
        with pytest.raises(HTTPException):
            authorize(code)
