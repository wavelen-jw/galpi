import secrets
import pytest
from galpi.standalone import initialize
from galpi.backend.store import Store
from scripts.galpi_eval_store import provision
from galpi.backend.preview import ConversationArchive, archive_key


def test_init_once(tmp_path, monkeypatch):
    root = tmp_path / "state"
    monkeypatch.setenv("GALPI_HOME", str(root))
    codes = initialize()
    archive = ConversationArchive(root / "empty.json", root / "access.json")
    db = Store(tmp_path / "limits").db
    assert archive.unlock(codes["archive"], db, "test") and archive.read() == []
    archive.invite(codes["invite"], db, "test")
    assert all(code not in (root / "access.json").read_text() for code in codes.values())
    with pytest.raises(FileExistsError):
        initialize()


def test_built_site(tmp_path, monkeypatch):
    import re
    from pathlib import Path
    monkeypatch.delenv("GALPI_SOLAR_STORE", raising=False)
    monkeypatch.delenv("GALPI_SOLAR_SERVICE", raising=False)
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
    provision(tmp_path / "state/work")
    provision(tmp_path / "state/preview", private=True)
    site = create_site()
    assert site.models.allowed["solar"].budget is None
    assert not (tmp_path / "state/solar-usage").exists()
    with site.db() as db:
        tables = db.execute("SELECT to_regclass('galpi_solar_ceiling'), to_regclass('galpi_solar_spend')")
        assert tables.fetchone() == (None, None)
    with TestClient(site, base_url=host, headers={"Origin": host}) as client:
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


@pytest.mark.parametrize(("relative_import", "factory"), [
    ("from . import solar", "solar.provider"),
    ("from .solar import provider", "provider"),
])
def test_pinned_preview_credential_loader_uses_current_solar(tmp_path, monkeypatch, relative_import, factory):
    from pathlib import Path
    # Even an obsolete ledger setting must not affect a hosted launch.
    monkeypatch.setenv("GALPI_SOLAR_STORE", str(tmp_path / "unavailable"))
    monkeypatch.setenv("GALPI_SOLAR_SERVICE", "offline")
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
        f"from pathlib import Path\n{relative_import}\n"
        "def mini():\n"
        f"    return {factory}(Path(__file__).parent / 'budget', api_key='fictional', limit_usd=15)\n")
    # Even if this file exists in the old package, the hosted loader must use
    # the current implementation and never import the retired dependency.
    (legacy / "solar.py").write_text("raise AssertionError('Loaded the old provider')\n")
    host = "https://chat.example.org"
    monkeypatch.setenv("GALPI_HOME", str(tmp_path / "state"))
    initialize()
    provision(tmp_path / "work")
    provision(tmp_path / "guest", private=True)
    for name, value in dict(CHATNEXT_DATA=str(tmp_path / "guest"), GALPI_WORK_DATA=str(tmp_path / "work"),
                            GALPI_PREVIEW_DIR=str(preview), GALPI_ONEDIT_HOST_ORIGIN=host,
                            GALPI_ONEDIT_EDITOR_ORIGIN="https://editor.example.org",
                            CHATNEXT_PREVIEW_EXAMPLES=str(tmp_path / "state/empty.json"),
                            CHATNEXT_PREVIEW_ARCHIVE=str(tmp_path / "state/empty.json"),
                            CHATNEXT_ARCHIVE_ACCESS_FILE=str(tmp_path / "state/access.json"),
                            CHATNEXT_EMBEDDING="lexical", GALPI_ACCOUNT_DELIVERY="screen",
                            OPENAI_API_KEY=secrets.token_hex()).items():
        monkeypatch.setenv(name, value)
    site = create_site()
    assert site.models.allowed["solar"].budget is None
    with TestClient(site, base_url=host) as client:
        assert set(client.get("/work/session").json()["models"]) == {"solar", "luna"}
    assert not (legacy / "budget").exists()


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
    db = Store(tmp_path / "limits").db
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


def test_guest_and_work_cannot_point_to_same_schema(tmp_path, monkeypatch):
    from pathlib import Path
    from galpi.website import create_site

    work = provision(tmp_path / "work")
    alias = tmp_path / "other"
    alias.mkdir()
    (alias / ".galpi-primary").write_bytes((work / ".galpi-primary").read_bytes())
    for key, value in {
        "GALPI_WORK_DATA": str(work),
        "GALPI_PREVIEW_DIR": str(Path.cwd()),
        "CHATNEXT_PREVIEW_EXAMPLES": str(tmp_path / "examples.json"),
        "GALPI_ONEDIT_HOST_ORIGIN": "https://chat.example.org",
        "GALPI_ONEDIT_EDITOR_ORIGIN": "https://editor.example.org",
    }.items():
        monkeypatch.setenv(key, value)
    for path in (work, alias):
        monkeypatch.setenv("CHATNEXT_DATA", str(path))
        with pytest.raises(ValueError, match="separate_guest_postgres_store_required"):
            create_site(bindings=[])
    with Store(work).db() as db:
        assert not db.execute("SELECT 1 FROM settings WHERE name='destination'").fetchone()


def test_evaluation_cannot_spend_from_a_disposable_database(tmp_path, monkeypatch):
    from scripts.galpi_eval_store import evaluation_provider, isolated_host

    monkeypatch.delenv("GALPI_EVAL_SOLAR_SERVICE", raising=False)
    monkeypatch.delenv("GALPI_EVAL_SOLAR_STORE", raising=False)
    with pytest.raises(RuntimeError, match="persistent_evaluation"):
        evaluation_provider(tmp_path)
    monkeypatch.setenv("GALPI_EVAL_SOLAR_SERVICE", "fixture")
    monkeypatch.setenv("GALPI_EVAL_SOLAR_STORE", str(isolated_host() / "budget"))
    with pytest.raises(RuntimeError, match="persistent_evaluation"):
        evaluation_provider(tmp_path)


def test_evaluation_configuration_is_scoped_to_one_provider(tmp_path, monkeypatch):
    import os
    from galpi.core import solar
    from scripts.galpi_eval_store import evaluation_provider

    monkeypatch.setenv("GALPI_SOLAR_SERVICE", "development")
    monkeypatch.setenv("GALPI_SOLAR_STORE", str(tmp_path / "development"))
    monkeypatch.setenv("GALPI_EVAL_SOLAR_SERVICE", "evaluation")
    monkeypatch.setenv("GALPI_EVAL_SOLAR_STORE", str(tmp_path / "evaluation"))
    monkeypatch.setattr(solar, "provider", lambda root, **options: options)
    options = evaluation_provider(tmp_path / "meter", api_key="fixture", limit_usd=5)
    assert options == dict(store=str(tmp_path / "evaluation"), service="evaluation", api_key="fixture", limit_usd=5)
    assert os.environ["GALPI_SOLAR_SERVICE"] == "development"
    assert os.environ["GALPI_SOLAR_STORE"] == str(tmp_path / "development")
