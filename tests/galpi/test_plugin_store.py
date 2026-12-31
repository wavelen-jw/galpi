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


@pytest.mark.parametrize("short", ["긴"*31, "두\n줄", 12])
def test_short_plugin_label_is_a_single_line(db, short):
    with pytest.raises(HTTPException) as exc:
        apps.create(db, OWNER, ORGS, dict(META, short=short), APP)
    assert exc.value.status_code == 400


def test_private_shares_uninstall_revocation_and_no_recipient_list(db):
    own = apps.create(db, OWNER, ORGS, {**META, "source": "unpublished", "secret": "private"}, APP)
    assert own["owned"] and own["installed"] and own["users"] == own["orgs"] == []
    key = own["id"]
    issued, content = apps.resolve(db, OWNER, ORGS, key, 1)
    assert issued.pop("_grant") and issued == own and content == APP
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


def upgrade_plugins(pg, namespace, tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts/galpi_plugins_upgrade.sql"
    use = statement("SET search_path TO {},public,pg_temp", namespace).as_string(pg)
    return subprocess.run(
        ["psql", "-X", "-w", "-h", str(isolated_host()), "-d", "postgres",
         "-v", "ON_ERROR_STOP=1", "-c", use, "-f", str(script)],
        cwd=tmp_path, capture_output=True, text=True, timeout=20,
    )


def test_plugin_upgrade_and_missing_schema(pg_session, tmp_path):
    pg = pg_session.pg

    def upgrade(namespace):
        return upgrade_plugins(pg, namespace, tmp_path)

    pg.execute("""DROP TABLE galpi_market_custody, galpi_plugin_work, galpi_plugin_history, galpi_plugin_data,
                galpi_plugin_installs, galpi_plugin_versions, galpi_plugins""")
    with pytest.raises(HTTPException) as err:
        apps.catalog(pg_session, OWNER, ORGS)
    assert err.value.status_code == 503
    assert "galpi_schema_required" in upgrade("public").stderr
    for _ in range(2):
        result = upgrade(pg_session.namespace)
        assert result.returncode == 0, result.stderr
    assert not apps.catalog(pg_session, OWNER, ORGS)["items"]
    # Real 3-2 installs have no grant key/history yet. Preserve their selected
    # package, approval and personal data, then re-run the exact upgrade twice.
    pg.execute("""INSERT INTO galpi_accounts
        (email,workspace,display_name,verifier,created,signup_browser,first_login)
        VALUES('owner@example.org',%s,'User','fixture',0,'browser',1)""", (OWNER,))
    app = apps.create(pg_session, OWNER, ORGS, dict(META, permissions=["storage"]), APP)
    apps.data(pg_session, OWNER, ORGS, app["id"], 1, "storage.set", dict(key="k", value=True))
    pg_session.commit()
    # Upgrade a pre-existing market grant without invalidating an open tab.
    pg.execute("ALTER TABLE galpi_plugin_installs DROP COLUMN work_key")
    grant, = pg.execute("SELECT grant_key FROM galpi_plugin_installs").fetchone()
    pg.execute("UPDATE galpi_plugin_installs SET grant_key='market.'||grant_key")
    with pytest.raises(HTTPException) as err:
        edit(pg_session, OWNER, "delete", app)
    assert err.value.status_code == 503
    assert upgrade(pg_session.namespace).returncode == 0
    assert pg.execute("SELECT work_key FROM galpi_plugin_installs").fetchone()[0] == grant
    pg.execute("UPDATE galpi_plugin_installs SET grant_key=gen_random_uuid()::text")
    assert upgrade(pg_session.namespace).returncode == 0
    assert pg.execute("SELECT work_key FROM galpi_plugin_installs").fetchone()[0] == grant
    pg.execute("""ALTER TABLE galpi_plugin_data
        DROP CONSTRAINT galpi_plugin_data_account_fkey, DROP CONSTRAINT galpi_plugin_data_set_pkey,
        DROP COLUMN data_key, DROP COLUMN app_name, DROP COLUMN updated,
        ADD PRIMARY KEY(account,plugin,name), ADD FOREIGN KEY(account,plugin)
        REFERENCES galpi_plugin_installs(account,plugin) ON DELETE CASCADE""")
    # A missing retention upgrade must fail closed before any cascade.
    with pytest.raises(HTTPException) as err:
        edit(pg_session, OWNER, "delete", app)
    assert err.value.status_code == 503
    pg.execute("DROP TABLE galpi_plugin_history")
    pg.execute("ALTER TABLE galpi_plugin_installs DROP COLUMN grant_key, DROP COLUMN data_key, DROP COLUMN work_key")
    pg.execute("ALTER TABLE galpi_plugin_versions DROP COLUMN notes, DROP COLUMN short")
    assert upgrade(pg_session.namespace).returncode == 0
    restored, package = apps.resolve(pg_session, OWNER, ORGS, app["id"], 1)
    assert package == APP and restored["versions"] == app["versions"]
    assert upgrade(pg_session.namespace).returncode == 0
    assert apps.authorize(pg_session, OWNER, ORGS, app["id"], 1, grant=restored["_grant"])["installed"]
    assert apps.data(pg_session, OWNER, ORGS, app["id"], 1, "storage.get", dict(key="k")) is True
    edit(pg_session, OWNER, "delete", app)
    pg_session.commit()
    assert upgrade(pg_session.namespace).returncode == 0
    retained, = apps.personal(pg_session, OWNER, ORGS, dict(action="personal", method="list"))["items"]
    assert retained["name"] == app["name"] and retained["count"] == 1 and not retained["connected"]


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
    call(MEMBER, "set", value="preserve on uninstall")
    edit(db, MEMBER, "remove", app)
    edit(db, MEMBER, "add", app, permissions=app["permissions"])
    assert call(MEMBER, "get") is None
    call(MEMBER, "set", value="preserve on revocation")
    edit(db, OWNER, "share", app, users=[], orgs=[])
    with pytest.raises(HTTPException):
        call(MEMBER, "get")
    retained = apps.personal(db, MEMBER, ORGS, dict(action="personal", method="list"))["items"]
    assert len(retained) == 2 and all(not i["canRestore"] and not i["connected"] for i in retained)
    assert "preserve" not in str(retained)
    edit(db, OWNER, "delete", app)
    assert db.execute("SELECT account FROM galpi_plugin_data ORDER BY account").fetchall() == [
        (OWNER,), (MEMBER,), (MEMBER,)]
    values = {apps.personal(db, MEMBER, ORGS, dict(action="personal", method="read", id=app["id"],
              dataset=i["dataset"]))["entries"][0]["value"] for i in retained}
    assert values == {"preserve on uninstall", "preserve on revocation"}
    db.execute("DELETE FROM galpi_accounts WHERE workspace=?", (MEMBER,))
    assert db.execute("SELECT account FROM galpi_plugin_data").fetchall() == [(OWNER,)]


def test_reconnect_is_explicit_non_destructive_and_invalidates_existing_runs(db):
    app = apps.create(db, OWNER, ORGS, dict(META, permissions=["storage"]), APP)
    key = app["id"]
    edit(db, OWNER, "share", app, users=[], orgs=["도청"])
    edit(db, MEMBER, "add", app, permissions=["storage"])

    def personal(method="list", **params):
        return apps.personal(db, MEMBER, ORGS, dict(action="personal", method=method, **params))

    def save(name, value):
        apps.data(db, MEMBER, ORGS, key, 1, "storage.set", dict(key=name, value=value))

    save("장부", [1, 2])
    initial, = personal()["items"]
    target = dict(id=key, dataset=initial["dataset"])
    assert initial["connected"] and not initial["canRestore"]
    assert "entries" not in initial and initial["bytes"] == len("장부[1,2]".encode())
    save("장부", [3, 4])
    with pytest.raises(HTTPException) as err:
        personal("delete", **target, confirm=True, revision=initial["revision"])
    assert err.value.status_code == 409
    save("참고", None)
    edit(db, OWNER, "share", app, users=[], orgs=[])
    read = personal("read", **target)
    assert "version" not in read and not read["canRestore"]
    assert [(e["key"], e["value"]) for e in read["entries"]] == [("장부", [3, 4]), ("참고", None)]
    edit(db, OWNER, "share", app, users=[], orgs=["도청"])
    edit(db, MEMBER, "add", app, permissions=["storage"])
    old, _ = apps.resolve(db, MEMBER, ORGS, key, 1)
    assert apps.data(db, MEMBER, ORGS, key, 1, "storage.get", dict(key="장부")) is None
    with pytest.raises(HTTPException):
        apps.data(db, MEMBER, ORGS, key, 1, "storage.get", dict(key="장부", dataset=target["dataset"]))
    save("장부", [5, 6])
    read = personal("read", **target)
    assert read["canRestore"] and not read["connected"] and read["app"] == app["name"]
    change = dict(**target, confirm=True, revision=read["revision"])
    for invalid in (dict(confirm=1), dict(version=2), dict(version=True), dict(revision="stale")):
        with pytest.raises(HTTPException):
            personal("restore", **{**change, "version":1, **invalid})
    with pytest.raises(HTTPException):
        apps.personal(db, MEMBER, ORGS, dict(change, action="personal", method="restore", version=1),
                      allow_url=lambda *_: False)
    rows = personal("restore", **change, version=1)["items"]
    assert len(rows) == 2
    other, = [r for r in rows if r["canRestore"]]
    assert personal("read", id=key, dataset=other["dataset"])["entries"][0]["value"] == [5, 6]
    assert apps.data(db, MEMBER, ORGS, key, 1, "storage.get", dict(key="장부")) == [3, 4]
    with pytest.raises(HTTPException):
        apps.authorize(db, MEMBER, ORGS, key, 1, grant=old["_grant"])
    issued, _ = apps.resolve(db, MEMBER, ORGS, key, 1)
    assert issued["workKey"] != old["workKey"]
    with pytest.raises(HTTPException):  # Old confirmation before switching the connected set.
        personal("delete", **change)
    change.update(revision=personal("read", **target)["revision"])
    for invalid in (dict(key=None), dict(keys=["장부"])):
        with pytest.raises(HTTPException):
            personal("delete", **change, **invalid)
    personal("delete", **change, key="장부")
    assert apps.authorize(db, MEMBER, ORGS, key, 1)["workKey"] != issued["workKey"]
    with pytest.raises(HTTPException):
        apps.authorize(db, MEMBER, ORGS, key, 1, grant=issued["_grant"])
    current = personal("read", **target)
    assert current["count"] == 1 and current["entries"][0]["key"] == "참고"
    with pytest.raises(HTTPException):
        personal("delete", **change)
    remaining, = personal("delete", **target, revision=current["revision"], confirm=True)["items"]
    assert remaining["dataset"] == other["dataset"] and remaining["canRestore"]
    with pytest.raises(HTTPException):
        personal("read", **target)


def test_personal_reconnect_requires_a_current_storage_grant(db):
    app = apps.create(db, OWNER, ORGS, dict(META, permissions=["storage"]), APP)
    apps.data(db, OWNER, ORGS, app["id"], 1, "storage.set", dict(key="업무", value=True))
    apps.publish(db, OWNER, ORGS, dict(app, permissions=[]), APP)
    item, = apps.personal(db, OWNER, ORGS, dict(action="personal", method="list"))["items"]
    assert not item["connected"] and not item["canRestore"]
    with pytest.raises(HTTPException):
        apps.personal(db, OWNER, ORGS, dict(action="personal", method="restore", id=app["id"], version=2,
                      dataset=item["dataset"], revision=item["revision"], confirm=True))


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


def current(db, user):
    app, = apps.catalog(db, user, ORGS)["items"]
    return app


def test_releases_are_pinned_until_chosen_and_old_packages_are_not_redistributed(db):
    initial = apps.create(db, OWNER, ORGS, dict(META, permissions=["storage"]), APP)
    key = initial["id"]
    edit(db, OWNER, "share", initial, orgs=["도청"], users=[])
    edit(db, MEMBER, "add", initial, permissions=["storage"])
    apps.data(db, MEMBER, ORGS, key, 1, "storage.set", dict(key="k", value="member-only"))
    first, _ = apps.resolve(db, MEMBER, ORGS, key, 1)
    release = dict(initial, name="새 재고 확인", short="품목별 수량 확인", permissions=["storage", "files.read"], notes="원문 읽기")
    for user, params in [(MEMBER, dict(release, confirm=True)), (OWNER, release), (OWNER, dict(release,confirm=1)),
                         (OWNER, dict(release, latest=2, confirm=True)), (OWNER, dict(release, confirm=True, version=9))]:
        with pytest.raises(HTTPException):
            apps.publish(db, user, ORGS, params, b"version-two")
    second = apps.publish(db, OWNER, ORGS, dict(release, confirm=True), b"version-two")
    assert second["version"] == second["latest"] == 2
    assert [v["version"] for v in second["versions"]] == [2, 1]
    assert second["short"] == second["versions"][0]["short"] == "품목별 수량 확인"
    assert current(db, MEMBER)["short"] == ""
    assert second["versions"][0]["notes"] == "원문 읽기"
    assert second["versions"][0]["permissions"] == ["files.read", "storage"]
    assert "member-only" not in str(second)
    pinned = current(db, MEMBER)
    assert pinned["version"] == 1 and pinned["latest"] == 2 and pinned["name"] == initial["name"]
    assert not any(field in str(pinned) for field in ("_grant", "grant_key", "version-two"))
    assert apps.resolve(db, MEMBER, ORGS, key, 1)[1] == APP
    assert apps.authorize(db, MEMBER, ORGS, key, 1, grant=first["_grant"])["installed"]
    accept = dict(target=2, latest=2, permissions=second["permissions"], confirm=True)
    for invalid in (dict(confirm=False), dict(confirm="yes"), dict(target=True), dict(latest=1), dict(permissions=[])):
        with pytest.raises(HTTPException):
            edit(db, MEMBER, "switch", pinned, **{**accept, **invalid})
    edit(db, MEMBER, "switch", pinned, **accept)
    assert apps.resolve(db, MEMBER, ORGS, key, 2)[1] == b"version-two"
    assert apps.data(db, MEMBER, ORGS, key, 2, "storage.get", dict(key="k")) == "member-only"
    with pytest.raises(HTTPException):
        apps.authorize(db, MEMBER, ORGS, key, 1, grant=first["_grant"])
    edit(db, MEMBER, "switch", second, target=1, latest=2, permissions=["storage"])
    assert apps.resolve(db, MEMBER, ORGS, key, 1)[1] == APP
    with pytest.raises(HTTPException):
        apps.authorize(db, MEMBER, ORGS, key, 1, grant=first["_grant"])
    third = apps.publish(db, OWNER, ORGS, dict(second, name="안내", permissions=[]), b"v3")
    edit(db, OWNER, "share", third, orgs=["시청", "도청"], users=[])
    assert [v["version"] for v in current(db, MEMBER)["versions"]] == [3, 2, 1]
    newest = current(db, THIRD)
    assert [v["version"] for v in newest["versions"]] == [3]
    edit(db, THIRD, "add", newest, permissions=[])
    for action in ("switch", "restore"):
        with pytest.raises(HTTPException):
            edit(db, THIRD, action, newest, target=1, latest=3, permissions=["storage"], confirm=True)
    for rejected in (dict(confirm=False), dict(permissions=[]), dict(latest=2)):
        with pytest.raises(HTTPException):
            edit(db, OWNER, "restore", third,
                 **{**dict(target=1, latest=3, permissions=["storage"], confirm=True), **rejected})
    edit(db, OWNER, "restore", third, target=1, latest=3, permissions=["storage"], confirm=True)
    restored = current(db, OWNER)
    assert restored["latest"] == restored["version"] == 4
    assert restored["short"] == ""
    assert restored["name"] == initial["name"] and restored["permissions"] == ["storage"]
    assert apps.resolve(db, OWNER, ORGS, key, 4)[1] == APP
    assert [r[0] for r in db.execute("SELECT content FROM galpi_plugin_versions ORDER BY version")] == [
        APP, b"version-two", b"v3", APP]
    assert [v["version"] for v in current(db, MEMBER)["versions"]] == [4, 2, 1]
    assert [v["version"] for v in current(db, THIRD)["versions"]] == [4, 3]
    assert apps.resolve(db, THIRD, ORGS, key, 3)[1] == b"v3"


def test_reinstall_and_reshare_cannot_reactivate_old_tickets(db):
    item = apps.create(db, OWNER, ORGS, META, APP)
    key = item["id"]
    edit(db, OWNER, "share", item, users=[], orgs=["도청"])
    edit(db, MEMBER, "add", item)
    for revoke in ("remove", "unshare"):
        old, _ = apps.resolve(db, MEMBER, ORGS, key, 1)
        if revoke == "remove":
            edit(db, MEMBER, "remove", item)
        else:
            edit(db, OWNER, "share", item, users=[], orgs=[])
            edit(db, OWNER, "share", item, users=[], orgs=["도청"])
        assert not db.execute("SELECT 1 FROM galpi_plugin_history WHERE account=?", (MEMBER,)).fetchone()
        edit(db, MEMBER, "add", item)
        with pytest.raises(HTTPException):
            apps.authorize(db, MEMBER, ORGS, key, 1, grant=old["_grant"])
        new, _ = apps.resolve(db, MEMBER, ORGS, key, 1)
        assert new["workKey"] != old["workKey"]
        with pytest.raises(HTTPException):
            apps.work_history(db, MEMBER, old)
        assert apps.authorize(db, MEMBER, ORGS, key, 1, grant=new["_grant"])["installed"]


def test_work_history_groups_only_static_packages_or_matching_url_and_login_mode(db):
    initial = apps.create(db, OWNER, ORGS, META, APP)
    url = b"https://app.internal/"
    item = initial
    for kind, content, previous in [
        ("url", url, []), ("url", b"login:" + url, []), ("url", b"login:" + url + b"other", []),
        ("zip", b"static-package", [1]), ("url", b"login:" + url, [3]), ("html", APP, [5, 1]),
    ]:
        item = apps.publish(db, OWNER, ORGS, dict(item, kind=kind), content)
        issued, _ = apps.resolve(db, OWNER, ORGS, item["id"], item["version"])
        assert apps.work_history(db, OWNER, issued)[1] == previous
        assert item["workKey"] == initial["workKey"]
