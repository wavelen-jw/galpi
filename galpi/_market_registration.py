"""Account registration, automatic selection and pins within the caller's transaction."""
from starlette.exceptions import HTTPException

from . import native_plugins, plugin_store, shared
from ._market_catalog import STALE, agent_setting, target
from .connectors import Problem
from .plugins import _Directory
from .writing import preferences


def _register_skill(db, owner, item, enabled):
    pin = None if item.get("builtin") or item["owned"] else item["version"]
    preferences.register(db, owner, item["id"], enabled, shared_pin=pin)


def add_selected(registry, db, uid, model, payload, bundle, selected):
    """One write transaction. Check each consent against the viewer's current offer."""
    if bundle["kind"] != "bundle" or not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise Problem("추가할 구성 도구를 선택하세요.")
    remaining = {(r["kind"], r["id"]) for r in bundle["members"] if r}
    tools = []
    for choice in selected:
        if not isinstance(choice, dict) or choice.get("confirm") is not True:
            raise Problem("도구별 권한을 확인하세요.")
        tool = target(payload, choice)
        key = (tool["kind"], tool["id"])
        if key not in remaining or not tool["available"]:
            raise Problem("이용 가능한 구성 도구를 다시 확인하세요.", 403)
        remaining.remove(key)
        if (choice.get("permissions") != tool["permissions"]
                or choice.get("requiresLogin", False) is not tool.get("requiresLogin", False)
                or tool["owned"] or (tool["pinned"] if tool["kind"] == "connector" else tool["installed"])):
            raise Problem(STALE, 409)
        tools.append(tool)
    owner = shared.principal(uid, model, registry.site.models.allowed)
    owner.organizations = registry.organizations
    owner.organization = registry.organizations.get(uid, "")
    directory = _Directory(registry.site.plugins, db)
    try:
        for tool in tools:
            key = tool["id"]
            if tool["kind"] == "skill":
                _register_skill(db, owner, tool, True)
            elif tool["kind"] == "plugin" and tool.get("builtin"):
                plugin(db, uid, tool, True)
            elif tool["kind"] == "plugin":
                plugin_store.add_offered(db, uid, registry.organizations,
                    dict(id=key, version=int(tool["version"]), permissions=tool["permissions"]), directory.allowed)
            else:
                db.execute("INSERT INTO galpi_market_pins VALUES(?,?,?) ON CONFLICT DO NOTHING",
                           (uid, "connector", key))
    except HTTPException as exc:
        raise Problem("도구를 추가하지 못했습니다. 이용 권한과 버전을 다시 확인하세요.", exc.status_code) from None


def plugin(db, uid, item, enabled):
    if (item["kind"] != "plugin" or not item.get("builtin") or type(enabled) is not bool
            or item["id"] not in native_plugins.OPERATIONS):
        raise Problem("온AI 플러그인 등록 설정을 확인하세요.")
    setting = native_plugins.removed_setting(uid, item["id"])
    if enabled:
        db.execute("DELETE FROM settings WHERE name=?", (setting,))
    else:
        pin(db, uid, item, False)
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (setting, "1"))


def weekly_registration(db, uid, enabled):
    setting = "galpi.agent.registered.weekly-report." + uid
    if enabled:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (setting, "1"))
    else:
        db.execute("DELETE FROM settings WHERE name=?", (setting,))


def agent(db, uid, item, enabled):
    """Change discovery only. Existing collection jobs and their grants are independent."""
    if item["kind"] != "agent" or type(enabled) is not bool:
        raise Problem("에이전트 등록 설정을 확인하세요.")
    setting = agent_setting(uid, item["id"])
    if item["id"] == "weekly-report":
        weekly_registration(db, uid, enabled)
    if enabled:
        db.execute("DELETE FROM settings WHERE name=?", (setting,))
    else:
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (setting, "1"))
        db.execute("DELETE FROM galpi_market_pins WHERE account=? AND kind='agent' AND source=?",
                   (uid, item["id"]))


def skill(registry, db, uid, model, item, data):
    """Registration and automatic selection are separate account preferences."""
    enabled = data.get("enabled")
    if item["kind"] != "skill" or item.get("operation") or type(enabled) is not bool:
        raise Problem("스킬 설정을 확인하세요.")
    owner = shared.principal(uid, model, registry.site.models.allowed)
    if data["action"] == "market.skillAutomatic":
        if not item["installed"]:
            raise Problem("내 스킬에 등록한 후 설정하세요.", 409)
        preferences.automatic(db, owner, item["id"], enabled)
    else:
        if enabled and not item["available"]:
            raise Problem("스킬 자료와 권한을 확인하세요.", 403)
        _register_skill(db, owner, item, enabled)


def pin(db, uid, item, pinned):
    if pinned and item.get("builtin") and item["kind"] in ("agent", "plugin") and item["removed"]:
        raise Problem("내 도구에 등록한 후 고정하세요.", 409)
    if type(pinned) is not bool:
        raise Problem("고정 여부를 확인하세요.")
    values = (uid, item["kind"], item["id"])
    if item["kind"] == "plugin" and item["id"] in native_plugins.FORMER_SKILLS:
        db.execute("DELETE FROM galpi_market_pins WHERE account=? AND kind='skill' AND source=?",
                   (uid, item["id"]))
    if item["kind"]=="agent":
        if item["id"] == "weekly-report" and item["installed"]:
            weekly_registration(db, uid, True)
        setting="galpi.agent.hidden."+item["id"]+"."+uid
        if pinned:
            db.execute("DELETE FROM settings WHERE name=?",(setting,))
        else:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(setting,"1"))
    if pinned:
        db.execute("INSERT INTO galpi_market_pins VALUES(?,?,?) ON CONFLICT DO NOTHING", values)
    else:
        db.execute("DELETE FROM galpi_market_pins WHERE account=? AND kind=? AND source=?", values)
