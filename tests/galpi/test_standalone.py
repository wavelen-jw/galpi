import secrets
import pytest
from galpi.standalone import initialize
from galpi.backend.preview import ConversationArchive


def test_init_once(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    code = secrets.token_urlsafe()
    initialize(code)
    archive = ConversationArchive(root / "empty.json", root / "access.json")
    assert archive.grant(code) and archive.read() == []
    assert code not in (root / "access.json").read_text()
    with pytest.raises(FileExistsError):
        initialize("other")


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
    code = secrets.token_urlsafe()
    initialize(code)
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


@pytest.mark.parametrize("bad", [" leading", "trailing ", "a\nb", "한" * 129, "🍎" * 65])
def test_registration_code_must_survive_browser_input(tmp_path, monkeypatch, bad):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    with pytest.raises(ValueError):
        initialize(bad)
    assert not root.exists()
