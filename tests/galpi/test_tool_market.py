"""Exercise real signed-in routes, with synthetic documents and local model doubles."""
import pytest

from tests.core.test_app import send
from tests.galpi.test_accounts import EMAIL, SECOND, LUNA, browsers, register
from tests.galpi.test_connector_admin import FIRST, operator
from tests.galpi.test_connector_use import setup, user as query_source
from tests.galpi.test_personal_skills import act, pin, upload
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
    return a, b, c, admin


def key(item):
    return {k: item[k] for k in ("kind", "id", "version", "revision")}


def market(c, action="list", item=None, *, ops=False, status=200, **kw):
    payload = dict(action="market." + action, model="luna")
    if item:
        payload.update(key(item))
    response = c.post(ADMIN if ops else MARKET, json={**payload, **kw})
    assert response.status_code == status, response.text[:220]
    assert "no-store" in response.headers["cache-control"]
    return response.json() if status == 200 else {}


def find(c, source, **kw):
    return next((x for x in market(c, **kw)["items"] if x["id"] == source), None)


def publish(c, item, **kw):
    args = dict(confirm=True, scope="org", field="예산·회계", tags=["재정"], example="비목을 대조합니다.")
    return market(c, "publish", item, **{**args, **kw})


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
        assert card["published"] == (user is b)
        assert target in str(card) and "assetChoices" not in card
        assert all(s not in str(card) for s in (excluded, EMAIL, "private.txt", SKILL["prompt"], *files))
        detail = act(user, "get", key=source).json()
        assert [x["name"] for x in detail["attachments"]] == [target]
    assert not act(b, "list").json()["items"]
    assert act(b, "add", **pin(skill), added=True).is_success
    assert find(b, source)["installed"]
    chat = LUNA + "/chats/" + b.post(LUNA + "/chats").json()["id"]
    send(b, chat, "예산 행사비 알려주세요", onedit=compose(**pin(skill)))
    wire = str(site.models[0].inputs[-1])
    assert find(b, source)["uses"] == find(b, source)["users"] == 1
    assert "320만원" in wire and SKILL["prompt"] in wire
    assert all(x not in wire for x in ["비밀 자료", "직접 공유만", "비목을 대조합니다."])
    market(a, "stop", find(a, source))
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
    assert not find(b, source)
    assert find(a, source)["status"] == "outdated"
    assert act(c, "get", key=source).status_code == 403
    assert act(c, "add", **pin(changed), added=True).status_code == 403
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
    skill = act(admin, "save", **SKILL,
                connection=dict(id=key, purpose="원문 확인", required=True)).json()
    publish(admin, find(admin, skill["key"]), scope="all")
    assert not find(b, key) and find(b, skill["key"])["available"]
    assert not find(c, skill["key"])["available"]
    card = find(admin, key, ops=True)
    publish(admin, card, scope="all", ops=True)
    assert not find(c, key) and not find(b, key, model="solar")
    assert not calls and not find(c, skill["key"])["available"]
    listed = find(b, key)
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

    pg.execute("DROP TABLE galpi_market,galpi_market_activity,galpi_market_pins,galpi_market_reports")
    assert not ready(pg_session)
    assert "galpi_schema_required" in upgrade("public").stderr
    for _ in range(2):
        result = upgrade(pg_session.namespace)
        assert result.returncode == 0, result.stderr
    assert ready(pg_session)
    assert not pg_session.execute("SELECT * FROM galpi_market").fetchall()
