"""Publication, revocation and reconfirmation across live member sessions."""
import json

from tests.galpi.test_accounts import browsers, register, SECOND
from tests.galpi.test_plugin_bridge import bridge, command, denied
from tests.galpi.test_plugins import URL, FRAME, upload
from tests.galpi.test_website import site


def publish(c, item, **values):
    data = dict(action="publish", id=item["id"], version=item["version"], latest=item["latest"],
                name="업무 등록", kind="html", permissions=json.dumps(["ai", "storage"]), notes="AI 연계")
    return c.post(URL, data={**data, **values}, files={"file": ("app.html", b"<p>v2</p>", "text/html")})


def test_publication_does_not_grant_access_or_revive_previous_runs(browsers, site):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND, name="가상 수신자")
    first = upload(a, "create", permissions=["storage"]).json()
    recipients = a.post(URL, json=dict(action="people", query="수신자")).json()["accounts"]
    assert len(recipients) == 1
    assert command(a, first, "share", users=list(recipients), orgs=[]).is_success
    assert command(b, first, "add", permissions=["storage"]).is_success
    old = command(b, first, "run").json()
    author = command(a, first, "run").json()
    assert not old["previousWork"] and old["resume"] != author["resume"]
    assert "_grant" not in json.dumps(old)
    assert publish(b, first, confirm="true").status_code == 403
    assert publish(a, first, confirm="no").status_code == 409
    assert publish(a, first, latest="").status_code == 400
    second = publish(a, first, confirm="true").json()
    assert second["latest"] == second["version"] == 2
    assert publish(a, first, confirm="true").status_code == 409
    assert b.post(URL, json=dict(action="check", run=old["run"])).json() is True
    assert b"<p>app</p>" in b.get(old["src"], headers=FRAME).content
    listing = b.post(URL, json=dict(action="list")).json()["items"][0]
    assert "_grant" not in str(listing) and "grant_key" not in str(listing)
    assert listing["version"] == 1 and listing["latest"] == 2
    assert command(b, second, "run").status_code == 409
    target = dict(latest=2, target=2, permissions=second["permissions"])
    for bad in [None, "true", False, 1]:
        assert command(b, first, "switch", **target, confirm=bad).status_code == 409
    assert command(b, first, "switch", **target, confirm=True).is_success
    assert b.post(URL, json=dict(action="check", run=old["run"])).json() is False
    new = command(b, second, "run").json()
    assert new["resume"] != old["resume"]
    assert new["previousWork"] == [dict(version=1, resume=old["resume"])]
    assert "work_key" not in str(new) and author["resume"] not in str(new)
    assert b"<p>v2</p>" in b.get(new["src"], headers=FRAME).content
    assert bridge(b, new["run"], "ai").is_success
    back = dict(latest=2, target=1, permissions=["storage"])
    assert command(b, second, "restore", **back).status_code == 403
    assert command(b, second, "switch", **back).is_success
    rollback = command(b, first, "run").json()
    assert rollback["resume"] == old["resume"]
    assert rollback["previousWork"] == [dict(version=2, resume=new["resume"])]
    assert b.get(old["src"], headers=FRAME).status_code == 403
    denied(b, new["run"], 409)
    assert command(b, first, "switch", **target, confirm=True).is_success
    denied(b, new["run"])
    active = command(b, second, "run").json()
    third = command(a, second, "restore", **back).json()["items"][0]
    assert third["version"] == 3 and third["permissions"] == ["storage"]
    assert b.post(URL, json=dict(action="check", run=active["run"])).json() is True
    restored = command(a, third, "run").json()
    assert first["workKey"] == second["workKey"] == third["workKey"] != listing["workKey"]
    assert restored["previousWork"][1] == dict(version=1, resume=author["resume"])
    assert b"<p>app</p>" in a.get(restored["src"], headers=FRAME).content
    assert command(a, third, "share", users=[], orgs=[]).is_success
    assert b.post(URL, json=dict(action="check", run=active["run"])).json() is False
    denied(b, active["run"])
    assert all(not m.inputs for m in site.models)


def test_market_update_exposes_only_own_installed_work_and_no_old_executable(browsers):
    from tests.galpi.test_plugin_market import publish as offer

    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    item = upload(a, "create").json()
    uid = a.headers["X-Galpi-Workspace"]
    key = item["id"]
    with a.web.db() as db:
        offer(db, key, 1, owner=uid)
    assert command(b, item, "add", permissions=[]).is_success
    old = command(b, item, "run").json()
    unpublished = publish(a, item, confirm="true").json()
    update = publish(a, unpublished).json()
    with a.web.db() as db:
        offer(db, key, 3, owner=uid)
    assert "previousWork" not in command(b, update, "preview-release").json()
    change = dict(latest=3, target=3, permissions=update["permissions"])
    assert command(b, item, "switch", **change).status_code == 409
    assert command(b, item, "run").json()["resume"] == old["resume"]
    assert command(b, item, "switch", **change, confirm=True).is_success
    current = command(b, update, "run").json()
    assert current["previousWork"] == [dict(version=1, resume=old["resume"])]
    assert command(b, item, "preview-release").status_code == 403
    assert b.get(old["src"], headers=FRAME).status_code == 409
    with a.web.db() as db:
        offer(db, key, 3, owner=uid, status="stopped")
        offer(db, key, 3, owner=uid)
    assert command(b, update, "run").status_code == 403
    assert command(b, update, "add", permissions=update["permissions"]).is_success
    fresh = command(b, update, "run").json()
    assert not fresh["previousWork"] and fresh["resume"] != current["resume"]


def test_release_is_session_scoped_and_idempotent(browsers):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    item = upload(a, "create").json()
    for ticket in (upload(a, "preview").json(), command(a, item, "run").json()):
        request = dict(action="release", run=ticket["run"])
        assert b.post(URL, json=request).is_success
        assert a.get(ticket["src"], headers=FRAME).status_code == 200
        for _ in range(2):
            assert a.post(URL, json=request).is_success
        assert a.get(ticket["src"], headers=FRAME).status_code == 410
