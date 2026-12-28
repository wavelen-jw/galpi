"""Emergency holds apply to an exact edition across direct and market routes."""
from tests.galpi.test_accounts import browsers
from tests.galpi.test_plugin_bridge import bridge, command, denied
from tests.galpi.test_plugin_personal import personal
from tests.galpi.test_plugin_saved_work import DRAFT, ref, save, verify, work
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_plugins import FRAME, URL, upload
from tests.galpi.test_tool_market import ORG, OTHER, find, four, market, publish
from tests.galpi.test_website import site


def edition(admin, app):
    return next(item for item in market(admin, ops=True)["editions"]
                if item["id"] == app["id"] and item["version"] == str(app["version"]))


def test_direct_hold_stops_current_execution_without_erasing_personal_work(four, site):
    author, other, member, admin = four
    app = upload(author, "create", permissions=["ai", "storage"]).json()
    assert command(author, app, "share", users=[], orgs=[OTHER]).is_success
    assert command(member, app, "add", permissions=app["permissions"]).is_success
    trial = command(member, app, "preview-release").json()
    live = command(member, app, "run").json()
    run = live["run"]
    assert member.get(trial["src"], headers=FRAME).is_success
    assert member.get(live["src"], headers=FRAME).is_success
    record = save(member, run)
    assert bridge(member, run, "storage.set", action="storage", key="note", value="개인 업무").is_success
    current = edition(admin, app)
    assert current["direct"] and not current["market"]
    market(admin, "block", current, reason="비공개 관리자 메모", ops=True)
    assert command(member, app, "check", run=run).json() is False
    assert command(member, app, "check", run=run, explain=True).json() == {"blocked": True}
    assert member.get(live["src"], headers=FRAME).status_code == 403
    denied(member, run)
    for user in (author, member):
        listing, = user.post(URL, json={"action": "list"}).json()["items"]
        assert listing["blocked"] and listing["installed"] and listing["versions"][0]["blocked"]
        assert "비공개 관리자 메모" not in str(listing) + str(market(user))
        assert command(user, app, "preview-release").status_code == 403
        assert command(user, app, "run").status_code == 403
    assert command(author, app, "share", users=[], orgs=[ORG, OTHER]).status_code == 403
    assert not find(other, app["id"])
    work(member, "save", run=run, **ref(record), draft=DRAFT, status=403)
    verify(member, record)
    work(author, "read", **ref(record), status=404)
    token, = personal(member).json()["items"]
    assert not token["connected"] and not token["canRestore"]
    assert personal(member, "read", id=app["id"], dataset=token["dataset"]).json()["entries"][0]["value"] == "개인 업무"
    assert not personal(author).json()["items"]

    market(admin, "unblock", edition(admin, app), reason="검토 완료", ops=True)
    # No check was made on this preview while blocked. It must still be retired.
    assert member.get(trial["src"], headers=FRAME).status_code == 403
    assert member.get(live["src"], headers=FRAME).status_code == 403
    denied(member, run)
    fresh = command(member, app, "run").json()
    assert fresh["resume"] == live["resume"]
    verify(member, record, run=fresh["run"])
    assert bridge(member, fresh["run"], "storage.get", action="storage", key="note").json() == "개인 업무"
    assert all(not model.inputs for model in site.models)


def test_held_direct_edition_does_not_block_the_market_edition_or_corrected_release(four):
    author, member, direct, admin = four
    first = upload(author, "create").json()
    publish(author, find(author, first["id"]))
    second = release(author, first, confirm="true").json()
    assert command(author, second, "share", users=[], orgs=[ORG, OTHER]).is_success
    market(admin, "block", edition(admin, second), reason="재검토 필요", ops=True)
    assert command(direct, second, "add", permissions=second["permissions"]).status_code == 403
    assert command(member, second, "preview-release").status_code == 403
    card = find(member, first["id"])
    assert card["version"] == "1" and card["available"]
    assert command(member, first, "add", permissions=[]).is_success
    live = command(member, first, "run").json()
    assert command(member, first, "switch", latest=2, target=2, permissions=second["permissions"],
                   confirm=True).status_code == 403
    assert member.get(live["src"], headers=FRAME).is_success

    assert command(author, second, "share", users=[], orgs=[OTHER]).is_success
    third = release(author, second).json()
    assert third["version"] == 3 and not third["blocked"]
    assert command(author, third, "restore", latest=3, target=2,
                   permissions=second["permissions"]).status_code == 403
    assert command(direct, third, "add", permissions=third["permissions"]).is_success
    assert command(direct, third, "run").is_success
    assert command(member, first, "check", run=live["run"]).json() is True
    assert find(member, first["id"])["marketVersion"] == "1"
