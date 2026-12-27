"""An account can group references, never transfer their grants, state, or identities."""
from tests.core.test_app import send
from tests.galpi.test_accounts import LUNA, SECOND, browsers, register
from tests.galpi.test_connector_admin import FIRST, operator
from tests.galpi.test_connector_use import setup, user as query_source
from tests.galpi.test_market_dashboard import entry, market_screen
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_plugin_bridge import bridge, command
from tests.galpi.test_plugin_saved_work import DRAFT, verify, work
from tests.galpi.test_plugins import FRAME, URL, upload as app_upload
from tests.galpi.test_tool_market import ORG, OTHER, SKILL, account, find, four, market, publish
from tests.galpi.test_website import site
from tests.galpi.test_writing import compose


INFO = dict(name="예산 집행 검토", description="자료를 조회하고 검토 결과를 작성합니다.")


def ref(kind, key):
    return dict(kind=kind, id=key)


def create(owner, members):
    response = market(owner, "bundle.create", members=members, **INFO)
    return next(x for x in response["items"] if x["id"] == response["bundleId"] and x["kind"] == "bundle")


def share(owner, item, *, users=(), orgs=(), status=200):
    response = market(owner, "bundle.share", item, users=list(users), orgs=list(orgs),
                      shareRevision=item["shareRevision"], status=status)
    if status == 200:
        return next(x for x in response["items"] if x["id"] == item["id"])


def test_only_visible_source_references_can_be_grouped(four):
    owner, member, _, _ = four
    private = act(owner, "save", **SKILL).json()
    source = ref("skill", private["key"])
    market(member, "bundle.create", members=[source], **INFO, status=403)
    for bad in [[], [source, source], [None], [dict(source, prompt="금지")], [dict(source, kind="other")]]:
        market(owner, "bundle.create", members=bad, **INFO, status=400)
    for invalid in [dict(name="  "), dict(name="이"*81), dict(description="설"*2001)]:
        market(owner, "bundle.create", members=[source], **{**INFO, **invalid}, status=400)
    bundle = create(owner, [source])
    assert bundle["members"] == [source] and not bundle["published"] and bundle["owned"]
    assert not find(member, bundle["id"])
    market(owner, "bundle.create", members=[ref("bundle", bundle["id"])], **INFO, status=400)
    market(member, "bundle.update", bundle, members=[source], **INFO, status=403)
    market(owner, "bundle.delete", bundle, confirm=False, status=400)
    with owner.web.db() as db:
        row, = db.execute("SELECT members FROM galpi_market_bundles WHERE id=?", (bundle["id"],)).fetchone()
        assert row == [source]


def test_person_and_organization_sharing_never_expose_a_private_source(four):
    owner, member, other, admin = four
    file = upload(owner, "private-guide.txt", "제작자만 보는 지침 자료")
    skill = act(owner, "save", **SKILL, attachments=[dict(source=file, role="knowledge", share=False)]).json()
    app = app_upload(owner, "create", permissions=["storage"]).json()
    run = command(owner, app, "run").json()["run"]
    record = work(owner, "save", run=run, revision="", title="비공개 개인 작업", draft=DRAFT)["item"]
    members = [ref("skill", skill["key"]), ref("plugin", app["id"])]
    bundle = create(owner, members)
    directory = owner.post(URL, json=dict(action="people", query="가상 사용자")).json()["accounts"]
    person, = [key for key, label in directory.items() if label.endswith(" · t***@example.org")]
    share(owner, bundle, users=[account(member)], status=400)
    share(owner, bundle, orgs=["미등록 기관"], status=400)
    current = share(owner, bundle, users=[person])
    assert current["shareUsers"] == [person] and current["shareOrgs"] == []
    assert person in market(owner)["bundleAccounts"]
    share(owner, bundle, status=409)
    assert not find(other, bundle["id"])
    direct = find(member, bundle["id"])
    assert direct["direct"] and direct["members"] == [None, None]
    assert not {"shareUsers", "shareOrgs", "shareRevision"} & direct.keys()
    for hidden in [person, account(owner), file, skill["key"], SKILL["title"], SKILL["prompt"], app["id"],
                   "private-guide.txt", record["title"], record["key"], DRAFT["excerpt"], run, "workUpdated"]:
        assert hidden not in str(direct)
    assert person not in str(market(member))
    assert act(member, "get", key=skill["key"]).status_code == 403
    assert command(member, app, "add", permissions=app["permissions"]).status_code == 403
    assert not work(member)["items"]
    share(member, current, orgs=[OTHER], status=403)
    market(member, "bundle.delete", direct, confirm=True, status=403)
    current = share(owner, current, orgs=[OTHER])
    assert not find(member, current["id"]) and find(other, current["id"])["direct"]
    assert not find(admin, current["id"])
    share(owner, current)
    assert not find(other, current["id"])


def test_member_grants_stay_independent_of_listing_pin_and_withdrawal(four, site):
    owner, member, outsider, _ = four
    skill = act(owner, "save", **SKILL).json()
    app = app_upload(owner, "create", permissions=["storage"]).json()
    publish(owner, find(owner, skill["key"]))
    publish(owner, find(owner, app["id"]))
    refs = [ref("skill", skill["key"]), ref("plugin", app["id"])]
    bundle = create(owner, refs)
    publish(owner, bundle, scope="all")
    key = bundle["id"]
    visible = find(member, key)
    assert visible["members"] == refs
    assert find(outsider, key)["members"] == [None, None]
    market(member, "pin", visible, pinned=True)
    assert find(member, key)["pinned"]
    for source in refs:
        tool = find(member, source["id"])
        assert not tool["installed"] and not tool["pinned"]
    assert command(member, app, "run").status_code == 403
    assert command(member, app, "add", permissions=[]).status_code == 409
    assert command(member, app, "add", permissions=app["permissions"]).is_success
    ticket = command(member, app, "run").json()
    assert member.get(ticket["src"], headers=FRAME).is_success
    run = ticket["run"]
    record = work(member, "save", run=run, draft=DRAFT, revision="", title="2026년 예산")["item"]
    assert bridge(member, run, "storage.set", action="storage", key="balance", value=25000).is_success
    assert act(member, "add", **pin(skill), added=True).is_success
    # Editing retires the listing, leaving the independent installation and open work intact.
    market(owner, "bundle.update", find(owner, key), members=refs[::-1], **INFO)
    assert not find(member, key)
    assert member.get(ticket["src"], headers=FRAME).is_success
    verify(member, record, run=run)
    assert find(member, skill["key"])["installed"] and not work(owner)["items"]
    publish(owner, find(owner, key), scope="all")
    assert find(member, key)["members"] == refs[::-1]
    market(owner, "stop", find(owner, app["id"]))
    assert member.get(ticket["src"], headers=FRAME).status_code == 403
    assert bridge(member, run, "storage.get", action="storage", key="balance").status_code == 403
    assert find(member, key)["members"] == [None, refs[0]]
    assert find(member, skill["key"])["installed"]
    market(owner, "stop", find(owner, key))
    assert not find(member, key)
    market(member, "pin", visible, pinned=True, status=403)
    assert find(member, skill["key"])["installed"]
    chat = LUNA + "/chats/" + member.post(LUNA + "/chats").json()["id"]
    send(member, chat, "자료 검토", onedit=compose(**pin(skill)))
    wire = str(site.models[0].inputs[-1])
    assert SKILL["prompt"] in wire and INFO["description"] not in wire
    market(owner, "bundle.delete", find(owner, key), confirm=True)
    assert not find(owner, key)
    verify(member, record)
    assert find(member, skill["key"])["installed"]


def test_bundle_admin_approval_reviews_only_the_submitted_edition(four):
    owner, member, outsider, admin = four
    app = app_upload(owner, "create").json()
    refs = [ref("plugin", app["id"])]
    bundle = share(owner, create(owner, refs), orgs=[OTHER])
    key = bundle["id"]
    market(admin, "approval", approval=True, ops=True)
    publish(owner, bundle)
    assert find(outsider, key)["direct"] and not find(member, key)
    pending = find(admin, key, ops=True)
    assert pending["status"] == "pending" and pending["materials"] == ["구성 도구 1개"]
    assert all(hidden not in str(pending) for hidden in (app["id"], app["name"], "shareUsers", "members"))
    market(admin, "reject", pending, ops=True)
    assert not find(member, key)
    publish(owner, find(owner, key))
    pending = find(admin, key, ops=True)
    current = find(owner, key)
    revised = dict(name="새로운 비공개 묶음", description="개정안 검토", members=refs)
    market(owner, "bundle.update", current, **revised)
    market(owner, "bundle.update", current, **revised, status=409)
    market(admin, "approve", pending, ops=True, status=409)
    assert not find(member, key) and find(outsider, key)["name"] == revised["name"]
    assert revised["name"] not in str(market(admin, ops=True))
    publish(owner, find(owner, key))
    market(admin, "approve", find(admin, key, ops=True), ops=True)
    listed = find(member, key)
    assert listed["published"] and listed["name"] == revised["name"] and listed["members"] == [None]
    market(member, "report", listed, reason="묶음 확인 요청")
    report, = market(admin, ops=True)["reports"]
    assert report["name"] == revised["name"]
    market(admin, "stop", listed, ops=True)
    assert not find(member, key) and find(outsider, key)["direct"]
    publish(owner, find(owner, key))
    pending = find(admin, key, ops=True)
    market(owner, "stop", find(owner, key))
    market(admin, "approve", pending, ops=True, status=409)
    assert not find(member, key)


def test_connector_members_apply_role_model_and_own_publication_on_every_read(operator, browsers):
    owner, member, other = operator, browsers(), browsers()
    register(member, SECOND)
    register(other, "third@example.org")
    owner.web.connectors.organizations.update({account(owner): ORG, account(member): ORG, account(other): OTHER})
    source, calls = setup(owner, audience="selected", orgs=[ORG])
    publish(owner, find(owner, source["id"], ops=True), scope="all", ops=True)
    builtin = next(item for item in market(owner)["items"] if item.get("builtin"))
    app = app_upload(owner, "create").json()
    publish(owner, find(owner, app["id"]), scope="all")
    refs = [ref("connector", source["id"]), ref("skill", builtin["id"]), ref("plugin", app["id"])]
    bundle = create(owner, refs)
    publish(owner, bundle, scope="all")
    assert find(member, bundle["id"])["members"] == refs
    denied = [None, refs[1], refs[2]]
    assert find(other, bundle["id"])["members"] == denied
    assert find(member, bundle["id"], model="solar")["members"] == denied
    market(other, "bundle.create", members=refs, **INFO, status=403)
    assert FIRST not in str(market(member)) and not calls
    query_source(other, "search", source, query="조회", status=403)
    assert not calls
    hit = query_source(member, "search", source, query="조회")["records"][0]
    query_source(member, "read", source, token=hit["token"])
    assert len(calls) == 2
    market(owner, "stop", find(owner, source["id"], ops=True), ops=True)
    assert find(member, bundle["id"])["members"] == denied
    assert query_source(member, "list")["items"][0]["id"] == source["id"]


def test_operator_can_filter_bundles_and_approve_the_shown_version():
    bundle = entry(kind="bundle", id="tools", version="2", name=INFO["name"], status="pending",
                   materials=["구성 도구 2개"], revision=3)

    def update(state, body):
        if body["action"] == "market.approve":
            bundle.update(status="public", revision=4)

    with market_screen([entry(), bundle], update) as (page, requests):
        page.on("dialog", lambda dialog: dialog.accept())
        page.click("#market-tab")
        page.select_option("#market-kind", "bundle")
        page.wait_for_selector("#market-approve")
        assert page.text_content("#market-title") == INFO["name"]
        assert "구성 도구 2개" in page.text_content("#market-summary")
        page.click("#market-approve")
        page.wait_for_selector("#market-stop")
        assert requests[-1] == dict(action="market.approve", kind="bundle", id="tools", version="2", revision=3)
