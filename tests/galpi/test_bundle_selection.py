"""Bulk consent uses the same signed-in catalog, grants and transaction as individual additions."""
from types import SimpleNamespace

import pytest
from starlette.exceptions import HTTPException

from galpi import plugin_store
from galpi._market_catalog import connector as connector_card
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import operator
from tests.galpi.test_connector_use import setup
from tests.galpi.test_personal_skills import act
from tests.galpi.test_plugins import upload
from tests.galpi.test_tool_bundles import create, enable_bundles, ref
from tests.galpi.test_tool_market import ORG, SKILL, account, find, four, key, market, publish
from tests.galpi.test_website import site


def consent(item):
    return dict(**key(item), confirm=True, permissions=item["permissions"], requiresLogin=item.get("requiresLogin", False))


def offer(owner, kind, uid):
    publish(owner, find(owner, uid))
    return ref(kind, uid)


def test_bulk_choices_reviewed_before_add_and_rolled_back_together(four, monkeypatch):
    owner, member, _, _ = four
    skill = offer(owner, "skill", act(owner, "save", **SKILL).json()["key"])
    app = offer(owner, "plugin", upload(owner, "create", permissions=["storage", "ai"]).json()["id"])
    another = offer(owner, "plugin", upload(owner, "create", permissions=[]).json()["id"])
    group = create(owner, [skill, app])
    publish(owner, group)
    bundle = find(member, group["id"])
    first, second, outside = [consent(find(member, ref["id"])) for ref in (skill, app, another)]
    assert second["permissions"] and not second["requiresLogin"]
    for selected, code in [
        ([], 400), ([first, None], 400), ([first, first], 403), ([first, outside], 403),
        ([first, dict(second, confirm=False)], 400), ([first, dict(second, permissions=[])], 409),
        ([first, dict(second, version="2")], 409), ([first, dict(second, requiresLogin=True)], 409),
    ]:
        market(member, "addSelected", bundle, selected=selected, status=code)
    assert not find(member, skill["id"])["installed"] and not find(member, app["id"])["installed"]

    def changed(*args):
        raise HTTPException(409, "changed")

    with monkeypatch.context() as ctx:
        ctx.setattr(plugin_store, "add_offered", changed)
        market(member, "addSelected", bundle, selected=[first, second], status=409)
    assert not find(member, skill["id"])["installed"]
    market(member, "addSelected", bundle, selected=[first, second])
    assert find(member, skill["id"])["installed"] and find(member, app["id"])["installed"]
    assert not find(member, another["id"])["installed"] and not find(member, group["id"])["pinned"]
    market(member, "addSelected", bundle, selected=[second], status=409)
    market(owner, "stop", find(owner, group["id"]))
    market(member, "addSelected", bundle, selected=[first], status=403)
    assert find(member, app["id"])["installed"]


@pytest.mark.parametrize("auth,personal,oauth,label,server_auth", [
    ("none", False, False, "별도 인증 없음", False),
    ("bearer", False, False, "기관 공통 인증", True),
    ("header", True, False, "본인 인증값 필요", False),
    ("bearer", True, False, "본인 인증값 필요", False),
    ("bearer", True, True, "기관 계정 연결 필요", False),
])
def test_connector_auth_for_bundle_matches_detail(auth, personal, oauth, label, server_auth):
    registry = SimpleNamespace(configuration=SimpleNamespace(permitted=lambda item: True))
    source = dict(id="sample", revision=1, enabled=True, name="자료", kind="mcp", description="",
                  auth=auth, personal=personal, _secret="private-test-key")
    if oauth:
        source["oauth"] = "private-profile-id"
    item = connector_card(registry, source)
    assert item["authLabel"] == label and label in item["permissions"]
    assert item["serverAuth"] is server_auth
    assert "private-" not in str(item)


def test_selected_connector_only_pins_it_without_queries_or_other_installations(operator, browsers):
    market(operator, "approval", approval=False, ops=True)
    owner, member = operator, browsers()
    register(member, SECOND)
    owner.web.connectors.organizations.update({account(owner): ORG, account(member): ORG})
    source, calls = setup(owner, audience="selected", orgs=[ORG])
    publish(owner, find(owner, source["id"], ops=True), scope="all", ops=True)
    app = offer(owner, "plugin", upload(owner, "create").json()["id"])
    group = create(owner, [ref("connector", source["id"]), app])
    publish(owner, group)
    bundle = find(member, group["id"])
    shortcuts = market(member, "shortcuts", id=group["id"])
    assert [it["id"] for it in shortcuts["tools"]] == [source["id"], app["id"]]
    alternate = market(member, "shortcuts", id=group["id"], model="solar")
    assert alternate["unavailable"] == 1 and source["id"] not in str(alternate)
    assert not calls
    connector = find(member, source["id"])
    assert connector["serverAuth"] and not connector["pinned"]
    choice = consent(connector)
    market(member, "addSelected", bundle, selected=[choice], status=403, model="solar")
    market(member, "addSelected", bundle, selected=[choice])
    assert find(member, source["id"])["pinned"]
    assert not find(member, app["id"])["installed"] and not calls
    market(owner, "stop", find(owner, source["id"], ops=True), ops=True)
    market(member, "addSelected", bundle, selected=[choice], status=403)
    assert not calls


def test_chat_shortcuts_follow_public_editions_and_never_carry_grants(four):
    owner, member, other, admin = four
    skill = offer(owner, "skill", act(owner, "save", **SKILL).json()["key"])
    private = upload(owner, "create", permissions=["storage"]).json()
    app = offer(owner, "plugin", upload(owner, "create", permissions=["ai"]).json()["id"])
    group = create(owner, [skill, ref("plugin", private["id"]), app])
    uid = group["id"]
    market(member, "shortcuts", id=uid, status=403)
    market(member, "shortcuts", id="", status=400)
    publish(owner, group)
    market(other, "shortcuts", id=uid, status=403)
    before = market(member, "shortcuts", id=uid)
    assert set(before) == {"name", "version", "tools", "unavailable"}
    assert before["unavailable"] == 1 and before["version"] == "1"
    assert [t["id"] for t in before["tools"]] == [skill["id"], app["id"]]
    assert not any(t["installed"] for t in before["tools"])
    assert all(t.keys() <= {"id", "name", "version", "kind", "installed", "builtin", "requiresLogin"}
               for t in before["tools"])
    assert not any(value in str(before) for value in (SKILL["prompt"], private["id"], group["description"]))
    market(member, "addSelected", find(member, uid), selected=[consent(find(member, app["id"]))])
    added = market(member, "shortcuts", id=uid)
    assert [t["installed"] for t in added["tools"]] == [False, True]
    market(admin, "approval", approval=True, ops=True)
    market(owner, "bundle.update", find(owner, uid), name="묶음 수정", description="사용 안내",
           questions=["비공개 질문"], members=[app])
    publish(owner, find(owner, uid))
    assert market(member, "shortcuts", id=uid) == added
    market(admin, "approve", find(admin, uid, ops=True), ops=True)
    current = market(member, "shortcuts", id=uid)
    assert current["version"] == "2" and current["tools"] == added["tools"][1:]
    market(owner, "stop", find(owner, app["id"]))
    assert market(member, "shortcuts", id=uid)["tools"] == []
    market(owner, "stop", find(owner, uid))
    market(member, "shortcuts", id=uid, status=403)
