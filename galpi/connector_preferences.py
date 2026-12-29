"""Member consent and source choices for the six shipped public operations only."""
import json

from . import market_access, shared
from .backend.store import dump
from .connectors import Problem
from .workspace import label

GROUPS = {
    "law": "law", "law-cases": "law", "law-interpretations": "law",
    "public-data": "data", "kosis-search": "kosis", "kosis-data": "kosis",
}
NAMES = {"law": "국가법령정보", "data": "공공데이터", "kosis": "국가통계"}
_PREFIX = "galpi.connector.auto.v1."
_INVALID = "자동 검색할 자료원과 동의 설정을 확인하세요."


def _valid(groups):
    return (isinstance(groups, list) and len(groups) <= len(NAMES)
            and all(isinstance(g, str) and g in NAMES for g in groups)
            and len(set(groups)) == len(groups))


def _settings(db, uid, chat=None):
    account = _PREFIX + uid
    local = account + "." + chat if chat else ""
    consent, enabled, override = "pending", set(NAMES), None
    for name, raw in db.execute("SELECT name,value FROM settings WHERE name IN (?,?)", (account, local or account)):
        try:
            stored = json.loads(raw)
        except (ValueError, RecursionError):
            stored = None
        if name == account:
            if (isinstance(stored, dict) and _valid(stored.get("enabled"))
                    and stored.get("consent") in ("pending", "granted", "denied")):
                consent, enabled = stored["consent"], set(stored["enabled"])
            else:
                enabled = set()  # A malformed setting cannot imply consent.
        else:
            override = set(stored) if stored is not None and _valid(stored) else set()
    return consent, enabled, override


def enabled_groups(db, uid):
    """Show the member's choice independently of consent and chat overrides."""
    return _settings(db, uid)[1]


def first_choice(db, uid, chat, groups):
    """A draft may narrow an empty chat, including a branch before its first turn."""
    _, enabled, override = _settings(db, uid, chat)
    chosen = enabled.intersection(groups)
    if override is not None:
        chosen &= override
    set_chat(db, uid, chat, sorted(chosen))


def branch(db, owner, original, new):
    # A fork of a restricted chat should not silently regain external access.
    uid = owner.removeprefix("@account-")
    _, _, override = _settings(db, uid, original)
    if override is not None:
        set_chat(db, uid, new, sorted(override))


def _owns_chat(db, uid, model, chat, workspace):
    return bool(isinstance(chat, str) and 0 < len(chat) <= 80 and chat.isalnum() and db.execute(
        """SELECT 1 FROM active_chats c JOIN users u ON u.id=c.owner
             LEFT JOIN turns t ON t.id=c.head AND t.owner=c.owner
             WHERE c.id=? AND c.owner=? AND (c.head IS NULL OR t.workspace=?)
               AND NOT EXISTS(SELECT 1 FROM settings WHERE name='studio.turn.'||c.head)""",
        (chat, shared.library(uid, model), label(workspace))).fetchone())


def _available(registry, db, uid, model):
    # The market controls discovery, not the underlying data grants. Never add
    # a custom endpoint or an item just because its template has the same name.
    keys = [key for key, decl in registry.configuration.declarations.items() if decl.item.get("_builtin")]
    if not keys:
        return {}
    rows = db.execute("SELECT config FROM galpi_connectors WHERE id IN (SELECT value FROM json_each(?))",
                      (dump(keys),))
    return {c["template"]: c for c in (json.loads(row[0]) for row in rows)
            if c.get("_builtin") and c.get("template") in GROUPS and c["auth"] == "none"
            and not c.get("personal") and registry.allowed(c, uid, model)
            and not registry.network.offline(c["endpoint"])}


def eligible(registry, db, uid, model, chat, workspace):
    """Re-read current permissions and choices before model selection and dispatch."""
    if (not registry.configuration.internet_defaults or model not in shared.ACCOUNT_MODELS
            or not isinstance(chat, str)):
        return {}
    consent, enabled, override = _settings(db, uid, chat)
    if override is not None:
        enabled &= override
    if (consent != "granted" or not enabled or market_access.recovering(db)
            or not _owns_chat(db, uid, model, chat, workspace)
            or model not in registry.site.models.for_workspace(db, uid)
            or not db.execute("""SELECT 1 FROM galpi_accounts WHERE workspace=? AND first_login IS NOT NULL
                 AND NOT EXISTS(SELECT 1 FROM settings WHERE name='work.suspended.'||workspace AND value='1')""",
                              (uid,)).fetchone()):
        return {}
    return {key: item for key, item in _available(registry, db, uid, model).items() if GROUPS[key] in enabled}


def set_chat(db, uid, chat, groups):
    """Caller already validated or created this chat in the same transaction."""
    name = _PREFIX + uid + "." + chat
    if groups is None:
        db.execute("DELETE FROM settings WHERE name=?", (name,))
    else:
        if not _valid(groups):
            raise Problem(_INVALID)
        db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)", (name, dump(groups)))


def user(registry, db, uid, model, data):
    """Caller holds the authenticated member scope and a write lock for mutations."""
    chat = data.get("chat")
    if chat not in (None, "") and not _owns_chat(db, uid, model, chat, data.get("workspace", "")):
        raise Problem("현재 대화의 자료원 설정을 확인할 수 없습니다.", 403)
    action = data["action"]
    consent, enabled, override = _settings(db, uid, chat)
    available = {GROUPS[key] for key in _available(registry, db, uid, model)}
    if action == "auto.set":
        if "group" in data or "enabled" in data:
            group = data.get("group")
            if not isinstance(group, str) or group not in available or type(data.get("enabled")) is not bool:
                raise Problem(_INVALID)
            if data["enabled"]:
                enabled.add(group)
            else:
                enabled.discard(group)
        elif "consent" not in data:
            raise Problem(_INVALID)
        if "consent" in data:
            consent = data["consent"]
            if consent not in ("granted", "denied") or (consent == "granted" and not available):
                raise Problem(_INVALID)
        db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)",
                   (_PREFIX + uid, dump(dict(consent=consent, enabled=sorted(enabled)))))
    elif action == "auto.chat":
        groups = data.get("chatGroups")
        if (not chat or "chatGroups" not in data or
                (groups is not None and (not _valid(groups) or not set(groups) <= (enabled & available)))):
            raise Problem(_INVALID)
        set_chat(db, uid, chat, groups)
        override = set(groups) if groups is not None else None
    elif action != "auto.get":
        raise Problem(_INVALID)
    return dict(groups=[dict(id=g, name=name, enabled=g in enabled)
                        for g, name in NAMES.items() if g in available],
                consent=consent, chatGroups=None if override is None else [
                    g for g in NAMES if g in override and g in enabled and g in available])
