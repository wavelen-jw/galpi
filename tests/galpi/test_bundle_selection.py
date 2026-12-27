"""Bulk consent uses the same signed-in catalog, grants and transaction as individual additions."""
from starlette.exceptions import HTTPException

from galpi import plugin_store
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import operator
from tests.galpi.test_connector_use import setup
from tests.galpi.test_personal_skills import act
from tests.galpi.test_plugins import upload
from tests.galpi.test_tool_bundles import create, ref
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


def test_selected_connector_only_pins_it_without_queries_or_other_installations(operator, browsers):
    owner, member = operator, browsers()
    register(member, SECOND)
    owner.web.connectors.organizations.update({account(owner): ORG, account(member): ORG})
    source, calls = setup(owner, audience="selected", orgs=[ORG])
    publish(owner, find(owner, source["id"], ops=True), scope="all", ops=True)
    app = offer(owner, "plugin", upload(owner, "create").json()["id"])
    group = create(owner, [ref("connector", source["id"]), app])
    publish(owner, group)
    bundle = find(member, group["id"])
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
