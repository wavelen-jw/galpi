"""Route market operations in the transaction opened by the connector registry.

Reads are account- and model-specific. Each mutation resolves the current
edition in this same transaction, including every member of a bundle.
"""
from . import _market_catalog as catalog, _market_publication as publication, _market_registration as registration
from . import market_access as access, market_inbox, tool_bundles, tool_market_store as store
from ._market_admin import admin
from ._market_catalog import FIELDS, FIELD_WORDS, ROLES, STALE
from .connectors import Problem

__all__ = ["user", "admin", "FIELDS", "FIELD_WORDS", "ROLES", "STALE"]


def user(registry, db, uid, model, data):
    action = data["action"]
    if access.recovering(db):
        raise Problem("복구된 업무도구의 권한을 관리자가 확인하고 있습니다.", 503)
    if not store.bundles_enabled() and (action.startswith("market.bundle.")
            or action in ("market.shortcuts", "market.addSelected") or data.get("kind") == "bundle"):
        raise Problem("이 도구에 접근할 수 없습니다.", 403)
    if action == "market.shortcuts":
        items = catalog.visible_tools(registry, db, uid, model, catalog.records(db, uid))
        return tool_bundles.shortcuts(db, uid, registry.organizations.get(uid, ""), items, data.get("id"))
    if action == "market.list" and "view" in data and not store.bundles_enabled():
        from .market_page import paginate
        view = data["view"]
        if not isinstance(view, dict):
            raise Problem("검색 조건을 확인하세요.")
        return paginate(catalog.for_member(registry, db, uid, model, view.get("detail", "")), view)
    payload = catalog.for_member(registry, db, uid, model, grouped=action in ("market.list", "market.read"))
    if action in ("market.list", "market.read"):
        if action == "market.read":
            payload = market_inbox.mark(db, uid, payload, data)
        if data.get("inboxOnly") is True:
            return {"notifications": payload["notifications"], "unread": payload["unread"]}
        return payload
    if action.startswith("market.bundle."):
        target = None if action == "market.bundle.create" else catalog.target(payload, data)
        key = tool_bundles.change(db, uid, payload, data, target)
        result = catalog.for_member(registry, db, uid, model)
        if key:
            result["bundleId"] = key
        return result
    item = catalog.target(payload, data)
    if action == "market.addSelected":
        registration.add_selected(registry, db, uid, model, payload, item, data.get("selected"))
    elif action == "market.pluginRegistration":
        registration.plugin(db, uid, item, data.get("enabled"))
    elif action == "market.agentRegistration":
        registration.agent(db, uid, item, data.get("enabled"))
    elif action in ("market.skillAutomatic", "market.skillRegistration"):
        registration.skill(registry, db, uid, model, item, data)
    elif action == "market.pin":
        targets = [item]
        if "sourceGroup" in data:
            group = catalog.source_group(item)
            if not group or data["sourceGroup"] != group:
                raise Problem("자료원을 다시 확인하세요.", 409)
            targets = [i for i in payload["items"] if catalog.source_group(i) == group]
        for target in targets:
            registration.pin(db, uid, target, data.get("pinned"))
    elif action == "market.report":
        publication.report(db, uid, item, data)
    else:
        publication.change_listing(registry, db, uid, data, item)
    return catalog.for_member(registry, db, uid, model)
