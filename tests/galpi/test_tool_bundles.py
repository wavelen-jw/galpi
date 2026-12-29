"""An account can group references, never transfer their grants, state, or identities."""
import pytest

from galpi.backend.store import dump
from tests.core.test_app import send
from tests.galpi.test_accounts import LUNA, SECOND, browsers, register
from tests.galpi.test_connector_admin import FIRST, operator
from tests.galpi.test_connector_use import setup, user as query_source
from tests.galpi.test_market_dashboard import entry, market_screen
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_plugin_bridge import bridge, command
from tests.galpi.test_plugin_saved_work import DRAFT, verify, work
from tests.galpi.test_plugins import FRAME, URL, upload as app_upload
from tests.galpi.test_tool_market import (
    ORG, OTHER, SKILL, account, find, four, key as edition, market, publications, publish,
)
from tests.galpi.test_website import site
from tests.galpi.test_writing import compose


INFO = dict(name="예산 집행 검토", description="자료를 조회하고 검토 결과를 작성합니다.")


@pytest.fixture(autouse=True)
def enable_bundles(monkeypatch):
    monkeypatch.setenv("GALPI_TOOL_BUNDLES", "1")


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
    for invalid in [dict(name="  "), dict(name="이"*81), dict(description="설"*2001),
                    dict(questions="예시"), dict(questions=["  "]), dict(questions=[False]),
                    dict(questions=["질"*301]), dict(questions=list("가나다라마바"))]:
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


def test_legacy_compilation_reference_resolves_without_rewriting_bundle_or_installing_an_app(four):
    owner, member, direct, admin = four
    source = "weekly-compilation"
    current = ref("plugin", source)
    legacy = ref("skill", source)
    bundle = share(owner, create(owner, [current]), orgs=[OTHER])
    uid = bundle["id"]
    publish(owner, bundle)
    # Simulate a pre-upgrade draft and its separately approved snapshot.
    with owner.web.db() as db:
        db.execute("UPDATE galpi_market_bundles SET members=?::jsonb WHERE id=?", (dump([legacy]), uid))
        db.execute("""UPDATE galpi_market SET bundle_edition=jsonb_set(bundle_edition,'{members}',?::jsonb)
                      WHERE kind='bundle' AND source=?""", (dump([legacy]), uid))

    assert find(owner, uid)["members"] == find(direct, uid)["members"] == [current]
    listing = find(member, uid)
    assert listing["members"] == [current]
    review, = find(admin, uid, ops=True)["reviewMembers"]
    assert review["kind"] == "plugin" and review["name"] == "파일 합치기"
    original = market(member, "shortcuts", id=uid)
    tool, = original["tools"]
    assert tool["kind"] == "plugin" and tool["id"] == source and tool["builtin"] and tool["installed"]
    market(member, "pluginRegistration", find(member, source), enabled=False)
    removed = find(member, source)
    assert removed["removed"] and not removed["installed"]
    assert market(member, "shortcuts", id=uid)["tools"] == []
    assert market(direct, "shortcuts", id=uid)["tools"] == [tool]
    assert find(member, uid)["members"] == [current]

    choice = dict(edition(removed), confirm=True, permissions=removed["permissions"])
    market(member, "addSelected", listing, selected=[dict(choice, permissions=["unrelated"])], status=409)
    assert not find(member, source)["installed"]
    market(member, "addSelected", listing, selected=[choice])
    assert find(member, source)["installed"]
    assert market(member, "shortcuts", id=uid) == original
    with owner.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_plugin_installs WHERE account=?", (account(member),)).fetchone()
        draft, public = db.execute("""SELECT b.members,m.bundle_edition->'members' FROM galpi_market_bundles b
            JOIN galpi_market m ON m.kind='bundle' AND m.source=b.id WHERE b.id=?""", (uid,)).fetchone()
        assert draft == public == [legacy]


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
    # Until republished, an edit changes only the draft and direct shares.
    market(owner, "bundle.update", find(owner, key), members=refs[::-1], **INFO)
    assert find(member, key)["members"] == refs and find(member, key)["pinned"]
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
    assert pending["reviewMembers"] == [None]
    assert all(hidden not in str(pending) for hidden in (app["id"], app["name"], "shareUsers", "members"))
    market(admin, "reject", pending, ops=True)
    assert not find(member, key)
    publish(owner, find(owner, key))
    canceled = find(admin, key, ops=True)
    market(owner, "withdraw", find(owner, key))
    market(admin, "approve", canceled, ops=True, status=409)
    assert not find(member, key) and find(outsider, key)["direct"]
    publish(owner, find(owner, key))
    pending = find(admin, key, ops=True)
    current = find(owner, key)
    revised = dict(name="새로운 비공개 묶음", description="개정안 검토", members=refs)
    market(owner, "bundle.update", current, **revised)
    market(owner, "bundle.update", current, **revised, status=409)
    assert not find(member, key) and find(outsider, key)["name"] == revised["name"]
    assert revised["name"] not in str(market(admin, ops=True))
    market(admin, "approve", pending, ops=True)
    assert find(member, key)["name"] == INFO["name"]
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


def test_bundle_updates_pin_the_public_and_reviewed_editions_separately(four):
    owner, member, direct, admin = four
    skill = act(owner, "save", **SKILL).json()
    app = app_upload(owner, "create", permissions=["storage"]).json()
    private = act(owner, "save", **{**SKILL, "title": "개인용 기안 참고"}).json()
    refs = [ref("skill", skill["key"]), ref("plugin", app["id"])]
    for source in refs:
        publish(owner, find(owner, source["id"]))
    bundle = share(owner, create(owner, refs), orgs=[OTHER])
    key = bundle["id"]
    publish(owner, bundle, scope="all")
    market(admin, "approval", approval=True, ops=True)
    market(admin, "recommend", find(admin, key, ops=True), ops=True, recommended=True)
    market(member, "pin", find(member, key), pinned=True)
    before = find(member, key)

    def unchanged():
        row = find(member, key)
        assert row["version"] == "1" and row["status"] == "public" and row["recommended"] and row["pinned"]
        assert row["members"] == refs and row["description"] == INFO["description"]
        assert row["created"] == before["created"] and row["questions"] == []
        assert "reviewVersion" not in row and "심사용" not in str(row) and "편집중" not in str(row)

    v2 = dict(name="심사용 묶음", description="심사용 설명", questions=["회의비 집행액을 비교해 줘."],
              members=[*reversed(refs), ref("skill", private["key"])])
    market(owner, "bundle.update", find(owner, key), **v2)
    unchanged()
    assert find(direct, key)["questions"] == v2["questions"]
    assert "심사용" not in str(market(admin, ops=True))

    def submit():
        publish(owner, find(owner, key), scope="all", tags=["심사용"], example="심사용 예시")
        item = find(admin, key, ops=True)
        assert item["status"] == "pending" and item["version"] == "2" and item["live"]["version"] == "1"
        assert item["name"] == v2["name"] and item["questions"] == v2["questions"]
        return item

    pending = submit()
    unchanged()
    market(member, "report", find(member, key), reason="게시 중인 묶음 확인")
    report, = market(admin, ops=True)["reports"]
    assert report["version"] == "1" and report["name"] == INFO["name"]
    market(admin, "reject", pending, ops=True)
    assert find(owner, key)["status"] == "rejected"
    unchanged()
    pending = submit()
    market(owner, "withdraw", find(owner, key))
    market(admin, "approve", pending, ops=True, status=409)
    unchanged()
    current = submit()
    market(admin, "approve", pending, ops=True, status=409)
    visible = [find(admin, source["id"]) for source in reversed(refs)]
    assert current["reviewMembers"] == [
        {k: tool[k] for k in ("kind", "name", "author", "permissions")} for tool in visible
    ] + [None]
    assert all(hidden not in str(current) for hidden in (private["key"], "개인용 기안 참고", SKILL["prompt"]))
    v3 = dict(name="편집중", description="편집중 설명", questions=["편집중 질문"], members=[refs[0]])
    market(owner, "bundle.update", find(owner, key), **v3)
    unchanged()
    assert find(owner, key)["reviewVersion"] == "2"
    assert find(direct, key)["name"] == v3["name"]
    assert "편집중" not in str(market(admin, ops=True))
    market(admin, "approve", current, ops=True)
    listed = find(member, key)
    assert listed["version"] == "2" and listed["pinned"] and "편집중" not in str(listed)
    assert listed["members"] == [refs[1], refs[0], None] and listed["questions"] == v2["questions"]
    assert listed["example"] == "심사용 예시" and listed["description"] == v2["description"]
    assert find(owner, key)["version"] == "3" and find(direct, key)["version"] == "3"
    share(owner, find(owner, key))
    assert not find(direct, key)["direct"] and find(direct, key)["version"] == "2"


def test_bundle_scope_reduction_and_stop_are_immediate_during_review(four):
    owner, inside, outside, admin = four
    refs = [ref("skill", publications(owner)["보고서"]["id"])]
    bundle = create(owner, refs)
    key = bundle["id"]
    publish(owner, bundle, scope="all")
    assert find(outside, key)["version"] == "1"
    market(admin, "approval", approval=True, ops=True)
    market(owner, "bundle.update", find(owner, key), members=refs, questions=["업무를 정리해 줘."], **INFO)
    publish(owner, find(owner, key), scope="org")
    assert not find(outside, key) and find(inside, key)["version"] == "1"
    market(admin, "reject", find(admin, key, ops=True), ops=True)
    assert not find(outside, key)
    publish(owner, find(owner, key), scope="all")
    assert not find(outside, key)
    market(owner, "withdraw", find(owner, key))
    assert not find(outside, key) and find(inside, key)["version"] == "1"
    publish(owner, find(owner, key), scope="all")
    pending = find(admin, key, ops=True)
    market(admin, "stop", pending, ops=True)
    assert not find(inside, key) and not find(outside, key)
    market(admin, "approve", pending, ops=True, status=409)
    publish(owner, find(owner, key), scope="all")
    market(admin, "approve", pending, ops=True, status=409)
    assert not find(inside, key)
    market(admin, "approve", find(admin, key, ops=True), ops=True)
    assert find(inside, key)["version"] == "2" and find(outside, key)["version"] == "2"


def test_connector_members_apply_role_model_and_own_publication_on_every_read(operator, browsers):
    market(operator, "approval", approval=False, ops=True)
    owner, member, other = operator, browsers(), browsers()
    register(member, SECOND)
    register(other, "third@example.org")
    owner.web.connectors.organizations.update({account(owner): ORG, account(member): ORG, account(other): OTHER})
    source, calls = setup(owner, audience="selected", orgs=[ORG])
    publish(owner, find(owner, source["id"], ops=True), scope="all", ops=True)
    report = publications(owner)["보고서"]
    app = app_upload(owner, "create").json()
    publish(owner, find(owner, app["id"]), scope="all")
    refs = [ref("connector", source["id"]), ref("skill", report["id"]), ref("plugin", app["id"])]
    bundle = create(owner, refs)
    publish(owner, bundle, scope="all")
    assert find(member, bundle["id"])["members"] == refs
    review = find(owner, bundle["id"], ops=True)["reviewMembers"]
    assert [tool["kind"] for tool in review] == ["connector", "skill", "plugin"]
    assert all(hidden not in str(review) for hidden in (FIRST, source["id"], source["endpoint"]))
    owner.web.connectors.organizations[account(owner)] = OTHER
    assert find(owner, bundle["id"], ops=True)["reviewMembers"] == [None, *review[1:]]
    owner.web.connectors.organizations[account(owner)] = ORG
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
    tool = dict(kind="plugin", name="비목 조회 <img src=missing>", author="가상 제작자", permissions=["chat.read"])
    bundle = entry(kind="bundle", id="tools", version="2", name=INFO["name"], status="pending",
                   live=dict(version="1", name="기존 게시본", scope="all"), published=True, questions=["지출을 검토해 줘."],
                   materials=["구성 도구 2개"], reviewMembers=[tool, None], revision=3)

    def update(state, body):
        if body["action"] == "market.approve":
            bundle.update(status="public", revision=4)
            bundle.pop("live")

    with market_screen([entry(), bundle], update) as (page, requests):
        page.on("dialog", lambda dialog: dialog.accept())
        page.click("#market-tab")
        page.select_option("#market-kind", "bundle")
        page.wait_for_selector("#market-approve")
        assert page.text_content("#market-title") == INFO["name"]
        summary = page.text_content("#market-summary")
        for detail in ("기존 게시본", "v2", bundle["questions"][0], "구성 도구 2개", "플러그인",
                       tool["name"], tool["author"], "대화 읽기", "이용할 수 없는 도구"):
            assert detail in summary
        assert not page.locator("#market-summary img").count()
        page.click("#market-approve")
        page.wait_for_selector("#market-approve", state="hidden")
        assert "기존 게시본" not in page.text_content("#market-summary")
        assert requests[-1] == dict(action="market.approve", kind="bundle", id="tools", version="2", revision=3)
