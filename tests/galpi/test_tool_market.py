"""Exercise real signed-in routes, with synthetic documents and local model doubles."""
import pytest

from tests.core.test_app import send
from tests.galpi.test_accounts import EMAIL, SECOND, NAME, LUNA, browsers, register
from tests.galpi.test_connector_admin import FIRST, operator
from tests.galpi.test_connector_use import setup, user as query_source
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_plugin_bridge import bridge, command
from tests.galpi.test_plugin_personal import personal
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_plugins import upload as app_upload, URL, FRAME
from tests.galpi.test_website import site
from tests.galpi.test_writing import compose

MARKET = "/work/connectors"
ADMIN = "/work/ops/connectors"
ORG = "예산부"
OTHER = "검토부"
SKILL = dict(title="예산 자료 검토", description="보고서 작성", prompt="참고한 예산 내역을 표로 제시합니다.")


def account(c):
    return c.headers["X-Galpi-Workspace"]


@pytest.fixture
def four(browsers, monkeypatch):
    a, b, c, admin = users = [browsers() for _ in range(4)]
    for client, email in zip(users, (EMAIL, SECOND, "other@example.org", "ops@example.org")):
        register(client, email)
        client.web.connectors.organizations[account(client)] = OTHER if client is c else ORG
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(admin))
    # The original market scenarios start with an explicitly open market.
    with admin.web.db() as db:
        db.execute("INSERT OR REPLACE INTO settings VALUES('market.approval','0')")
    return a, b, c, admin


def key(item):
    return {k: item[k] for k in ("kind", "id", "version", "revision")}


def market(c, action="list", item=None, *, ops=False, status=200, **kw):
    payload = dict(action="market." + action, model="luna")
    if item:
        payload.update(key(item))
        if action == "reject" and ops and status == 200:
            kw.setdefault("feedback", "수정 후 다시 신청하세요.")
        if action == "approve" and ops and status == 200 and item.get("inspectable") and "reviewToken" not in kw:
            payload["reviewToken"] = market(c, "inspect", item, ops=True)["reviewToken"]
    response = c.post(ADMIN if ops else MARKET, json={**payload, **kw})
    assert response.status_code == status, response.text[:220]
    assert "no-store" in response.headers["cache-control"]
    return response.json() if status == 200 else {}


def find(c, source, **kw):
    return next((x for x in market(c, **kw)["items"] if x["id"] == source), None)


def publish(c, item, **kw):
    args = dict(confirm=True, scope="org", field="예산·회계", tags=["재정"], example="비목을 대조합니다.")
    return market(c, "publish", item, **{**args, **kw})


def publications(c):
    return {s["name"]: s for s in market(c)["items"] if s["kind"] == "skill"}


def test_market_publisher_follows_source_not_registration_or_title(four, browsers):
    from galpi.tool_market_store import PUBLISHER

    owner, reader, _, admin = four
    name = "행정안전부 정준우"
    with admin.web.db() as db:
        db.execute("UPDATE galpi_accounts SET display_name='갈피' WHERE workspace=?", (PUBLISHER,))
    newcomer = browsers()
    register(newcomer, "new-market@example.org")
    original = publications(owner)["보고서"]
    skill = act(owner, "get", key=original["id"]).json()
    copy = act(owner, "copy", **pin(skill)).json()
    personal = find(owner, copy["key"])
    assert personal["author"] == NAME
    publish(owner, personal)
    assert find(reader, copy["key"])["author"] == NAME
    for member in (owner, reader, newcomer):
        page = market(member, view=dict(term=name, detail="skill/"+original["id"]))
        assert {"보고서", "말씀자료", "보도자료", "파일 합치기", "문서 취합", "서식 채우기"} <= {c["name"] for c in page["items"]}
        legacy = market(member, view=dict(term="자료 취합"))
        assert any(c["name"] == "문서 취합" for c in legacy["items"])
        assert all(c["author"] == name and c["id"] != copy["key"] for c in page["items"])
        assert page["detail"]["author"] == name
        assert PUBLISHER not in str(page)
    assert find(admin, original["id"], ops=True)["author"] == name
    assert find(admin, copy["key"], ops=True)["author"] == NAME
    with admin.web.db() as db:
        assert db.execute("SELECT display_name FROM galpi_accounts WHERE workspace=?", (PUBLISHER,)).fetchone()[0] == "갈피"


def test_ordinary_market_editions_keep_reviewed_guides(four):
    from galpi.writing import directory, stages
    c = four[0]
    cards = publications(c)
    assert "파일 합치기" not in cards
    for item in directory.entries():
        assert not item.get("operation")
        card = cards[item["title"]]
        assert not card.get("builtin") and card["installed"] and card["automatic"]
        assert card["id"].startswith("personal-") and card["version"] != item["sha256"]
        for attr in ("description", "example", "field"):
            assert card[attr] == item[attr]
        assert card["tags"] == item["aliases"]
        skill = act(c, "get", key=card["id"]).json()
        assert skill["viaMarket"] and skill["added"]
        original = stages.plan(item, "", system_draft=True)
        assert stages.from_prompt(skill["prompt"],skill["documentStyle"]) == original
        copy = act(c, "copy", **pin(skill)).json()
        assert copy["prompt"] == skill["prompt"] and copy["documentStyle"] == skill["documentStyle"]
    assert "행사계획" in cards["보고서"]["tags"]


def test_asset_grants_independent_of_direct_and_owner(four, site):
    a, b, c, admin = four
    files = [upload(a, name, text) for name, text in
             [("market.txt", "예산 행사비 320만원"), ("direct.txt", "직접 공유만"), ("private.txt", "비밀 자료")]]
    skill = act(a, "save", **SKILL, audience="people", emails=["other@example.org"],
                attachments=[dict(source=k, role="knowledge", share=i == 1) for i, k in enumerate(files)]).json()
    source = skill["key"]
    item = find(a, source)
    assert not item["published"] and not find(b, source)
    assert not find(admin, source, ops=True)
    assert find(c, source)["direct"] and not find(c, source)["published"]
    publish(b, item, status=403)
    publish(a, item, confirm=False, status=400)
    publish(a, item, assets=["other"], status=400)
    publish(a, item, assets=[skill["attachments"][0]["id"]])
    publish(a, item, status=409)
    for user, target, excluded in ((b, "market.txt", "direct.txt"), (c, "direct.txt", "market.txt")):
        card = find(user, source)
        assert target not in str(market(user, view={})["items"])
        assert market(user, view={"detail":"skill/"+source})["detail"] == card
        assert card["published"] == (user is b)
        assert target in str(card) and "assetChoices" not in card
        assert all(s not in str(card) for s in (excluded, EMAIL, "private.txt", SKILL["prompt"], *files))
        detail = act(user, "get", key=source).json()
        assert [x["name"] for x in detail["attachments"]] == [target]
    assert not any(x["key"] == source for x in act(b, "list").json()["items"])
    assert act(b, "add", **pin(skill), added=True).is_success
    assert find(b, source)["installed"]
    chat = LUNA + "/chats/" + b.post(LUNA + "/chats").json()["id"]
    send(b, chat, "예산 행사비 알려주세요", onedit=compose(**pin(skill)))
    wire = str(site.models[0].inputs[-1])
    assert find(b, source)["uses"] == find(b, source)["users"] == 1
    assert "320만원" in wire and SKILL["prompt"] in wire
    assert all(x not in wire for x in ["비밀 자료", "직접 공유만", "비목을 대조합니다."])
    market(a, "stop", find(a, source))
    assert "detail" not in market(b, view={"detail":"skill/"+source})
    assert not find(b, source) and act(b, "get", key=source).status_code == 403
    assert find(c, source)["direct"]
    assert act(a, "delete", **pin(skill)).is_success
    assert not find(c, source)


def test_published_skill_never_exposes_revised_contents(four):
    a, b, c, admin = four
    skill = act(a, "save", **SKILL).json()
    source = skill["key"]
    publish(a, find(a, source), scope="all")
    assert find(b, source) and find(c, source)
    changed = act(a, "save", **pin(skill), **{**SKILL, "title": "미게시 원고"}).json()
    assert find(b, source)["name"] == SKILL["title"]
    assert not market(b, view={"term":"미게시 원고"})["total"]
    assert market(b, view={"detail":"skill/"+source})["detail"]["version"] == skill["sha256"]
    assert find(a, source)["marketVersion"] == skill["sha256"]
    assert find(a, source)["draftChanged"]
    assert act(c, "get", key=source).json()["title"] == SKILL["title"]
    assert act(c, "add", **pin(changed), added=True).status_code == 409
    assert "미게시 원고" not in str(market(admin, ops=True))


def test_plugin_installs_scope_and_stale_frame(four):
    a, b, c, admin = four
    app = app_upload(a, "create").json()
    source = app["id"]
    assert not find(c, source)
    market(a, ops=True, status=403)
    publish(a, find(a, source), org=OTHER)
    assert find(b, source)["published"] and not find(c, source)
    assert b.post(URL, json=dict(action="add", id=source, version=1, permissions=app["permissions"])).is_success
    ticket = b.post(URL, json=dict(action="run", id=source, version=1)).json()
    assert find(b, source)["uses"] == 0
    for _ in range(2):
        assert b.get(ticket["src"], headers=FRAME).status_code == 200
    assert find(b, source)["uses"] == 1
    market(a, "stop", find(a, source))
    assert not find(b, source)
    assert b.get(ticket["src"], headers=FRAME).status_code == 403
    publish(a, find(a, source), scope="all")
    assert not find(b, source)["installed"]
    assert find(c, source)["published"]


def test_direct_revocation_does_not_withdraw_independent_publication(four):
    a, b, c, _ = four
    skill = act(a, "save", **SKILL, audience="people", emails=["other@example.org"]).json()
    source = skill["key"]
    publish(a, find(a, source))
    assert find(c, source)["direct"]
    assert act(a, "save", **pin(skill), **SKILL, audience="private").is_success
    assert not find(c, source)
    assert find(b, source)["published"]


def test_approval_pins_reports_and_scopes(four):
    a, b, c, admin = four
    source = act(a, "save", **SKILL).json()["key"]
    draft = find(a, source)
    market(b, "approval", approval=True, ops=True, status=403)
    market(admin, "approval", approval=True, ops=True)
    publish(a, draft, approval=False, status=409)
    publish(a, draft, confirmedOrg=OTHER, status=409)
    publish(a, draft, approval=True)
    pending = find(admin, source, ops=True)
    assert pending["status"] == "pending" and not find(b, source)
    market(admin, "reject", pending, ops=True)
    assert find(a, source)["status"] == "rejected" and not find(b, source)
    publish(a, find(a, source))
    pending = find(admin, source, ops=True)
    market(admin, "approval", approval=False, ops=True)
    assert not find(b, source)
    market(admin, "approve", pending, ops=True)
    market(admin, "reject", pending, ops=True, status=409)
    market(admin, "recommend", find(admin, source, ops=True), ops=True, recommended=True)
    current = find(b, source)
    assert current["recommended"] and not find(c, source)
    market(c, "pin", current, pinned=True, status=403)
    market(b, "pin", current, pinned=True)
    assert find(b, source)["pinned"] and not find(a, source)["pinned"]
    assert not find(b, source)["installed"]
    market(a, "report", current, reason="본인", status=403)
    market(c, "report", current, reason="다른 기관", status=403)
    for _ in range(2):
        market(b, "report", current, reason="원문 확인 요청")
    report, = market(admin, ops=True)["reports"]
    assert report["version"] == current["version"] and "reporter" not in report
    assert "원문 확인 요청" not in str(market(a)) and not report["resolved"]
    market(admin, "stop", current, ops=True)
    assert not find(b, source)
    market(b, "pin", current, pinned=False, status=403)
    assert not market(admin, ops=True)["reports"][0]["resolved"]
    market(admin, "resolve", ops=True, report=report["id"])
    assert market(admin, ops=True)["reports"][0]["resolved"]
    market(admin, "resolve", ops=True, report=report["id"], status=409)
    publish(a, find(a, source))
    assert find(b, source)["published"] and not find(b, source)["recommended"]


def test_popularity_distinct_people_returning_days_and_expiry(four, site, monkeypatch):
    from galpi import tool_market_store as store
    a, b, c, admin = four
    source = act(a, "save", **SKILL).json()["key"]
    publish(a, find(a, source), scope="all")
    day = 23000
    monkeypatch.setattr(store, "day", lambda: day)

    def use(client, count=1):
        with site.web.db() as db:
            for _ in range(count):
                store.record_use(db, account(client), "skill", source)
        item = find(admin, source, ops=True)
        return tuple(item[k] for k in ("users", "uses", "repeaters", "popularity"))

    assert use(b, 12) == (1, 12, 0, 4)
    day += 1
    assert use(b) == (1, 13, 1, 5)
    assert use(c) == (2, 14, 1, 8)
    assert "repeaters" not in find(c, source)
    day += 29
    assert use(c, 0) == (2, 2, 0, 6)
    day += 1
    assert use(c, 0) == (0, 0, 0, 0)


def test_connector_listing_never_grants_access_or_exposes_secrets(operator, browsers):
    admin, b, c = operator, browsers(), browsers()
    register(b, SECOND)
    register(c, "third@example.org")
    admin.web.connectors.organizations.update({account(admin): ORG, account(b): ORG, account(c): OTHER})
    source, calls = setup(admin, audience="selected", orgs=[ORG])
    key = source["id"]
    skill = act(b, "save", **SKILL,
                connection=dict(id=key, purpose="원문 확인", required=True)).json()
    publish(b, find(b, skill["key"]), scope="all")
    market(admin, "approve", find(admin, skill["key"], ops=True), ops=True)
    assert not find(b, key) and find(b, skill["key"])["available"]
    assert not find(c, skill["key"])["available"]
    card = find(admin, key, ops=True)
    publish(admin, card, scope="all", ops=True)
    assert not find(c, key) and not find(b, key, model="solar")
    assert not calls and not find(c, skill["key"])["available"]
    listed = find(b, key)
    assert listed["author"] == "기관 관리자"
    assert listed["published"] and not any(x in str(listed) for x in (FIRST, "Authorization", "example.org"))
    market(b, "stop", listed, status=403)
    query_source(c, "search", source, query="조회", status=403)
    assert not calls
    hit = query_source(b, "search", source, query="조회")["records"][0]
    query_source(b, "read", source, token=hit["token"])
    assert find(admin, key, ops=True)["uses"] == 2 and len(calls) == 2
    market(admin, "stop", listed, ops=True)
    assert not find(b, key)
    assert query_source(b, "list")["items"][0]["id"] == key
    assert find(b, skill["key"])["available"]


def _install(client, app):
    assert command(client, app, "add", permissions=app["permissions"]).is_success
    ticket = command(client, app, "run").json()
    assert client.get(ticket["src"], headers=FRAME).is_success
    return ticket


def test_review_preserves_grant_and_promotes_only_reviewed_version(four):
    a, b, c, admin = four
    v1 = app_upload(a, "create", permissions=["storage"]).json()
    source = v1["id"]
    market(admin, "approval", approval=True, ops=True)
    publish(a, find(a, source))
    assert not find(b, source)
    market(admin, "approve", find(admin, source, ops=True), ops=True)
    market(admin, "recommend", find(admin, source, ops=True), ops=True, recommended=True)
    old = _install(b, v1)
    before = find(b, source)
    assert bridge(b, old["run"], "storage.set", action="storage", key="note", value="잔액").is_success
    v2 = release(a, v1, confirm="true", name="심사판").json()

    def request():
        publish(a, find(a, source), example="심사 예시", tags=["심사태그"])
        return find(admin, source, ops=True)

    def unchanged():
        item = find(b, source)
        assert item["status"] == "public" and item["recommended"]
        assert item["version"] == item["marketVersion"] == item["latest"] == "1"
        assert item["installed"] and item["workKey"] == before["workKey"]
        assert item["created"] == before["created"] and item["example"] == before["example"]
        assert "reviewVersion" not in item and "심사" not in str(item)
        app, = b.post(URL, json={"action":"list"}).json()["items"]
        assert "심사" not in str(app) and [v["version"] for v in app["versions"]] == [1]
        assert command(b, v2, "preview-release").status_code == 403
        assert b.get(old["src"], headers=FRAME).is_success
        assert not find(c, source)

    pending = request()
    assert pending["live"]["permissions"] == ["storage"]
    assert pending["version"] == "2" and pending["name"] == "심사판"
    unchanged()
    market(b, "report", find(b, source), reason="이전 판본")
    report, = market(admin, ops=True)["reports"]
    assert report["version"] == "1" and report["name"] == v1["name"]
    market(admin, "reject", pending, ops=True)
    assert find(a, source)["status"] == "rejected"
    unchanged()
    new = request()
    market(admin, "approve", pending, ops=True, status=409)
    assert release(a, v2, confirm="true", name="비공개 후속판").is_success
    market(admin, "approve", new, ops=True)
    offered = find(b, source)
    assert offered["version"] == "1" and offered["marketVersion"] == offered["latest"] == "2"
    assert offered["workKey"] == before["workKey"] and not offered["recommended"]
    assert offered["example"] == "심사 예시" and "비공개 후속판" not in str(offered)
    target = dict(latest=2, target=2, permissions=v2["permissions"])
    assert command(b, v1, "switch", **target).status_code == 409
    assert b.get(old["src"], headers=FRAME).is_success
    assert command(b, v1, "switch", confirm=True, **target).is_success
    assert b.get(old["src"], headers=FRAME).status_code == 409
    run = command(b, v2, "run").json()["run"]
    assert "잔액" in bridge(b, run, "storage.get", action="storage", key="note").text


def test_scope_reduction_is_immediate_and_stop_cancels_review(four):
    a, b, c, admin = four
    app = app_upload(a, "create", permissions=["storage"]).json()
    source = app["id"]
    publish(a, find(a, source), scope="all")
    inside, outside = _install(b, app), _install(c, app)
    assert bridge(c, outside["run"], "storage.set", action="storage", key="x", value="작업").is_success
    market(admin, "approval", approval=True, ops=True)
    next_app = release(a, app, confirm="true").json()
    publish(a, find(a, source), scope="org")
    assert b.get(inside["src"], headers=FRAME).is_success and not find(c, source)
    assert c.get(outside["src"], headers=FRAME).status_code == 403
    assert not personal(c).json()["items"][0]["connected"]
    market(admin, "reject", find(admin, source, ops=True), ops=True)
    assert not find(c, source)
    publish(a, find(a, source), scope="all")
    assert not find(c, source)
    request = find(admin, source, ops=True)
    market(a, "withdraw", find(a, source))
    market(admin, "approve", request, ops=True, status=409)
    assert b.get(inside["src"], headers=FRAME).is_success and not find(c, source)
    publish(a, find(a, source), scope="all")
    request = find(admin, source, ops=True)
    history = market(admin, "stop", request, ops=True)["history"]
    assert history[0]["action"] == "게시 중지" and history[0]["version"] == "1"
    assert next(e["version"] for e in history if e["action"] == "신청 취소") == "2"
    assert not find(b, source) and b.get(inside["src"], headers=FRAME).status_code == 403
    market(admin, "approve", request, ops=True, status=409)
    publish(a, find(a, source), scope="all")
    market(admin, "approve", request, ops=True, status=409)
    assert not find(b, source)
    market(admin, "approve", find(admin, source, ops=True), ops=True)
    assert find(b, source)["version"] == str(next_app["version"])
    assert not find(b, source)["installed"] and not find(c, source)["installed"]
    assert b.get(inside["src"], headers=FRAME).status_code == 409


def test_direct_grant_is_independent_during_review_and_cannot_revive_market(four):
    a, b, c, admin = four
    v1 = app_upload(a, "create").json()
    source = v1["id"]
    publish(a, find(a, source), scope="all")
    assert command(a, v1, "share", users=[], orgs=[OTHER]).is_success
    old_b, old_c = _install(b, v1), _install(c, v1)
    market(admin, "approval", approval=True, ops=True)
    v2 = release(a, v1, confirm="true").json()
    publish(a, find(a, source), scope="all")
    pending = find(admin, source, ops=True)
    assert find(c, source)["direct"] and find(c, source)["latest"] == "2"
    assert find(b, source)["latest"] == "1"
    market(a, "stop", find(a, source))
    market(admin, "approve", pending, ops=True, status=409)
    assert b.get(old_b["src"], headers=FRAME).status_code == 403
    assert c.get(old_c["src"], headers=FRAME).is_success
    assert not find(c, source)["published"]
    assert command(a, v2, "share", users=[], orgs=[]).is_success
    assert not find(c, source) and c.get(old_c["src"], headers=FRAME).status_code == 403
    assert command(a, v2, "delete").is_success
    assert not find(admin, source, ops=True)
    market(admin, "approve", pending, ops=True, status=403)


def test_changing_to_a_different_organization_never_transfers_the_old_approval(four):
    a, b, c, admin = four
    app = app_upload(a, "create").json()
    source = app["id"]
    publish(a, find(a, source))
    old = _install(b, app)
    market(admin, "approval", approval=True, ops=True)
    assert release(a, app, confirm="true").is_success
    a.web.connectors.organizations[account(a)] = OTHER
    publish(a, find(a, source), confirmedOrg=OTHER)
    pending = find(admin, source, ops=True)
    assert pending["org"] == OTHER and not pending["published"] and "live" not in pending
    assert b.get(old["src"], headers=FRAME).status_code == 403
    assert not find(b, source) and not find(c, source)
    market(admin, "approve", pending, ops=True)
    assert not find(b, source) and find(c, source)["version"] == "2"


def test_market_upgrade_is_scoped_and_repeatable(pg_session, tmp_path):
    from pathlib import Path
    import subprocess
    from galpi.pg_transfer import statement
    from galpi.tool_market_store import ready
    from scripts.galpi_eval_store import isolated_host
    pg = pg_session.pg
    script = Path(__file__).resolve().parents[2] / "scripts/galpi_market_upgrade.sql"

    def upgrade(namespace):
        use = statement("SET search_path TO {},public,pg_temp", namespace).as_string(pg)
        return subprocess.run(["psql", "-X", "-w", "-h", str(isolated_host()), "-d", "postgres",
                               "-v", "ON_ERROR_STOP=1", "-c", use, "-f", str(script)],
                              cwd=tmp_path, capture_output=True, text=True, timeout=20)

    pg.execute("DROP TABLE galpi_market_transfers,galpi_market_custody,galpi_market_delegates,galpi_market_inbox,galpi_market_update_reads,galpi_market_events,galpi_market_blocks")
    pg.execute("DROP TABLE galpi_market,galpi_market_activity,galpi_market_pins,galpi_market_reports,galpi_market_bundles")
    assert not ready(pg_session)
    assert "galpi_schema_required" in upgrade("public").stderr
    for _ in range(2):
        result = upgrade(pg_session.namespace)
        assert result.returncode == 0, result.stderr
    assert ready(pg_session)
    assert pg.execute("SELECT count(*) FROM galpi_market_events").fetchone()[0] == 0
    pg.execute("INSERT INTO galpi_market_blocks VALUES('legacy-app',1,true,1,'임시 중지')")
    pg.execute("""INSERT INTO galpi_market_events(created,actor,action,kind,source,version,revision,name,scope,reason)
               VALUES(1,'tester','긴급 차단','plugin','legacy-app','1',1,'앱','모든 경로','임시 중지')""")
    assert upgrade(pg_session.namespace).returncode == 0
    assert pg.execute("SELECT count(*) FROM galpi_market_events").fetchone()[0] == 1
    assert pg.execute("SELECT active FROM galpi_market_blocks").fetchone()[0]
    assert not pg_session.execute("SELECT * FROM galpi_market").fetchall()
    # Upgrade a populated 4-2 database. Neither an old pending request nor a
    # stopped edition constitutes evidence of a previously approved release.
    pg.execute("ALTER TABLE galpi_market DROP COLUMN extra_fields, DROP COLUMN plugin_review, DROP COLUMN bundle_review, DROP COLUMN bundle_edition")
    pg.execute("DROP TABLE galpi_market_bundles")
    pg.execute("ALTER TABLE galpi_market DROP CONSTRAINT galpi_market_tool_kind_check")
    pg.execute("""ALTER TABLE galpi_market ADD CONSTRAINT galpi_market_kind_check
        CHECK(kind IN ('skill','plugin','connector'))""")
    pg.execute("""INSERT INTO galpi_accounts
        (email,workspace,display_name,verifier,created,signup_browser,first_login)
        VALUES('creator@example.org',repeat('a',32),'등록자','fixture',0,'browser',1)""")
    pg.execute("""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,
        field,tags,example,assets,created) SELECT 'plugin',s,repeat('a',32),'1',7,s,'all','','기타',
        '{}','사용 예','{}',1 FROM unnest(ARRAY['public','pending','rejected','stopped']) s""")
    for _ in range(2):
        result = upgrade(pg_session.namespace)
        assert result.returncode == 0, result.stderr
        assert pg.execute("""SELECT count(*) FROM galpi_market WHERE source=status AND
            revision=7 AND version='1' AND plugin_review IS NULL AND cardinality(extra_fields)=0""").fetchone()[0] == 4

    # Simulate an older 4-3 database. A stopped, privately revised item must
    # never seed a publication snapshot from its newer draft.
    pg.execute("ALTER TABLE galpi_market DROP COLUMN bundle_review, DROP COLUMN bundle_edition")
    pg.execute("ALTER TABLE galpi_market_bundles DROP COLUMN questions")
    pg.execute("""INSERT INTO galpi_market_bundles(id,owner,name,description,members,version)
        SELECT 'tools-'||s,repeat('a',32),'묶음','설명','[{"kind":"plugin","id":"public"}]'::jsonb,
            CASE WHEN s='stopped' THEN 2 ELSE 1 END FROM unnest(ARRAY['public','pending','stopped']) s""")
    pg.execute("""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,
        field,tags,example,assets,created)
        SELECT 'bundle',id,owner,'1',1,split_part(id,'-',2),'all','','기타','{}','사용 예','{}',1
        FROM galpi_market_bundles""")
    snapshot = dict(name="묶음", description="설명", members=[{"kind":"plugin","id":"public"}], questions=[])
    for attempt in range(2):
        result = upgrade(pg_session.namespace)
        assert result.returncode == 0, result.stderr
        rows = pg.execute("""SELECT status,bundle_edition FROM galpi_market
            WHERE kind='bundle' AND version='1' AND revision=1 AND bundle_review IS NULL""").fetchall()
        assert dict(rows) == dict(public=snapshot, pending=snapshot, stopped=None)
        if attempt == 0:
            pg.execute("""UPDATE galpi_market_bundles SET name='비공개 수정본',version=version+1,
                questions=ARRAY['새 질문']""")


def test_market_pages_authorized_search_and_detail(four):
    a, b, c, _ = four
    source = act(a, "save", **SKILL, audience="people", emails=[SECOND]).json()["key"]
    with b.web.db() as db:
        db.executemany("""INSERT INTO galpi_writing_skills
            (id,owner,title,description,prompt,audience,team,pin,cost,updated)
            VALUES(?,?,?,'월간','내부 지침','private','','test',1,1)""",
            [(f"personal-case-{i}", "@account-"+account(b), f"집행 검토 {i:03}") for i in range(77)])
    view = dict(term="월간 집행", type="skill", owned=True, field="기타")
    first = market(b, view=view)
    assert first["total"] == 77 and first["offset"] == 0 and len(first["items"]) == 36
    second = market(b, view=dict(view, offset=36))
    last = market(b, view=dict(view, offset=999))
    combined = first["items"] + second["items"] + last["items"]
    assert last["offset"] == 72 and len({i["id"] for i in combined}) == 77
    assert not any("내부 지침" in str(i) for i in combined)
    assert market(b, view=dict(view, term="０７６"))["items"] == [combined[-1]]
    assert not market(c, view=view)["items"]
    requested = dict(tab="공유받음", detail="skill/"+source)
    assert market(b, view=requested)["detail"] == find(b, source)
    assert "detail" not in market(c, view=requested)
    assert not market(c, view=requested)["total"]
    market(b, view={"offset": -1}, status=400)
    market(b, view={"term": ["0"]}, status=400)
    market(b, view={"term": "x"*257}, status=400)


def test_account_skill_modes(four, site):
    from tests.galpi.test_account_continuity import say
    from tests.galpi.test_website import _thread
    from tests.galpi.test_skill_selection import capture
    from galpi.writing.lookup import Lookup
    from tests.galpi.test_personal_skills import member
    from fastapi import HTTPException

    a, b = four[:2]
    from galpi.writing import personal
    cards = publications(a)
    report = cards["보고서"]
    key = report["id"]
    owner = member(a)
    spec = dict(key=report["id"], sha256=report["version"])
    old = Lookup()
    old.offer(a.web, {"question":"보고서", "parent":None}, None, owner=owner)
    assert key in old.methods
    menus = capture(site.models[0])
    market(a, "skillAutomatic", report, enabled=False)
    assert not find(a, key)["automatic"]
    assert find(b, key)["automatic"]
    assert old.read({"method": key}).get("error")
    for client in (a, b):
        say(client, _thread(client), "luna", "기획보고서 작성", writing_mode="auto")
        assert bool(menus[-1] and key in menus[-1]["parameters"]["properties"]["method"]["enum"]) == (client is b)
    with a.web.db() as db:
        with pytest.raises(PermissionError):
            old.guard(db)
        assert personal.check(db, owner, spec, "manual")["key"] == report["id"]
    for k in (key, cards["말씀자료"]["id"], cards["보도자료"]["id"]):
        market(a, "skillRegistration", find(a, k), enabled=False)
    assert Lookup().offer(a.web, None, None, owner=owner) is None
    assert Lookup().offer(a.web, None, None, preference_owner=owner) is None
    assert not find(a, key)["installed"]
    say(a, _thread(a), "luna", "보고서", writing_mode="auto")
    assert menus[-1] is None
    market(a, "skillAutomatic", report, enabled=True, status=409)
    assert all(i["id"] != report["id"] for i in market(a, view={"tab": "내 도구"})["items"])
    with a.web.db() as db, pytest.raises(HTTPException):
        personal.check(db, owner, spec, "manual")
    market(a, "skillRegistration", report, enabled=True)
    assert not find(a, key)["automatic"]
    market(a, "skillAutomatic", report, enabled=True)
    assert find(a, key)["automatic"]
    market(a, "skillRegistration", find(a, "weekly-compilation"), enabled=True, status=400)
    market(a, "skillRegistration", dict(report, version="old"), enabled=True, status=409)
    own = act(a, "save", **SKILL).json()
    card = find(a, own["key"])
    market(a, "skillAutomatic", card, enabled=False)
    market(a, "skillRegistration", card, enabled=False)
    assert act(a, "get", key=own["key"]).json()["prompt"] == SKILL["prompt"]
    market(a, "skillRegistration", card, enabled=True)
    assert not find(a, own["key"])["automatic"]


@pytest.mark.parametrize("key,term,other", [
    ("collection", "자료취합 에이전트", "weekly-report"),
    ("weekly-report", "주간 업무보고 에이전트", "collection"),
])
def test_agent_membership_is_personal_and_independent_of_skill_modes(four, monkeypatch, key, term, other):
    a, b, _, _ = four
    view = dict(type="agent", term=term, tab="내 도구")
    initial = market(b, view=view)["items"]
    if key == "weekly-report":
        assert not initial
        optional, = market(a, view=dict(view, tab="둘러보기"))["items"]
        assert not optional["installed"] and not optional["pinned"]
        market(a, "agentRegistration", optional, enabled=True)
    agent, = market(a, view=view)["items"]
    assert agent["pinned"] == (key != "weekly-report")
    assert agent["id"] == key and agent["installed"] and agent["builtin"]
    sibling = find(a, other)
    combine = find(a, "weekly-compilation")
    assert sibling["installed"] == (other != "weekly-report")
    assert combine["kind"] == "plugin" and combine["operation"] == "compile-hwpx"
    market(a, "agentRegistration", agent, status=400, enabled="false")
    market(a, "agentRegistration", publications(a)["보고서"], status=400, enabled=False)
    market(a, "pin", agent, pinned=True)
    assert find(a, key)["pinned"]
    if key == "weekly-report":
        market(a, "pin", agent, pinned=False)
        assert find(a,key)["installed"] and not find(a,key)["pinned"]
    market(a, "agentRegistration", agent, enabled=False)
    assert market(a, view=view)["total"] == 0
    assert market(b, view=view)["items"] == initial
    removed, = market(a, view=dict(view, tab="둘러보기"))["items"]
    assert removed["removed"] and not removed["pinned"] and not removed["installed"]
    market(a, "agentRegistration", agent, enabled=True, status=409)
    market(a, "pin", removed, pinned=True, status=409)
    market(a, "publish", removed, status=403)
    monkeypatch.setenv("GALPI_TOOL_BUNDLES", "1")
    assert find(a, key) == removed
    assert find(a, other) == sibling and find(a, "weekly-compilation") == combine
    market(a, "agentRegistration", removed, enabled=True)
    assert find(a, key) == agent


def test_signup_selection_is_admin_only_pinned_and_not_reapplied(four, browsers):
    import re
    from galpi.instruction_settings import URL
    from galpi.writing import starters

    a, b, _, admin = four
    admin.web.ops.enabled = True
    url = URL + "?starters=1"
    assert a.get(url).status_code == 403
    page = admin.get(url)
    assert page.status_code == 200 and page.text.count(" checked") == 3
    assert "행정안전부 정준우" in page.text
    rev = re.search('name="revision" value="([^"]+)"', page.text)[1]
    key = publications(admin)["말씀자료"]["id"]
    assert admin.post(url, data=dict(revision=rev, pick="nonexistent")).status_code == 409
    assert admin.post(url, data=dict(revision=rev, pick=key)).is_success
    assert admin.post(url, data=dict(revision=rev)).status_code == 409
    c = browsers()
    register(c, "signup@example.org")
    assert [v["key"] for v in act(c, "list").json()["items"]] == [key]
    assert len(act(b, "list").json()["items"]) == 3
    market(c, "skillRegistration", find(c, key), enabled=False)
    with c.web.db() as db:
        starters.ensure(db, "@account-"+account(c))
    assert not act(c, "list").json()["items"]
    market(admin, "stop", find(admin, key, ops=True), ops=True)
    d = browsers()
    register(d, "later@example.org")
    assert not act(d, "list").json()["items"]


def test_legacy_import_preserves_removal_manual_mode_and_approved_text(four):
    from galpi.writing import preferences, starters
    from galpi.backend.store import dump
    from tests.galpi.test_personal_skills import member
    from galpi.instruction_settings import SETTINGS_NAME
    a, b = four[:2]
    with a.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM galpi_accounts WHERE workspace=?", (starters.PUBLISHER,))
        db.execute("DELETE FROM galpi_skill_additions")
        db.execute("DELETE FROM galpi_writing_skills")
        db.execute("DELETE FROM settings WHERE name IN (?,?) OR name LIKE 'galpi.signup.skills.applied.%' OR name LIKE 'galpi.skill.market.%'",
                   (starters.SELECTION, starters.MIGRATION))
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (SETTINGS_NAME,dump(dict(revision="legacy",overrides={"report":"이전 지침", "purpose_policy-report":"이전 선택 설명"}))))
        preferences.automatic(db, member(a), "policy-report", False)
        preferences.register(db, member(a), "press-release", False)
        db.execute("INSERT INTO galpi_market_pins VALUES(?,'skill','policy-report')", (account(a),))
        starters.ensure(db, member(b))
        starters.ensure(db, member(a))
    cards = publications(a)
    assert not cards["보도자료"]["installed"] and publications(b)["보도자료"]["installed"]
    assert cards["보고서"]["pinned"] and not cards["보고서"]["automatic"]
    assert publications(b)["보고서"]["automatic"]
    imported = act(a, "get", key=cards["보고서"]["id"]).json()
    assert "이전 지침" in imported["prompt"] and imported["description"] == "이전 선택 설명"


def test_older_pins_resolve_without_bypassing_current_registration(four):
    from fastapi import HTTPException
    from galpi.writing import directory, starters, personal
    from tests.galpi.test_personal_skills import member
    a = four[0]
    item = next(v for v in directory.entries() if v["title"]=="보고서")
    report = publications(a)["보고서"]
    with a.web.db() as db:
        spec = starters.resolve(db, pin(item))
        assert spec == dict(key=report["id"], sha256=report["version"])
        assert personal.check(db, member(a), spec, "manual")["title"] == "보고서"
        stale = dict(pin(item), sha256="0"*64)
        assert starters.resolve(db, stale) == stale
    market(a, "skillRegistration", report, enabled=False)
    with a.web.db() as db, pytest.raises(HTTPException):
        personal.check(db, member(a), starters.resolve(db, pin(item)), "manual")


@pytest.mark.parametrize("edition", [6, 7, 8, 9, 10, 11])
def test_only_installed_unchanged_spoken_follows_service_upgrade(four, edition):
    from galpi.writing import starters, preferences
    from galpi.backend.store import dump
    from tests.galpi.test_personal_skills import member
    a,b = four[:2]
    cards = publications(a)
    key = cards["말씀자료"]["id"]
    current = cards["말씀자료"]["version"]
    old = {6: starters._SPOKEN_V6, 7: starters._SPOKEN_V7, 8: starters._SPOKEN_V8, 9: starters._SPOKEN_V9,
           10: starters._SPOKEN_V10, 11: starters._SPOKEN_V11}[edition]
    with a.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = starters._value(db, starters.MIGRATION)
        previous["speaking-notes"]["sha256"] = old
        db.execute("UPDATE settings SET value=? WHERE name=?", (dump(previous), starters.MIGRATION))
        db.execute("DELETE FROM settings WHERE name=?", (starters._SPOKEN_UPGRADE,))
        db.execute("UPDATE settings SET value=? WHERE name=?", (dump({key:old}), starters.SELECTION))
        db.execute("UPDATE galpi_writing_skills SET pin=?,prompt='old' WHERE id=?", (old,key))
        db.execute("UPDATE galpi_market SET version=? WHERE source=?", (old,key))
        db.execute("UPDATE galpi_market_skills SET version=?,prompt='old' WHERE skill=?", (old,key))
        db.execute("UPDATE galpi_skill_additions SET pin=? WHERE skill=?", (old,key))
        preferences.automatic(db,member(a),key,False)
        preferences.register(db,member(b),key,False,shared_pin=old)
        starters.ensure(db,member(a))
        starters.ensure(db,member(b))
        assert starters._value(db, starters.SELECTION)=={key:current}
    upgraded = publications(a)
    assert upgraded["말씀자료"]["version"]==current and upgraded["말씀자료"]["installed"]
    assert not upgraded["말씀자료"]["automatic"] and not publications(b)["말씀자료"]["installed"]
    prompt = act(a, "get", key=key).json()["prompt"]
    assert "내부 행정 정보는 청중에게 직접 필요한 경우에만" in prompt
    assert "배정된 시간에 맞춰" in prompt and "확인된 성과와 기대효과를 구분" in prompt
    assert "작성자 설명" in prompt and "청중이 기억할 핵심 메시지" not in prompt
    assert all(upgraded[t]["version"]==cards[t]["version"] for t in ("보도자료","보고서"))


@pytest.mark.parametrize("official", [True, False])
@pytest.mark.parametrize("source,title,edition", [
    ("press-release", "보도자료", 10), ("policy-report", "보고서", 22), ("policy-report", "보고서", 23),
    ("policy-report", "보고서", 24), ("policy-report", "보고서", 25), ("policy-report", "보고서", 26),
    ("policy-report", "보고서", 27), ("policy-report", "보고서", 28), ("policy-report", "보고서", 29),
])
def test_skill_upgrade_follows_only_unmodified_public_edition(four, official, source, title, edition):
    from galpi.backend.store import dump
    from galpi.writing import starters, preferences
    from tests.galpi.test_personal_skills import member

    a, b, c, _ = four
    if source == "policy-report":
        old_pin = {
            22: starters._REPORT_V22, 23: starters._REPORT_V23, 24: starters._REPORT_V24,
            25: starters._REPORT_V25, 26: starters._REPORT_V26, 27: starters._REPORT_V27,
            28: starters._REPORT_V28, 29: starters._REPORT_V29,
        }[edition]
        upgrade = starters._REPORT_UPGRADE
        rule = "결정 대상별로 확정·미정·보류·검토 제외를 구분한다."
    else:
        old_pin, upgrade = starters._PRESS_V10, starters._PRESS_UPGRADE
        rule = "발언 주체와 서술어를 맞추고"
    card = publications(a)[title]
    key, current = card["id"], card["version"]
    private = act(a, "copy", **pin(act(a, "get", key=key).json())).json()
    previous = old_pin if official else "a"*64
    expected = current if official else previous
    with a.web.db() as db:
        db.execute("BEGIN IMMEDIATE")
        mapping = starters._value(db, starters.MIGRATION)
        mapping[source]["sha256"] = old_pin
        db.execute("UPDATE settings SET value=? WHERE name=?", (dump(mapping), starters.MIGRATION))
        db.execute("DELETE FROM settings WHERE name=?", (upgrade,))
        db.execute("UPDATE settings SET value=? WHERE name=?", (dump({key:previous}), starters.SELECTION))
        db.execute("UPDATE galpi_writing_skills SET pin=?,prompt='old' WHERE id=?", (previous,key))
        db.execute("UPDATE galpi_market SET version=? WHERE source=?", (previous,key))
        db.execute("UPDATE galpi_market_skills SET version=?,prompt='old' WHERE skill=?", (previous,key))
        db.execute("UPDATE galpi_skill_additions SET pin=? WHERE skill=?", (previous,key))
        preferences.automatic(db,member(a),key,False)
        preferences.register(db,member(b),key,False,shared_pin=previous)
        for browser in (a,b,c):
            starters.ensure(db,member(browser))
        assert starters._value(db, starters.SELECTION) == {key:expected}
    assert find(a,key)["version"] == expected
    assert find(a,key)["installed"] and not find(a,key)["automatic"]
    assert not find(b,key)["installed"] and find(c,key)["automatic"]
    after = act(a, "get", key=private["key"]).json()
    assert pin(after) == pin(private) and after["prompt"] == private["prompt"]
    prompt = act(a, "get", key=key).json()["prompt"]
    assert (rule in prompt) is official


def test_native_plugin_preserves_old_pins_and_usage_but_never_gets_a_frame(four):
    from galpi import tool_market_store as store
    a, b, *_ = four
    uid, source = account(a), "weekly-compilation"
    with a.web.db() as db:
        db.execute("INSERT INTO galpi_market_pins VALUES(?, 'skill', ?)", (uid, source))
        store.record_use(db, uid, "skill", source)
        store.record_use(db, uid, "plugin", source)

    plugin = find(a, source)
    assert plugin["builtin"] and plugin["kind"] == "plugin" and plugin["installed"] and plugin["pinned"]
    assert plugin["operation"] == "compile-hwpx"
    market(a, "skillRegistration", plugin, enabled=False, status=400)
    market(a, "skillAutomatic", plugin, enabled=True, status=400)
    assert (plugin["users"], plugin["uses"], plugin["popularity"]) == (1, 2, 4)
    assert not find(b, source)["pinned"]
    for kind, expected in (("skill", []), ("plugin", [source])):
        page = market(a, view=dict(term="주간업무보고 취합", type=kind, pinned=True, tab="내 도구"))
        assert [t["id"] for t in page["items"]] == expected
    assert not any(x["key"] == source for x in a.post(LUNA+"/onedit/writing-skills", json={}).json())

    def native(c):
        catalog = c.post(URL, json=dict(action="list")).json()
        assert all(row["id"] != source for row in catalog["items"])
        assert all(row["author"] == plugin["author"] == "행정안전부 정준우" for row in catalog["native"])
        return [row["id"] for row in catalog["native"]]

    assert native(a) == [source]
    launch = dict(action="open-native", id=source, version=plugin["version"])
    assert a.post(URL, json=dict(launch, version="old")).status_code == 409
    assert a.post(URL, json=dict(launch, operation=plugin["operation"])).status_code == 400
    assert a.post(URL, json=launch).json() == dict(id=source, operation="compile-hwpx", version=plugin["version"])
    assert find(a, source)["uses"] == 3
    for action in ("run", "preview-release", "add"):
        response = a.post(URL, json=dict(action=action, id=source, version=1))
        assert response.status_code == 400 and "src" not in response.json()
    package = app_upload(a, "create").json()
    ordinary = find(a, package["id"])
    assert not ordinary.get("builtin") and not ordinary.get("operation")
    assert a.post(URL, json=dict(launch, id=ordinary["id"], version=ordinary["version"])).status_code == 409
    market(a, "pluginRegistration", ordinary, enabled=False, status=400)
    market(a, "pluginRegistration", dict(plugin, version="old"), enabled=False, status=409)
    market(a, "pluginRegistration", plugin, enabled=False)
    removed = find(a, source)
    assert removed["removed"] and not removed["pinned"] and not removed["installed"]
    assert native(a) == [] and native(b) == [source]
    assert a.post(URL, json=launch).status_code == 409
    assert find(a, source)["uses"] == 3
    market(a, "pin", removed, pinned=True, status=409)
    market(a, "pluginRegistration", plugin, enabled=True, status=409)
    market(a, "pluginRegistration", removed, enabled=True)
    assert native(a) == [source] and not find(a, source)["pinned"]
    market(a, "pin", find(a, source), pinned=True)
    with a.web.db() as db:
        assert [r[0] for r in db.execute("SELECT kind FROM galpi_market_pins WHERE account=? AND source=?",
                                        (uid, source))] == ["plugin"]


def test_host_operation_can_register_without_a_writing_guide(four, monkeypatch):
    from galpi import native_plugins

    a = four[0]
    source = "fixture-tool"
    monkeypatch.setitem(native_plugins.OPERATIONS, source, dict(
        operation="fixture-view", version=lambda key, op: "v1", name="가상 보기", field="업무 자동화",
        short="보기", description="격리 검사", example="보기", permissions=[], conditions=[], tags=[]))
    entry = find(a, source)
    assert entry["kind"] == "plugin" and entry["builtin"] and entry["installed"]
    request = dict(action="open-native", id=source, version="v1")
    assert a.post(URL, json=request).json() == dict(id=source, operation="fixture-view", version="v1")
    market(a, "pluginRegistration", entry, enabled=False)
    assert a.post(URL, json=request).status_code == 409


def test_independent_fields_and_authorized_counts(four):
    a, b, c, _ = four
    key = act(a, "save", **SKILL).json()["key"]
    skill = find(a, key)
    for invalid in ("인사·복무", ["비공개"]):
        publish(a, skill, extraFields=invalid, status=400)
    publish(a, skill, extraFields=["예산·회계", "인사·복무", "인사·복무"])
    view = dict(term="예산 인사 자료 검토", field="인사·복무", type="skill")
    page = market(b, view=view)
    assert page["fieldCounts"] == {"예산·회계": 1, "인사·복무": 1}
    assert page["items"][0]["fields"] == ["예산·회계", "인사·복무"]
    assert market(b, view=dict(view, type="plugin"))["total"] == 0
    assert not market(c, view=view)["fieldCounts"]
    publish(a, find(a, key), extraFields=[])
    assert market(b, view=view)["total"] == 0


def test_discovery_ranks_before_paging_and_keeps_each_tool_once():
    from galpi._market_catalog import entry
    from galpi.market_page import paginate

    items = [entry("skill", str(i), 1, "검토", "", "", created=i, popularity=90-i,
                   recommended=i==89) for i in range(90)]
    view = dict(tab="둘러보기", order="기본순")
    pages = [paginate(dict(items=items), dict(view, offset=n)) for n in (0, 36, 72)]
    first = pages[0]["items"]
    assert [(item["id"], item["showcase"]) for item in first[:2]] == [("89", "추천"), ("0", "인기")]
    assert first[5]["id"] == "88" and first[5]["showcase"] == "신규"
    assert len({item["id"] for page in pages for item in page["items"]}) == 90
    assert all(page["fieldCounts"] == {"기타": 90} for page in pages)
    assert paginate(dict(items=items), dict(view, order="인기순"))["items"][0]["id"] == "0"


def test_private_filter_requires_ownership_and_no_active_share_or_review(four):
    a, b, c, admin = four
    skill = act(a, "save", **SKILL).json()
    key = skill["key"]
    app = app_upload(a, "create").json()
    source = app["id"]

    def private(user):
        return {item["id"] for item in market(user, view={"tab": "나만 사용"})["items"]}

    assert {source, key} <= private(a)
    browse = market(a, view={"tab": "둘러보기"})
    assert not {source, key}.intersection(i["id"] for i in browse["items"])
    shared = act(a, "save", **pin(skill), **SKILL, audience="people", emails=[SECOND]).json()
    assert command(a, app, "share", users=[], orgs=[OTHER]).is_success
    assert key not in private(a) and source not in private(a)
    assert find(b, key)["direct"] and key not in private(b)
    assert find(c, source)["direct"] and source not in private(c)
    for recipient, link in ((b, key), (c, source)):
        assert link not in {i["id"] for i in market(recipient, view={"tab": "둘러보기"})["items"]}
        assert link in {i["id"] for i in market(recipient, view={"tab": "공유받음"})["items"]}
    assert act(a, "save", **pin(shared), **SKILL, audience="private").is_success
    assert command(a, app, "share", users=[], orgs=[]).is_success
    assert {source, key} <= private(a)
    browse = market(a, view={"tab": "둘러보기"})
    assert not {source, key}.intersection(i["id"] for i in browse["items"])
    market(admin, "approval", approval=True, ops=True)
    publish(a, find(a, key))
    assert key not in private(a)
    market(admin, "approve", find(admin, key, ops=True), ops=True)
    assert key not in private(a)
    market(a, "stop", find(a, key))
    assert key in private(a)
