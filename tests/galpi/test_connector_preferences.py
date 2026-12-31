"""Member source cards and current account/room grants. No live network."""
from galpi import connector_preferences as prefs, market_access
from galpi.tool_market_store import record_use
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import post
from tests.galpi.test_connector_config import restart
from tests.galpi.test_connector_defaults import admin
from tests.galpi.test_connector_use import user
from tests.galpi.test_tool_bundles import create, ref
from tests.galpi.test_tool_market import account, find, market, publish
from tests.galpi.test_website import _thread, site


def enabled(state):
    return {g["id"] for g in state["groups"] if g["enabled"]}


def eligible(member, chat, workspace=""):
    with member.web.db() as db:
        return prefs.eligible(member.web.connectors, db, account(member), "luna", chat, workspace)


def cards(member):
    return {c["sourceGroup"]: c for c in market(member)["items"] if c.get("sourceGroup")}


def test_personal_defaults_consent_and_chat_limits_are_separate(admin, browsers):
    member = browsers()
    register(member, SECOND)
    chat = _thread(member).split("/")[-1]
    other = _thread(member).split("/")[-1]
    defaults = user(member, "auto.get", chat=chat)
    assert defaults == dict(groups=[dict(id=k, name=v, enabled=True) for k, v in prefs.NAMES.items()],
                            consent="pending", chatGroups=None)
    assert not eligible(member, chat)
    user(member, "auto.set", consent="granted")
    assert set(eligible(member, chat)) == set(prefs.GROUPS)
    user(member, "auto.chat", chat=chat, chatGroups=["law", "data"])
    assert set(eligible(member, chat)) == {"law", "law-cases", "law-interpretations", "public-data"}
    state = user(member, "auto.set", group="law", enabled=False, chat=chat)
    assert enabled(state) == {"data", "kosis"} and state["chatGroups"] == ["data"]
    restart(admin)
    assert user(member, "auto.get", chat=chat, model="solar") == state
    assert not cards(member)["law"]["automatic"] and cards(admin)["law"]["automatic"]
    assert user(admin, "auto.get") == defaults
    assert set(eligible(member, chat)) == {"public-data"}
    assert set(eligible(member, other)) == {"public-data", "kosis-search", "kosis-data"}
    user(member, "auto.chat", chat=chat, chatGroups=["law"], status=400)
    user(member, "auto.chat", chat=chat, chatGroups=[])
    assert not eligible(member, chat)
    assert user(member, "auto.chat", chat=chat, chatGroups=None)["chatGroups"] is None
    assert set(eligible(member, chat)) == set(eligible(member, other))
    user(member, "auto.set", consent="denied")
    assert not eligible(member, chat) and not eligible(member, other)
    assert len(user(member, "list")["items"]) == 6


def test_reject_invalid_preferences_and_cross_account_or_workspace_access(admin, browsers, site):
    member = browsers()
    register(member, SECOND)
    path = _thread(member)
    chat = path.split("/")[-1]
    for args in ({}, dict(enabled=False), dict(group="law"), dict(group="law", enabled=1),
                 dict(group="law-cases", enabled=True), dict(consent="pending"), dict(consent=True),
                 dict(group="data", enabled=False, consent="invalid")):
        user(member, "auto.set", status=400, **args)
    for bad in ("law", False, [{}], ["law", "law"], ["law-cases"]):
        user(member, "auto.chat", chat=chat, chatGroups=bad, status=400)
    user(member, "auto.chat", chatGroups=[], status=400)
    user(member, "auto.chat", chat=chat, status=400)
    user(admin, "auto.get", chat=chat, status=403)
    user(admin, "auto.chat", chat=chat, chatGroups=[], status=403)
    site.models[0].replies = ["확인했습니다."]
    say(member, path, "luna", "업무 계획", workspace="예산")
    user(member, "auto.set", chat=chat, consent="granted", status=403)
    user(member, "auto.chat", chat=chat, chatGroups=[], status=403)
    state = user(member, "auto.get", chat=chat, workspace="예산")
    assert state["consent"] == "pending" and enabled(state) == set(prefs.NAMES)
    user(member, "auto.set", chat=chat, consent="granted", workspace="예산")
    assert eligible(member, chat, "예산")
    assert not eligible(member, chat) and not eligible(admin, chat, "예산")


def test_market_publication_cannot_grant_or_revoke_search_permissions(admin, monkeypatch):
    chat = _thread(admin).split("/")[-1]
    law = cards(admin)["law"]
    user(admin, "auto.set", consent="granted")
    market(admin, "stop", find(admin, law["id"], ops=True), ops=True)
    assert "law" in eligible(admin, chat)
    assert law["id"] not in {f["id"] for f in cards(admin)["law"]["features"]}
    item = next(c for c in post(admin, "list")["items"] if c["template"] == "law")
    post(admin, "pause", item)
    assert set(eligible(admin, chat)) == set(prefs.GROUPS) - {"law"}
    monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    restart(admin)
    assert not cards(admin) and not user(admin, "auto.get")["groups"]
    assert not eligible(admin, chat)
    user(admin, "auto.set", group="law", enabled=True, status=400)


def test_dispatch_rechecks_member_model_recovery_and_malformed_preferences(admin):
    chat = _thread(admin).split("/")[-1]
    uid = account(admin)
    user(admin, "auto.set", consent="granted")
    with admin.web.db() as db:
        def allowed():
            return prefs.eligible(admin.web.connectors, db, uid, "luna", chat, "")

        assert allowed()
        for key, value in (("work.models." + uid, "solar"), ("work.suspended." + uid, "1"),
                           (market_access.RECOVERY, "1"), (prefs._PREFIX + uid + "." + chat, "invalid")):
            db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)", (key, value))
            assert not allowed()
            db.execute("DELETE FROM settings WHERE name=?", (key,))
        assert allowed()
        db.execute("UPDATE settings SET value='invalid' WHERE name=?", (prefs._PREFIX + uid,))
        assert not allowed()


def test_source_card_keeps_feature_pins_search_and_distinct_users(admin, browsers):
    member = browsers()
    register(member, SECOND)
    law = cards(member)["law"]
    primary, cases, _ = law["features"]
    assert [r["id"] for r in law["exampleRows"]] == [f["id"] for f in law["features"]]
    population = cards(member)["kosis"]["exampleRows"][-1]
    assert "DT_1B040A3" not in population["task"] and "DT_1B040A3" in population["text"]
    for term in (population["task"], "DT_1B040A3"):
        assert market(member, view=dict(type="connector", term=term))["items"][0]["sourceGroup"] == "kosis"
    page = market(member, view=dict(type="connector", term="판례", detail="connector/" + cases["id"]))
    assert page["items"] == [law] and page["detail"]["name"] == cases["name"]
    market(member, "pin", page["detail"], pinned=True)
    assert cards(member)["law"]["pinned"]
    market(member, "pin", law, sourceGroup="data", pinned=False, status=409)
    market(member, "pin", law, sourceGroup="law", pinned=False)
    assert not cards(member)["law"]["pinned"]
    market(member, "pin", law, sourceGroup="law", pinned=True)
    assert market(member, view=dict(detail="connector/" + cases["id"]))["detail"]["pinned"]
    assert not cards(admin)["law"]["pinned"]
    with member.web.db() as db:
        record_use(db, account(member), "connector", primary["id"])
        record_use(db, account(member), "connector", cases["id"])
        record_use(db, account(admin), "connector", cases["id"])
    card = cards(member)["law"]
    assert (card["uses"], card["users"], card["popularity"]) == (3, 2, 7)
    market(admin, "stop", find(admin, cases["id"], ops=True), ops=True)
    remaining = cards(member)["law"]
    assert remaining["uses"] == 1
    assert all(row["id"] != cases["id"] for row in remaining["exampleRows"])


def test_operator_example_keeps_both_lines_with_its_own_operation(admin, browsers):
    member = browsers()
    register(member, SECOND)
    cases = cards(member)["law"]["features"][1]
    custom = "임대차 관련 판례 검색\n선고일과 사건번호 확인"
    publish(admin, find(admin, cases["id"], ops=True), scope="all", field="법령·제도", example=custom, ops=True)
    law = cards(member)["law"]
    assert len(law["exampleRows"]) == len(law["features"]) == 3
    assert law["exampleRows"][1] == dict(id=cases["id"], task=custom, text=custom)


def test_bundles_retain_individual_operations_and_pin_consent(admin, monkeypatch):
    monkeypatch.setenv("GALPI_TOOL_BUNDLES", "1")
    listing = market(admin)
    assert len(listing["bundleConnectors"]) == 6
    assert len(cards(admin)) == 3
    cases = next(c for c in listing["bundleConnectors"] if c["template"] == "law-cases")
    bundle = create(admin, [ref("connector", cases["id"])])
    shortcut, = market(admin, "shortcuts", id=bundle["id"])["tools"]
    assert shortcut["id"] == cases["id"] and shortcut["name"] == cases["name"]
    choice = {k: cases[k] for k in ("kind", "id", "version", "revision", "permissions")}
    market(admin, "addSelected", bundle, selected=[dict(choice, confirm=True)])
    assert [i["id"] for i in market(admin)["bundleConnectors"] if i["pinned"]] == [cases["id"]]
    assert user(admin, "auto.get")["consent"] == "pending"
