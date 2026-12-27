"""No service, remote networking or real users. Run with scripts/isolated_postgres.sh."""
from pathlib import Path
import subprocess

import pytest
from starlette.exceptions import HTTPException

from galpi import plugin_store as apps
from galpi.pg_transfer import statement
from scripts.galpi_eval_store import isolated_host

OWNER, MEMBER, THIRD = [char * 32 for char in "abc"]
ORGS = {OWNER: "시청", MEMBER: "도청", THIRD: "시청"}
META = dict(kind="html", name="재고 확인", description="세부 항목", permissions=[])
APP = b"<!doctype html><p>hello</p>"


@pytest.fixture
def db(pg_session):
    for uid, name in zip((OWNER, MEMBER, THIRD), ("제작자", "동료", "동료2")):
        pg_session.execute("""INSERT INTO galpi_accounts
            (email,workspace,display_name,verifier,created,signup_browser,first_login)
            VALUES(?,?,?,'fixture',0,'browser',1)""", (uid+"@example.org",uid,name))
    return pg_session


def edit(db, uid, action, item, **values):
    return apps.change(db, uid, ORGS, dict(action=action, id=item["id"], version=item["version"], **values))


def test_private_shares_uninstall_revocation_and_no_recipient_list(db):
    own = apps.create(db, OWNER, ORGS, {**META, "source": "unpublished", "secret": "private"}, APP)
    assert own["owned"] and own["installed"] and own["users"] == own["orgs"] == []
    key = own["id"]
    assert apps.resolve(db, OWNER, ORGS, key, 1) == (own, APP)
    assert apps.catalog(db, MEMBER, ORGS)["items"] == []
    with pytest.raises(HTTPException):
        edit(db, MEMBER, "add", own)
    directory = apps.change(db, OWNER, ORGS, dict(action="people",query="동료"))
    assert MEMBER not in str(directory) and len(directory["accounts"]) == 2
    person = next(iter(directory["accounts"]))
    shared = edit(db, OWNER, "share", own, users=[person], orgs=[])
    assert set(shared["accounts"]) == {person}
    assert not apps.catalog(db, THIRD, ORGS)["items"]
    listing = apps.catalog(db, MEMBER, ORGS)
    public, = listing["items"]
    assert not public["owned"] and not public["installed"] and not listing["accounts"]
    assert "users" not in public and "orgs" not in public
    for restricted in (OWNER, THIRD, person, "private", "unpublished", "example.org"):
        assert restricted not in str(public)
    with pytest.raises(HTTPException):
        apps.resolve(db, MEMBER, ORGS, key, 1)
    with pytest.raises(HTTPException):
        edit(db, MEMBER, "add", public, permissions=["unrequested"])
    edit(db, MEMBER, "add", public, permissions=[])
    assert apps.resolve(db, MEMBER, ORGS, key, 1)[1] == APP
    with pytest.raises(HTTPException):
        apps.authorize(db, MEMBER, ORGS, key, 2)
    for action in ("share", "delete"):
        with pytest.raises(HTTPException):
            edit(db, MEMBER, action, public, users=[], orgs=[])
    edit(db, OWNER, "share", own, users=[], orgs=[])
    with pytest.raises(HTTPException):
        apps.authorize(db, MEMBER, ORGS, key, 1)
    edit(db, OWNER, "share", own, users=[person], orgs=[])
    assert not apps.catalog(db, MEMBER, ORGS)["items"][0]["installed"]
    edit(db, MEMBER, "add", public)
    edit(db, MEMBER, "remove", public)
    with pytest.raises(HTTPException):
        apps.resolve(db, MEMBER, ORGS, key, 1)
    edit(db, OWNER, "delete", own)
    for table in ("galpi_plugins", "galpi_plugin_versions", "galpi_plugin_installs"):
        assert not db.execute(f"SELECT 1 FROM {table}").fetchone()


def test_organization_and_account_checks_always_apply(db):
    app = apps.create(db, OWNER, ORGS, dict(META, kind="url"), b"https://example.internal/service")
    for values in (dict(orgs=["unknown"],users=[]),dict(orgs=[],users=[MEMBER])):
        with pytest.raises(HTTPException):
            edit(db, OWNER, "share", app, **values)
    edit(db, OWNER, "share", app, users=[], orgs=["시청"])
    assert not apps.catalog(db, MEMBER, ORGS)["items"]
    public, = apps.catalog(db, THIRD, ORGS)["items"]
    assert public["url"] == "https://example.internal/service"
    edit(db, THIRD, "add", public)
    assert apps.authorize(db, THIRD, ORGS, app["id"], 1)["installed"]
    with pytest.raises(HTTPException):
        apps.authorize(db, THIRD, {**ORGS,THIRD:"도청"}, app["id"], 1)
    for uid in (OWNER, THIRD):
        db.execute("INSERT INTO settings VALUES(?, '1')", ("work.suspended."+uid,))
        with pytest.raises(HTTPException):
            apps.resolve(db, THIRD, ORGS, app["id"], 1)
        db.execute("DELETE FROM settings WHERE name=?", ("work.suspended."+uid,))


def test_plugin_upgrade_and_missing_schema(pg_session, tmp_path):
    pg = pg_session.pg
    script = Path(__file__).resolve().parents[2] / "scripts/galpi_plugins_upgrade.sql"

    def upgrade(namespace):
        use = statement("SET search_path TO {},public,pg_temp", namespace).as_string(pg)
        return subprocess.run(
            ["psql", "-X", "-w", "-h", str(isolated_host()), "-d", "postgres",
             "-v", "ON_ERROR_STOP=1", "-c", use, "-f", str(script)],
            cwd=tmp_path, capture_output=True, text=True, timeout=20,
        )

    pg.execute("DROP TABLE galpi_plugin_data, galpi_plugin_installs, galpi_plugin_versions, galpi_plugins")
    with pytest.raises(HTTPException) as err:
        apps.catalog(pg_session, OWNER, ORGS)
    assert err.value.status_code == 503
    assert "galpi_schema_required" in upgrade("public").stderr
    for _ in range(2):
        result = upgrade(pg_session.namespace)
        assert result.returncode == 0, result.stderr
    assert not apps.catalog(pg_session, OWNER, ORGS)["items"]


@pytest.mark.parametrize("invalid", [None, "ai", [True], ["unknown"], ["storage", "storage"], [{}]])
def test_permissions_reject_unreviewed_values(invalid):
    with pytest.raises(HTTPException) as err:
        apps.permissions(invalid)
    assert err.value.status_code == 400


def test_approvals_and_private_storage_follow_installation(db):
    app = apps.create(db, OWNER, ORGS, dict(META, permissions=["storage", "ai"]), APP)
    other = apps.create(db, OWNER, ORGS, dict(META, permissions=["storage"]), APP)
    blocked = apps.create(db, OWNER, ORGS, META, APP)
    assert app["permissions"] == ["ai", "storage"]
    edit(db, OWNER, "share", app, users=[], orgs=["도청"])

    def call(user, method, plugin=app, **params):
        return apps.data(db, user, ORGS, plugin["id"], 1, "storage."+method, dict(key="설정", **params))

    with pytest.raises(HTTPException):
        call(OWNER, "get", blocked)
    with pytest.raises(HTTPException):
        call(MEMBER, "get")
    for denied in ([], ["ai"], ["ai", "storage", "chat.read"]):
        with pytest.raises(HTTPException):
            edit(db, MEMBER, "add", app, permissions=denied)
    edit(db, MEMBER, "add", app, permissions=["storage", "ai"])
    assert call(OWNER, "set", value={"private": ["author"]})
    assert call(MEMBER, "get") is None
    assert call(OWNER, "get", other) is None
    assert call(MEMBER, "set", value={"private": ["member"]})
    assert call(OWNER, "get") == {"private": ["author"]}
    assert "private" not in str(apps.catalog(db, OWNER, ORGS))
    assert call(MEMBER, "delete") and not call(MEMBER, "delete")
    call(MEMBER, "set", value="delete on uninstall")
    edit(db, MEMBER, "remove", app)
    edit(db, MEMBER, "add", app, permissions=app["permissions"])
    assert call(MEMBER, "get") is None
    call(MEMBER, "set", value="delete on revocation")
    edit(db, OWNER, "share", app, users=[], orgs=[])
    with pytest.raises(HTTPException):
        call(MEMBER, "get")
    assert db.execute("SELECT account FROM galpi_plugin_data").fetchall() == [(OWNER,)]
    edit(db, OWNER, "delete", app)
    assert not db.execute("SELECT 1 FROM galpi_plugin_data").fetchone()


def test_storage_utf8_limits_and_namespace(db):
    app = apps.create(db, OWNER, ORGS, dict(META, permissions=["storage"]), APP)

    def save(**args):
        return apps.data(db, OWNER, ORGS, app["id"], 1, "storage.set", args)

    for invalid in (dict(value="missing"), dict(key="empty"), dict(key="empty", value=1, uid=THIRD),
                    dict(key=" ", value=1), dict(key="x"*129, value=2), dict(key="key", value=float("nan"))):
        with pytest.raises(HTTPException) as err:
            save(**invalid)
        assert err.value.status_code == 400
    with pytest.raises(HTTPException) as err:
        save(key="한글", value="가"*22000)
    assert err.value.status_code == 413
    maximum = "x" * (apps.VALUE_LIMIT-2)
    for i in range(7):
        assert save(key=str(i), value=maximum)
    assert save(key="0", value=maximum)  # Replacement is charged only once.
    assert save(key="7", value=maximum[:-8])
    with pytest.raises(HTTPException) as err:
        save(key="7", value=maximum[:-7])
    assert err.value.status_code == 413
    assert save(key="0", value=3)
    assert save(key="7", value=maximum)
