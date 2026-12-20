import secrets
import sqlite3
import pytest
from galpi.standalone import initialize
from galpi.backend.preview import ConversationArchive, archive_key


def test_init_once(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    codes = initialize()
    archive = ConversationArchive(root / "empty.json", root / "access.json")
    def db():
        return sqlite3.connect(root / "limits.sqlite")
    assert archive.unlock(codes["archive"], db, "test") and archive.read() == []
    archive.invite(codes["invite"], db, "test")
    assert all(code not in (root / "access.json").read_text() for code in codes.values())
    with pytest.raises(FileExistsError):
        initialize()


def test_built_site(tmp_path, monkeypatch):
    import re
    from pathlib import Path
    monkeypatch.setenv("GALPI_WORK_DB","sqlite")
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
    code = initialize()["invite"]
    with TestClient(create_site(), base_url=host, headers={"Origin": host}) as client:
        page = client.get("/")
        assert page.status_code == 200
        asset = re.search(r'src="(/work/assets/[^"]+\.js)"', page.text)
        assert asset and client.get(asset[1]).status_code == 200
        assert client.get("/work/solar/api/chats").status_code in (401, 403)
        assert client.post("/work/account/register",
                           json=dict(name="시험 사용자", email="sample@example.org", code=code)).status_code == 201
        state = client.get("/work/session").json()
        assert state["workspace"] and set(state["models"]) == {"solar", "luna"}
        client.headers["X-Galpi-Workspace"] = state["workspace"]
        assert client.get("/work/solar/api/chats").json() == []


def test_pinned_preview_credential_loader_uses_current_solar(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.setenv("GALPI_WORK_DB","sqlite")
    from fastapi.testclient import TestClient
    from galpi.website import create_site

    if not Path("dist/onedit.json").is_file():
        pytest.skip("Build the web application first")
    preview = tmp_path / "preview"
    legacy = preview / "chatnext"
    legacy.mkdir(parents=True)
    (preview / "dist").mkdir()
    (legacy / "__init__.py").touch()
    (legacy / "api.py").write_text("from galpi.backend.api import create_app, Luna\n")
    (legacy / "web_models.py").write_text(
        "from pathlib import Path\nfrom . import solar\n"
        "def mini():\n"
        "    return solar.provider(Path(__file__).parent / 'budget', api_key='fictional', limit_usd=15)\n")
    # Even if this file exists in the old package, the hosted loader must use
    # the current implementation and never import the retired dependency.
    (legacy / "solar.py").write_text("raise AssertionError('Loaded the old provider')\n")
    host = "https://chat.example.org"
    monkeypatch.setenv("GALPI_HOME", str(tmp_path / "state"))
    initialize()
    for name, value in dict(CHATNEXT_DATA=str(tmp_path / "guest"), GALPI_WORK_DATA=str(tmp_path / "work"),
                            GALPI_PREVIEW_DIR=str(preview), GALPI_ONEDIT_HOST_ORIGIN=host,
                            GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.example.org",
                            CHATNEXT_PREVIEW_EXAMPLES=str(tmp_path / "state/empty.json"),
                            CHATNEXT_PREVIEW_ARCHIVE=str(tmp_path / "state/empty.json"),
                            CHATNEXT_ARCHIVE_ACCESS_FILE=str(tmp_path / "state/access.json"),
                            CHATNEXT_EMBEDDING="lexical", GALPI_ACCOUNT_DELIVERY="screen",
                            OPENAI_API_KEY=secrets.token_hex()).items():
        monkeypatch.setenv(name, value)
    with TestClient(create_site(), base_url=host) as client:
        assert set(client.get("/work/session").json()["models"]) == {"solar", "luna"}
    assert (legacy / "budget/astra-solar.sqlite").is_file()


def test_existing_shared_code_keeps_one_limit_until_rotation(tmp_path):
    import json
    from fastapi import HTTPException
    from galpi.standalone import rotate_access

    archive_file = tmp_path / "archive.json"
    archive_file.write_text('[{"id":"fixture"}]')
    access_file = tmp_path / "access.json"
    salt = secrets.token_bytes(16)
    old = "fixture code"
    access_file.write_text(json.dumps(dict(salt=salt.hex(), verifier=archive_key(old, salt).hex(),
                                          signing_key=secrets.token_hex(32))))
    def db():
        return sqlite3.connect(tmp_path / "limits.sqlite")
    archive = ConversationArchive(archive_file, access_file)
    grant = archive.unlock(old, db, "test")
    archive.invite(old, db, "test")
    with db() as conn:
        assert conn.execute("SELECT count FROM access_attempts WHERE bucket='legacy'").fetchone() == (2,)
        conn.execute("UPDATE access_attempts SET count=80 WHERE bucket='legacy'")
    for action in (archive.unlock, archive.invite):
        with pytest.raises(HTTPException) as throttled:
            action(old, db, "second-device")
        assert throttled.value.status_code == 429
    codes = rotate_access(access_file)
    archive = ConversationArchive(archive_file, access_file)
    with pytest.raises(HTTPException) as expired:
        archive.check(grant)
    assert expired.value.status_code == 401
    with pytest.raises(HTTPException) as rejected:
        archive.invite(old, db, "test")
    assert rejected.value.status_code == 401
    archive.check(archive.unlock(codes["archive"], db, "test"))
    assert archive.read() == [{"id": "fixture"}]
