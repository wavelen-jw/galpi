"""Bundle access, including old links and pending reviews, requires an explicit opt-in."""
from tests.galpi.test_accounts import SESSION, browsers
from tests.galpi.test_personal_skills import act
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_plugins import upload
from tests.galpi.test_tool_bundles import INFO, create, ref, share
from tests.galpi.test_tool_market import OTHER, SKILL, find, four, market, publish
from tests.galpi.test_website import site


FLAG = "GALPI_TOOL_BUNDLES"


def test_pause_preserves_private_shared_published_and_pending_editions(four, monkeypatch):
    owner, member, direct, admin = four
    monkeypatch.setenv(FLAG, "1")
    assert owner.get(SESSION).json()["toolBundles"] and market(owner)["toolBundles"]
    skill = act(owner, "save", **SKILL).json()["key"]
    publish(owner, find(owner, skill))
    refs = [ref("skill", skill)]
    group = share(owner, create(owner, refs), orgs=[OTHER])
    uid = group["id"]
    publish(owner, group)
    listing = find(member, uid)
    market(member, "pin", listing, pinned=True)
    market(member, "report", listing, reason="게시본 확인")
    market(admin, "approval", approval=True, ops=True)
    market(owner, "bundle.update", find(owner, uid), members=refs, name="신청본", description="새 설명")
    publish(owner, find(owner, uid))
    pending = find(admin, uid, ops=True)
    report, = market(admin, ops=True)["reports"]
    assert pending["status"] == "pending" and find(direct, uid)["direct"]
    draft = find(owner, uid)

    for value in ("0", "invalid", ""):
        monkeypatch.setenv(FLAG, value)
        assert not find(member, uid) and not member.get(SESSION).json().get("toolBundles")
    monkeypatch.delenv(FLAG)
    for client in (owner, member, direct):
        catalog = market(client)
        assert not catalog.get("toolBundles") and not client.get(SESSION).json().get("toolBundles")
        assert "bundleAccounts" not in catalog and "bundleOrgs" not in catalog
        assert uid not in str(catalog) and all(x["kind"] != "bundle" for x in catalog["items"])
    dashboard = market(admin, ops=True)
    assert dashboard["approval"] and not dashboard["reports"] and uid not in str(dashboard)
    market(owner, "bundle.create", members=refs, **INFO, status=403)
    market(owner, "bundle.delete", draft, confirm=True, status=403)
    market(owner, "withdraw", draft, status=403)
    market(member, "shortcuts", id=uid, status=403)
    market(member, "addSelected", listing, selected=[], status=403)
    market(member, "pin", listing, pinned=False, status=403)
    market(admin, "approve", pending, ops=True, status=403)
    market(admin, "resolve", report=report["id"], ops=True, status=409)
    market(member, "pin", find(member, skill), pinned=True)
    market(member, "report", find(member, skill), reason="개별 도구 확인")
    visible, = market(admin, ops=True)["reports"]
    assert visible["source"] == skill
    market(admin, "resolve", report=visible["id"], ops=True)

    monkeypatch.setenv(FLAG, "1")
    assert find(member, uid)["pinned"] and find(member, uid)["version"] == "1"
    assert find(member, skill)["pinned"] and find(direct, uid)["direct"]
    assert report in market(admin, ops=True)["reports"]
    market(admin, "approve", pending, ops=True)
    assert find(member, uid)["name"] == "신청본"


def test_legacy_market_can_publish_review_and_stop_plugins_without_bundle_schema(four, monkeypatch):
    owner, member, _, admin = four
    monkeypatch.delenv(FLAG, raising=False)
    with owner.web.db() as db:
        db.pg.execute("DROP TABLE galpi_market_bundles")
        db.pg.execute("ALTER TABLE galpi_market DROP COLUMN bundle_review, DROP COLUMN bundle_edition")
        db.pg.execute("ALTER TABLE galpi_market DROP CONSTRAINT galpi_market_tool_kind_check")
        db.pg.execute("""ALTER TABLE galpi_market ADD CONSTRAINT galpi_market_kind_check
            CHECK(kind IN ('skill','plugin','connector'))""")
    app = upload(owner, "create", permissions=["storage"]).json()
    uid = app["id"]
    publish(owner, find(owner, uid))
    market(admin, "approval", approval=True, ops=True)
    assert release(owner, app, confirm="true").is_success
    for action in ("reject", "withdraw", "approve"):
        publish(owner, find(owner, uid))
        assert find(member, uid)["version"] == "1"
        if action == "withdraw":
            market(owner, action, find(owner, uid))
        else:
            market(admin, action, find(admin, uid, ops=True), ops=True)
    assert find(member, uid)["version"] == "2"
    market(owner, "stop", find(owner, uid))
    assert not find(member, uid)
