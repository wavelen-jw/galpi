"""Publication of an edition confers no other service, installation or personal data."""
import pytest
from starlette.exceptions import HTTPException

from galpi import plugin_store as apps
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_plugin_authenticated import APP as SERVICE, PERSON, WRITE, api, form, service
from tests.galpi.test_plugin_bridge import command, denied
from tests.galpi.test_plugin_store import APP, MEMBER, META, ORGS, OWNER, THIRD, current, db, edit
from tests.galpi.test_plugins import FRAME, URL, upload
from tests.galpi.test_website import site


def publish(db, key, version, *, owner=OWNER, scope="", status="public", orgs=ORGS):
    db.execute("""INSERT INTO galpi_market
        (kind,source,owner,version,revision,status,scope,org,field,tags,example,created)
        VALUES('plugin',?,?,?,1,?,?,?,'예산·회계','{}','예산 현황 조회',1)
        ON CONFLICT (kind,source) DO UPDATE SET version=excluded.version,status=excluded.status,
        scope=excluded.scope,org=excluded.org""", (key, owner, str(version), status, "org" if scope else "all", scope))
    apps.revoke_market(db, key, orgs)


def test_market_pin_is_distinct_from_ordinary_shares_and_latest_release(db):
    app = apps.create(db, OWNER, ORGS, {**META, "permissions": ["storage"]}, APP)
    key = app["id"]
    publish(db, key, 1, status="pending")
    assert not apps.catalog(db, MEMBER, ORGS)["items"]
    publish(db, key, 1, scope="시청")
    assert not apps.catalog(db, MEMBER, ORGS)["items"]
    assert current(db, THIRD)["marketVersion"] == 1
    with pytest.raises(HTTPException):
        apps.preview(db, MEMBER, ORGS, key, 1)
    edit(db, OWNER, "share", app, users=[], orgs=["도청"])
    assert current(db, MEMBER)["direct"] and "marketVersion" not in current(db, MEMBER)
    edit(db, THIRD, "add", app, permissions=["storage"])
    issued = apps.resolve(db, THIRD, ORGS, key, 1)[0]
    second = apps.publish(db, OWNER, ORGS, dict(app, name="개별 공유 갱신"), b"private")
    public = current(db, THIRD)
    assert not public["direct"] and public["version"] == public["latest"] == 1
    assert len(public["versions"]) == 1 and second["name"] not in str(public)
    with pytest.raises(HTTPException):
        apps.preview(db, THIRD, ORGS, key, 2, content=True)
    assert current(db, MEMBER)["latest"] == 2
    edit(db, MEMBER, "add", second, permissions=["storage"])
    publish(db, key, 1)
    edit(db, OWNER, "share", second, users=[], orgs=[])
    # No promotion of an unpublished installation when direct access ends.
    assert current(db, MEMBER)["version"] == 1 and not current(db, MEMBER)["installed"]
    with pytest.raises(HTTPException):
        apps.resolve(db, MEMBER, ORGS, key, 2)
    publish(db, key, 2)
    assert current(db, THIRD)["version"] == 1 and current(db, THIRD)["latest"] == 2
    assert apps.authorize(db, THIRD, ORGS, key, 1, grant=issued["_grant"])
    edit(db, THIRD, "switch", app, target=2, latest=2, permissions=["storage"])
    assert apps.resolve(db, THIRD, ORGS, key, 2)[1] == b"private"
    apps.data(db, THIRD, ORGS, key, 2, "storage.set", {"key":"내역","value":"보존"})
    edit(db, OWNER, "share", second, users=[], orgs=["도청"])
    edit(db, MEMBER, "add", second, permissions=["storage"])
    publish(db, key, 2, status="stopped")
    assert not apps.catalog(db, THIRD, ORGS)["items"]
    assert current(db, MEMBER)["installed"] and current(db, MEMBER)["direct"]
    publish(db, key, 2)
    assert not current(db, THIRD)["installed"]
    edit(db, OWNER, "delete", second)
    assert db.execute("SELECT count(*) FROM galpi_market WHERE source=?", (key,)).fetchone()[0] == 0
    retained, = apps.personal(db, THIRD, ORGS, dict(method="list"))["items"]
    assert not retained["connected"]


def test_direct_access_survives_withdrawal_but_does_not_follow_a_different_publication(db):
    first = apps.create(db, OWNER, ORGS, META, APP)
    key = first["id"]
    edit(db, OWNER, "share", first, users=[], orgs=["시청"])
    edit(db, THIRD, "add", first)
    grant = apps.resolve(db, THIRD, ORGS, key, 1)[0]["_grant"]
    draft = current(db, THIRD)["workKey"]
    publish(db, key, 1)
    assert apps.authorize(db, THIRD, ORGS, key, 1, grant=grant)["workKey"] == draft
    publish(db, key, 1, status="stopped")
    assert apps.authorize(db, THIRD, ORGS, key, 1, grant=grant)["workKey"] == draft
    second = apps.publish(db, OWNER, ORGS, dict(first, name="새 공개 버전"), b"v2")
    publish(db, key, 2)
    assert current(db, THIRD)["installed"]
    edit(db, OWNER, "share", second, users=[], orgs=[])
    assert not current(db, THIRD)["installed"] and current(db, THIRD)["version"] == 2
    with pytest.raises(HTTPException):
        apps.authorize(db, THIRD, ORGS, key, 1, grant=grant)


def test_preview_has_no_bridge_statistic_or_installation_and_rechecks_scope(browsers):
    owner, receiver = browsers(), browsers()
    register(owner)
    register(receiver, SECOND)
    app = upload(owner, "create", permissions=["ai","storage"]).json()
    host = owner.web
    uid = owner.headers["X-Galpi-Workspace"]
    account = receiver.headers["X-Galpi-Workspace"]
    key = app["id"]

    def uses():
        with host.db() as db:
            return db.execute("""SELECT coalesce(sum(uses),0) FROM galpi_market_activity
                WHERE kind='plugin' AND source=? AND account=?""", (key,account)).fetchone()[0]

    assert command(receiver, app, "preview-release").status_code == 403
    with host.db() as db:
        publish(db, key, 1, owner=uid)
    trial = command(receiver, app, "preview-release").json()
    assert "resume" not in trial and uses() == 0
    page = receiver.get(trial["src"],headers=FRAME)
    assert page.is_success and "<p>app</p>" in page.text
    assert "galpi.plugin.v1" not in page.text and "galpiWork" not in page.text
    denied(receiver, trial["run"])
    assert not uses() and command(receiver, app, "run").status_code == 403
    assert command(receiver, app, "add", permissions=app["permissions"]).is_success
    ticket = command(receiver, app, "run").json()
    assert uses() == 0
    for _ in range(2):
        assert receiver.get(ticket["src"], headers=FRAME).is_success
    assert uses() == 1
    with host.db() as db:
        publish(db, key, 1, owner=uid, status="stopped")
    for launch in (trial, ticket):
        assert receiver.get(launch["src"], headers=FRAME).status_code == 403
    denied(receiver, ticket["run"])


def test_publication_does_not_expand_internal_service_access(service):
    owner, receiver, host, calls = service
    app = form(owner, "create").json()
    uid = owner.headers["X-Galpi-Workspace"]
    account = receiver.headers["X-Galpi-Workspace"]
    with owner.web.db() as db:
        publish(db, app["id"], 1, owner=uid, orgs=host.orgs)
    trial = command(receiver, app, "preview-release", serviceUrl=SERVICE, credentials=PERSON).json()
    assert receiver.get(trial["src"], headers=FRAME).is_success
    assert api(receiver, trial, WRITE, "POST", body="{}", approved=True).status_code == 403
    host.orgs[account] = "다른 기관"
    before = len(calls)
    assert receiver.get(trial["src"], headers=FRAME).status_code == 403
    assert command(receiver, app, "preview-release").status_code == 403
    assert not receiver.post(URL, json={"action":"list"}).json()["items"]
    assert command(receiver, app, "add", permissions=[]).status_code == 403
    assert len(calls) == before
