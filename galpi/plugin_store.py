"""Member-owned plugin packages, publication audience and per-account consent."""
import json
import re
import secrets
import unicodedata
from time import time_ns

from starlette.exceptions import HTTPException

from .backend.store import digest, now
from .team_access import matching_people
from . import tool_market_store, market_access
from .plugin_package import url_reference


_UNAVAILABLE = "이 플러그인을 사용할 수 없습니다. 공유 상태를 확인하세요."
_CHANGED = "등록 정보가 변경됐습니다. 플러그인 목록에서 다시 확인하세요."


PERMISSIONS = frozenset(("sheet.read", "sheet.write", "ai", "chat.read", "files.read", "chat.write", "sources.read", "document.propose", "storage"))
VALUE_LIMIT = 64 * 1024
STORAGE_LIMIT = 512 * 1024


class Blocked(HTTPException):
    def __init__(self):
        super().__init__(403, "관리자가 이 버전의 실행을 긴급 차단했습니다. 내 저장 데이터에서 저장본을 확인하세요.")


def permissions(value):
    if (not isinstance(value, list) or len(value) > len(PERMISSIONS)
            or any(not isinstance(v, str) or v not in PERMISSIONS for v in value)
            or len(set(value)) != len(value)):
        raise HTTPException(400, "요청 권한을 확인하세요.")
    return sorted(value)


def _ready(db):
    try:
        db.require_tables("galpi_plugins", "galpi_plugin_versions", "galpi_plugin_installs",
                          "galpi_plugin_data", "galpi_plugin_history", "galpi_plugin_data_set_pkey",
                          "galpi_plugin_work")
    except RuntimeError as exc:
        if not str(exc).startswith("upgrade_schema_required:"):
            raise
        raise HTTPException(503, "플러그인 저장소를 먼저 설치하세요.") from None
    if not db.execute("""SELECT 1 FROM pg_attribute WHERE to_regclass('galpi_plugin_work_title_key') IS NOT NULL
            AND attrelid='galpi_plugin_installs'::regclass
            AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='galpi_plugin_versions'::regclass
                        AND attname='short' AND atttypid='text'::regtype AND attnotnull AND NOT attisdropped)
            AND attname='work_key' AND atttypid='text'::regtype AND attnotnull AND NOT attisdropped""").fetchone():
        raise HTTPException(503, "플러그인 저장소 업그레이드가 필요합니다.")


def _text(value, limit, *, multiline=False):
    if not isinstance(value, str):
        raise HTTPException(400, "플러그인 입력 내용을 확인하세요.")
    text = unicodedata.normalize("NFC", value.strip()).replace("\r\n", "\n")
    if len(text) > limit or not (text.replace("\n", "") if multiline else text).isprintable():
        raise HTTPException(400, "글자 수와 입력 형식을 확인하세요.")
    return text


def _targets(values):
    if not isinstance(values, list) or any(not isinstance(k, str) or not k.isprintable() for k in values):
        raise HTTPException(400, "공유 대상을 확인하세요.")
    return sorted(set(values))


def _person(uid, account):
    # Stable only within the viewer's directory. Never expose workspace IDs.
    return digest(f"plugin:{uid}:{account}".encode())


def _people(db, uid, query, orgs=None):
    rules = market_access.policy(db) if orgs is not None else None
    return {_person(uid, account): f"{person['name']} · {person['hint']}"
            for account, person in matching_people(db, uid, _text(query, 80))
            if orgs is None or market_access.permits(rules, orgs, uid, orgs.get(account, ""), "plugin")}


def _recipients(db, uid, keys):
    if not keys:
        return []
    rows = db.execute("""SELECT workspace FROM galpi_accounts WHERE first_login IS NOT NULL
        AND workspace<>? AND NOT EXISTS (SELECT 1 FROM settings
        WHERE name='work.suspended.'||workspace AND value='1')
        AND encode(sha256(convert_to('plugin:'||?||':'||workspace,'UTF8')),'hex')=ANY(?::text[])""",
        (uid, uid, keys))
    selected = sorted(row[0] for row in rows)
    if len(selected) != len(keys):
        raise HTTPException(400, "공유받을 사용자를 다시 선택하세요.")
    return selected


def _visible(db, uid, orgs, key=None, *, content=False, history=True, edition=None):
    # A market release never grants discovery of later private releases. The
    # publication and any separate direct share are checked in the same snapshot.
    scope = "NULL::bigint"
    market = ""
    has_market, has_blocks = db.execute("""SELECT to_regclass('galpi_market') IS NOT NULL,
        to_regclass('galpi_market_blocks') IS NOT NULL""").fetchone()
    if market_access.recovering(db):
        raise HTTPException(503, "복구 후 관리자 확인이 필요합니다. 개인 저장 데이터는 보존됩니다.")
    custody = ""
    owned_history = "p.owner=:uid"
    if has_market and db.execute("SELECT to_regclass('galpi_market_custody') IS NOT NULL").fetchone()[0]:
        custody = " LEFT JOIN galpi_market_custody f ON f.plugin=p.id "
        owned_history = "(p.owner=:uid AND (f.plugin IS NULL OR r.version=f.release OR r.version>f.cutoff))"
    if has_market:
        scope = "published.version"
        market = """LEFT JOIN galpi_market m ON m.source=p.id AND m.kind='plugin'
                AND m.owner=p.owner AND m.status='public'
                AND (m.scope='all' OR (m.scope='org' AND m.org=:org))
            LEFT JOIN galpi_plugin_versions published ON published.plugin=p.id
                AND published.version::text=m.version"""
    # Keep the check and the version selection in one snapshot. A blocked
    # installation still owns its saved work and may switch to a safe edition.
    holds = ("SELECT plugin,version,active,revision FROM galpi_market_blocks" if has_blocks else
             "SELECT NULL::text AS plugin,0::bigint AS version,false AS active,0 AS revision WHERE false")
    sql = """WITH holds AS NOT MATERIALIZED (""" + holds + """), audience AS (
        SELECT p.*,a.display_name,((p.owner=ANY(:peers::text[]))=(:inclusive=1) AND
            coalesce(:uid=ANY(p.recipients) OR :org=ANY(p.organizations),false)) AS shared,
            """ + scope + """ AS publication
        FROM galpi_plugins p JOIN galpi_accounts a ON a.workspace=p.owner
        """ + market + """
        WHERE a.first_login IS NOT NULL
        AND EXISTS (SELECT 1 FROM galpi_accounts WHERE workspace=:uid AND first_login IS NOT NULL)
        AND NOT EXISTS (SELECT 1 FROM settings WHERE value='1'
            AND name IN ('work.suspended.'||:uid,'work.suspended.'||p.owner))"""
    _, direct = market_access.direct(db, orgs, uid, "plugin")
    params = dict(uid=uid, org=orgs.get(uid), **direct)
    if key is not None:
        sql += " AND p.id=:key"
        params["key"] = key
    sql += """), available AS (
        SELECT *, CASE WHEN owner=:uid OR shared THEN latest ELSE publication END AS offered
        FROM audience WHERE owner=:uid OR shared OR publication IS NOT NULL)
        SELECT p.id,p.owner,p.recipients,p.organizations,p.offered AS latest,p.display_name,p.shared,p.publication,
        v.version,v.name,v.description,v.short,v.kind,v.permissions,v.address,
        coalesce(b.active,false) AS blocked,coalesce(b.revision,0) AS block_revision,
        replace(i.grant_key,'market.','') AS grant_key,i.data_key,i.work_key,
        (i.version=v.version AND i.permissions=v.permissions) AS installed"""
    if history:
        # A direct grantee can also roll back releases they previously used.
        # A market grantee sees just the pinned and currently offered versions.
        sql += """,(SELECT json_agg(json_build_object(
            'version',r.version,'name',r.name,'description',r.description,'short',r.short,'kind',r.kind,
            'address',r.address,'permissions',r.permissions,'notes',r.notes,'created',r.created,
            'blocked',coalesce(hb.active,false))
            ORDER BY r.version DESC) FROM galpi_plugin_versions r
            LEFT JOIN holds hb ON hb.plugin=r.plugin AND hb.version=r.version
            WHERE r.plugin=p.id AND (""" + owned_history + """ OR r.version IN (p.offered,p.publication,i.version)
                OR (p.shared AND EXISTS(SELECT 1 FROM galpi_plugin_history h WHERE h.plugin=p.id
                AND h.account=:uid AND h.version=r.version)))) AS versions"""
    if content:
        sql += ",v.content"
    sql += """
        FROM available p LEFT JOIN galpi_plugin_installs i ON i.plugin=p.id AND i.account=:uid
            AND (p.owner=:uid OR p.shared OR i.version=p.publication OR i.grant_key LIKE 'market.%')
        """ + custody + """ JOIN galpi_plugin_versions v ON v.plugin=p.id"""
    if edition is None:
        # Keep the installed version pinned. A new recipient with both routes
        # may still review a safe publication when the direct release is held.
        sql += """ AND v.version=coalesce(i.version,CASE WHEN p.owner<>:uid AND p.publication IS NOT NULL
            AND EXISTS (SELECT 1 FROM holds x WHERE x.plugin=p.id AND x.version=p.offered AND x.active IS TRUE)
            THEN p.publication ELSE p.offered END)"""
    else:
        params["edition"] = edition
        sql += " AND v.version=:edition AND (" + owned_history.replace("r.version","v.version") + """
                OR v.version IN (p.offered,p.publication,i.version))"""
    return db.execute(sql+""" LEFT JOIN holds b ON b.plugin=v.plugin AND b.version=v.version
        ORDER BY v.name,p.id""", params)


def revoke_market(db, key, orgs):
    """Reconcile access after either route changes. Account data is independent."""
    owner, users, groups = db.execute(
        "SELECT owner,recipients,organizations FROM galpi_plugins WHERE id=?", (key,)
    ).fetchone() or (None, [], [])
    if not owner:
        return
    direct = {owner, *users, *(u for u, group in orgs.items() if group in groups)}
    release = None
    if tool_market_store.ready(db):
        release = db.execute("""SELECT version,scope,org FROM galpi_market
            WHERE kind='plugin' AND source=? AND owner=? AND status='public'""", (key,owner)).fetchone()
    # Keep market pins across a public update, never across withdrawal.
    # The rotating run grant is unchanged
    # while another route, e.g. a direct share, still grants this edition.
    audience = [u for u, group in orgs.items() if release and release["scope"] == "org" and group == release["org"]]
    args = dict(key=key, owner=owner, everyone=int(bool(release and release["scope"] == "all")),
                audience=audience)
    db.execute("""UPDATE galpi_plugin_installs SET grant_key=substr(grant_key,8)
        WHERE plugin=:key AND grant_key LIKE 'market.%'
        AND :everyone=0 AND NOT (account=ANY(:audience::text[]))""", args)
    if release:
        # A colleague may have installed this edition through direct sharing
        # before publication. It is now covered by both grants.
        db.execute("""UPDATE galpi_plugin_installs SET grant_key='market.'||grant_key
            WHERE plugin=:key AND account<>:owner AND grant_key NOT LIKE 'market.%'
            AND version::text=:version AND (:everyone=1 OR account=ANY(:audience::text[]))""",
            dict(args, version=release["version"]))
    db.execute("""DELETE FROM galpi_plugin_installs WHERE plugin=? AND grant_key NOT LIKE 'market.%'
        AND NOT (account=ANY(?::text[]))""", (key, sorted(direct)))


def preview(db, uid, orgs, key, version, revision=None, *, content=False):
    """Look up an immutable offered edition, without issuing any app capability."""
    _ready(db)
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key) or type(version) is not int:
        raise HTTPException(400, _UNAVAILABLE)
    row = _visible(db, uid, orgs, key, edition=version, history=False, content=content).fetchone()
    if not row:
        raise HTTPException(403, _UNAVAILABLE)
    if row["blocked"]:
        raise Blocked()
    if revision is not None and row["block_revision"] != revision:
        raise HTTPException(403, _CHANGED)
    return row


def _item(uid, row) -> dict:
    own = row["owner"] == uid
    item = dict(id=row["id"], name=row["name"], description=row["description"], short=row["short"], kind=row["kind"],
                version=row["version"], latest=row["latest"], permissions=row["permissions"], owned=own,
                blocked=row["blocked"],
                direct=bool(row["shared"] and not own), installed=bool(row["installed"]),
                author=row["display_name"] or "사용자")
    if row["publication"] is not None:
        item["marketVersion"] = row["publication"]
    if item["installed"]:
        # The library can identify local drafts for this installation without
        # learning the grant itself or the authenticated service principal.
        item["workKey"] = digest(("tab-work:" + row["work_key"]).encode())
    if "versions" in row.keys():
        item["versions"] = row["versions"]
        for release in item["versions"]:
            address = release.pop("address")
            if address:
                release["url"] = address
    if own:
        item.update(users=[_person(uid, account) for account in row["recipients"]], orgs=row["organizations"])
    if row["kind"] == "url":
        item["url"] = row["address"]
    return item


def catalog(db, uid, orgs, *, allow_url=None, market_only=False):
    _ready(db)
    rows = _visible(db, uid, orgs).fetchall()
    # The library needs only a timestamp. Do not load work contents, expose
    # service identities or advertise detached records to a new installation.
    updated = dict(db.execute("""SELECT i.plugin,max(w.updated) FROM galpi_plugin_installs i
        JOIN galpi_plugin_work w USING(account,plugin,work_key)
        WHERE i.account=? GROUP BY i.plugin""", (uid,)))
    selected = {account for r in rows if r["owner"] == uid for account in r["recipients"]}
    labels = {}
    if selected and not market_only:
        for account, name in db.execute("""SELECT workspace,display_name FROM galpi_accounts
                WHERE workspace=ANY(?::text[])""", (sorted(selected),)):
            labels[_person(uid, account)] = name or "사용자"
    items = []
    for row in rows:
        item = _item(uid, row)
        if item["installed"] and row["id"] in updated:
            item["workUpdated"] = updated[row["id"]] // 1000
        if allow_url and not item["owned"]:
            if not allow_url(uid, item.get("url")):
                continue
            item["versions"] = [v for v in item["versions"] if allow_url(uid, v.get("url"))]
            if not any(v["version"] == item.get("marketVersion") for v in item["versions"]):
                item.pop("marketVersion", None)
        items.append(item)
    if market_only:
        return {"items": items}
    mode, _ = market_access.direct(db, orgs, uid, "plugin")
    rules = market_access.policy(db)
    groups = sorted(g for g in set(orgs.values()) if market_access.permits(rules, orgs, uid, g, "plugin"))
    payload: dict = dict(items=items, accounts=labels, orgs=groups)
    if mode != "open":
        payload["directPolicy"] = mode
    return payload


def _current(db, uid, orgs, key, version, *, content=False, history=True):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key) or type(version) is not int:
        raise HTTPException(400, "플러그인과 버전을 확인하세요.")
    row = _visible(db, uid, orgs, key, content=content, history=history).fetchone()
    if not row:
        raise HTTPException(403, _UNAVAILABLE)
    if row["version"] != version:
        raise HTTPException(409, _CHANGED)
    return row


def _installed(db, uid, orgs, key, version, *, content=False, history=False):
    _ready(db)
    row = _current(db, uid, orgs, key, version, content=content, history=history)
    if not row["installed"]:
        raise HTTPException(403, "권한을 확인하고 내 플러그인에 추가하세요.")
    if row["blocked"]:
        raise Blocked()
    return row


def authorize(db, uid, orgs, key, version, grant=None):
    row = _installed(db, uid, orgs, key, version, history=grant is None)
    if grant is not None and grant != row["grant_key"]:
        raise HTTPException(403, "설치 정보가 변경됐습니다. 플러그인을 다시 여세요.")
    return _item(uid, row)


def resolve(db, uid, orgs, key, version):
    row = _installed(db, uid, orgs, key, version, content=True, history=True)
    # This grant stays in the server-side run. Reinstalling the same edition
    # or returning to it later must never revive a previous execution ticket.
    return dict(_item(uid, row), _grant=row["grant_key"]), row["content"]


def work_history(db, uid, item):
    """Return only installation-local work identifiers, never old code or grants.

    A previously installed market edition can supply a draft even when that
    edition can no longer be launched. URL references include the login mode.
    """
    row = db.execute("""SELECT i.work_key, ARRAY(
            SELECT h.version FROM galpi_plugin_history h
            JOIN galpi_plugin_versions prior ON prior.plugin=h.plugin AND prior.version=h.version
            WHERE h.account=i.account AND h.plugin=i.plugin AND h.version<>i.version
              AND CASE WHEN v.kind='url' THEN prior.kind='url' AND prior.address=v.address
                       AND prior.content=v.content ELSE prior.kind IN ('html','zip') END
            ORDER BY h.version DESC)
        FROM galpi_plugin_installs i JOIN galpi_plugin_versions v
          ON v.plugin=i.plugin AND v.version=i.version
        WHERE i.account=? AND i.plugin=? AND i.version=? AND replace(i.grant_key,'market.','')=?""",
        (uid, item["id"], item["version"], item["_grant"])).fetchone()
    if not row:
        raise HTTPException(403, _UNAVAILABLE)
    return row


def _install(db, uid, key, version, requested, *, market=False):
    # A server-only marker keeps existing market pins through an approved
    # update. A newer release seen only through direct sharing never gets it.
    prefix = "market." if market else ""
    db.execute("""INSERT INTO galpi_plugin_installs(account,plugin,version,permissions,grant_key)
        VALUES(?,?,?,?,?||gen_random_uuid()::text) ON CONFLICT (account,plugin) DO UPDATE
        SET version=excluded.version,permissions=excluded.permissions,grant_key=excluded.grant_key""",
        (uid,key,version,requested,prefix))
    db.execute("""INSERT INTO galpi_plugin_history(account,plugin,version)
        VALUES(?,?,?) ON CONFLICT DO NOTHING""", (uid,key,version))


def _confirm(row, requested, data):
    if not set(requested).issubset(row["permissions"]) and data.get("confirm") is not True:
        raise HTTPException(409, "추가되는 권한을 확인하고 동의하세요.")


def _latest(row, data):
    if type(data.get("latest")) is not int or data["latest"] != row["latest"]:
        raise HTTPException(409, _CHANGED)


def _release(db, uid, orgs, meta, content, previous=None):
    name = _text(meta.get("name"), 60)
    description = _text(meta.get("description", ""), 500, multiline=True)
    short = _text(meta.get("short", previous["short"] if previous is not None else ""), 30)
    notes = _text(meta.get("notes", ""), 500, multiline=True)
    kind = meta.get("kind")
    requested = permissions(meta.get("permissions", []))
    if not name or kind not in ("html", "zip", "url") or not content:
        raise HTTPException(400, "이름과 등록할 앱을 확인하세요.")
    if previous is None:
        key, version = secrets.token_hex(16), 1
        db.execute("INSERT INTO galpi_plugins(id,owner,latest) VALUES(?,?,?)", (key,uid,version))
    else:
        _confirm(previous, requested, meta)
        key = previous["id"]
        version = db.execute("SELECT max(version)+1 FROM galpi_plugin_versions WHERE plugin=?", (key,)).fetchone()[0]
        db.execute("UPDATE galpi_plugins SET latest=? WHERE id=?", (version,key))
    db.execute("""INSERT INTO galpi_plugin_versions
        (plugin,version,name,description,kind,permissions,address,content,created,notes,short)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
        (key,version,name,description,kind,requested,url_reference(content)[0] if kind == "url" else "",content,now(),notes,short))
    _install(db, uid, key, version, requested)
    return authorize(db, uid, orgs, key, version)


def create(db, uid, orgs, meta, content):
    _ready(db)
    db.execute("BEGIN IMMEDIATE")
    return _release(db, uid, orgs, meta, content)


def publish(db, uid, orgs, meta, content):
    _ready(db)
    db.execute("BEGIN IMMEDIATE")
    row = _current(db, uid, orgs, meta.get("id"), meta.get("version"), history=False)
    if row["owner"] != uid:
        raise HTTPException(403, _UNAVAILABLE)
    _latest(row, meta)
    return _release(db, uid, orgs, meta, content, previous=row)


def _select(db, uid, orgs, row, data, allow_url):
    _latest(row, data)
    restore = data["action"] == "restore"
    if not row["installed"] or (restore and row["owner"] != uid):
        raise HTTPException(403, _UNAVAILABLE)
    target = data.get("target")
    if type(target) is not int or target == row["latest" if restore else "version"]:
        raise HTTPException(400, "다른 버전을 선택하세요.")
    release = next((r for r in row["versions"] if r["version"] == target), None)
    if not release or (allow_url and not allow_url(uid, release["address"])):
        raise HTTPException(403, _UNAVAILABLE)
    if release["blocked"]:
        raise Blocked()
    requested = permissions(data.get("permissions"))
    if requested != release["permissions"]:
        raise HTTPException(409, _CHANGED)
    _confirm(row, requested, data)
    if restore:
        # A rollback is a new publication, leaving every previous package and
        # recipient's pin intact. Never accept replacement bytes from the caller.
        content, = db.execute("SELECT content FROM galpi_plugin_versions WHERE plugin=? AND version=?",
                              (row["id"],target)).fetchone()
        meta = dict(release, notes=f"v{target}에서 복원", confirm=data.get("confirm"))
        _release(db, uid, orgs, meta, content, previous=row)
    else:
        _install(db, uid, row["id"], target, requested, market=target == row["publication"])


def add_offered(db, uid, orgs, data, allow_url):
    """Install just the reviewed edition inside the caller's write transaction."""
    key, version = data.get("id"), data.get("version")
    row = preview(db, uid, orgs, key, version)
    if "latest" in data:
        _latest(row, data)
    if allow_url and not allow_url(uid, row["address"]):
        raise HTTPException(403, _UNAVAILABLE)
    if row["grant_key"]:
        raise HTTPException(409, _CHANGED)
    if permissions(data.get("permissions", [])) != row["permissions"]:
        raise HTTPException(409, "추가할 플러그인의 권한을 다시 확인하세요.")
    # Retire an inaccessible stale pin (e.g. after a change of institution)
    # without reconnecting its data or history to this new installation.
    db.execute("DELETE FROM galpi_plugin_installs WHERE account=? AND plugin=?", (uid, key))
    _install(db, uid, key, version, row["permissions"], market=version == row["publication"])


def change(db, uid, orgs, data, *, allow_url=None):
    action = data.get("action")
    if action == "people":
        return dict(accounts=_people(db, uid, data.get("query", ""), orgs))
    if action == "list":
        return catalog(db, uid, orgs, allow_url=allow_url)
    _ready(db)
    db.execute("BEGIN IMMEDIATE")
    if action == "add":
        add_offered(db, uid, orgs, data, allow_url)
        return catalog(db, uid, orgs, allow_url=allow_url)
    key, version = data.get("id"), data.get("version")
    row = _current(db, uid, orgs, key, version)
    if "latest" in data:
        _latest(row, data)
    if action in ("switch", "restore"):
        _select(db, uid, orgs, row, data, allow_url)
    elif action == "remove":
        db.execute("DELETE FROM galpi_plugin_installs WHERE account=? AND plugin=?", (uid,key))
    elif row["owner"] != uid:
        raise HTTPException(403, _UNAVAILABLE)
    elif action == "share":
        users = _recipients(db, uid, _targets(data.get("users")))
        groups = _targets(data.get("orgs"))
        config = market_access.policy(db)
        if any(not market_access.permits(config, orgs, uid, group, "plugin")
               for group in [*groups, *(orgs.get(u, "") for u in users)]):
            raise HTTPException(403, "직접 공유 정책을 확인하세요. 마켓에서 게시를 신청할 수 있습니다.")
        if not set(groups) <= set(orgs.values()):
            raise HTTPException(400, "공유할 조직을 다시 확인하세요.")
        if (any(v["blocked"] and v["version"] == row["latest"] for v in row["versions"])
                and (set(users) - set(row["recipients"]) or set(groups) - set(row["organizations"]))):
            raise HTTPException(403, "최신 버전이 긴급 차단되어 직접 공유 대상을 늘릴 수 없습니다.")
        db.execute("UPDATE galpi_plugins SET recipients=?,organizations=? WHERE id=?", (users,groups,key))
        revoke_market(db, key, orgs)
    elif action == "delete":
        if tool_market_store.ready(db):
            tool_market_store.remove_source(db, "plugin", key)
        db.execute("DELETE FROM galpi_plugins WHERE id=?", (key,))
    else:
        raise HTTPException(400, "지원하지 않는 플러그인 요청입니다.")
    return catalog(db, uid, orgs, allow_url=allow_url)


def data(db, uid, orgs, plugin, version, method, args):
    """Keep approval, quota accounting and the operation under one write lock."""
    db.execute("BEGIN IMMEDIATE")
    row = _installed(db, uid, orgs, plugin, version)
    if "storage" not in row["permissions"]:
        raise HTTPException(403, "개인 저장소 권한이 없습니다.")
    if method not in ("storage.get", "storage.set", "storage.delete") or not isinstance(args, dict):
        raise HTTPException(400, "저장소 요청을 확인하세요.")
    fields = {"key", "value"} if method == "storage.set" else {"key"}
    key = args.get("key")
    if (args.keys() != fields or not isinstance(key, str) or not 1 <= len(key) <= 128
            or key.strip() != key or not key.isprintable()):
        raise HTTPException(400, "저장소 항목 이름과 입력값을 확인하세요.")
    target = (uid, plugin, row["data_key"], key)
    if method == "storage.get":
        saved = db.execute("SELECT payload FROM galpi_plugin_data WHERE account=? AND plugin=? AND data_key=? AND name=?",
                           target).fetchone()
        return json.loads(saved[0]) if saved else None
    if method == "storage.delete":
        return bool(db.execute("DELETE FROM galpi_plugin_data WHERE account=? AND plugin=? AND data_key=? AND name=?",
                               target).rowcount)
    try:
        payload = json.dumps(args["value"], ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        size = len(payload.encode())
    except (TypeError, ValueError, RecursionError):
        raise HTTPException(400, "올바른 JSON 값을 입력하세요.") from None
    from .plugin_privacy import guard
    guard([key, args["value"]])
    if size > VALUE_LIMIT:
        raise HTTPException(413, "항목 하나에는 64 KiB까지 저장할 수 있습니다.")
    used = db.execute("""SELECT coalesce(sum(octet_length(name)+octet_length(payload)),0)
        FROM galpi_plugin_data WHERE account=? AND plugin=? AND data_key=? AND name<>?""", target).fetchone()[0]
    if used + len(key.encode()) + size > STORAGE_LIMIT:
        raise HTTPException(413, "이 플러그인의 개인 저장 공간 512 KiB를 초과했습니다.")
    db.execute("""INSERT INTO galpi_plugin_data(account,plugin,data_key,name,app_name,updated,payload)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT (account,plugin,data_key,name) DO UPDATE
        SET app_name=excluded.app_name,payload=excluded.payload,
            updated=greatest(galpi_plugin_data.updated+1,excluded.updated)""",
        (*target, row["name"], time_ns() // 1000, payload))
    return True


def _datasets(db, uid, orgs, allow_url, plugin=None):
    # Access to one's own values does not depend on the original author's
    # account or sharing policy. Those checks still apply to reconnecting.
    active = {row["id"]: row for row in _visible(db, uid, orgs, plugin, history=False)
              if row["installed"] and not row["blocked"] and "storage" in row["permissions"]
              and (not allow_url or allow_url(uid, row["address"]))}
    rows = db.execute("""SELECT plugin,data_key,(array_agg(app_name ORDER BY updated DESC,name))[1],
        max(updated),count(*),sum(octet_length(name)+octet_length(payload)),
        encode(sha256(convert_to(json_agg(json_build_array(name,updated) ORDER BY name)::text,'UTF8')),'hex')
        FROM galpi_plugin_data WHERE account=? AND plugin=coalesce(?,plugin)
        GROUP BY plugin,data_key ORDER BY max(updated) DESC,plugin,data_key""", (uid,plugin))
    items = []
    for key, dataset, name, stamp, count, size, revision in rows:
        app = active.get(key)
        connected = app is not None and app["data_key"] == dataset
        # Confirmations must also expire on reinstall or a change of consent.
        grant = app["grant_key"] if app is not None else ""
        revision = digest(f"{dataset}:{revision}:{grant}".encode())
        item = dict(id=key, dataset=dataset, name=name, updated=stamp // 1000000,
                    count=count, bytes=size, revision=revision, connected=connected,
                    canRestore=app is not None and not connected)
        if app is not None:
            item.update(app=app["name"], version=app["version"])
        items.append(item)
    return items


def personal(db, uid, orgs, data, *, allow_url=None):
    """Account controls only. A plugin run can never select its own dataset."""
    _ready(db)
    method = data.get("method")
    fields = {"action", "method"}
    if method == "list" and data.keys() <= fields:
        return dict(items=_datasets(db, uid, orgs, allow_url))
    fields.update(("id", "dataset"))
    if method in ("restore", "delete"):
        fields.update(("confirm", "revision", "version" if method == "restore" else "key"))
    plugin, dataset = data.get("id"), data.get("dataset")
    if (method not in ("read", "restore", "delete") or data.keys() - fields
            or not isinstance(plugin, str) or not re.fullmatch("[0-9a-f]{32}", plugin)
            or not isinstance(dataset, str) or not re.fullmatch("[0-9a-f-]{36}", dataset)):
        raise HTTPException(400, "개인 저장 데이터 요청을 확인하세요.")
    db.execute("BEGIN IMMEDIATE")
    item = next((i for i in _datasets(db, uid, orgs, allow_url, plugin) if i["dataset"] == dataset), None)
    if item is None:
        raise HTTPException(404, "저장 데이터를 찾을 수 없습니다.")
    target = (uid, plugin, dataset)
    if method == "read":
        rows = db.execute("""SELECT name,payload,updated FROM galpi_plugin_data
            WHERE account=? AND plugin=? AND data_key=? ORDER BY name""", target)
        return dict(item, entries=[dict(key=k, value=json.loads(v), updated=t // 1000000) for k,v,t in rows])
    if data.get("confirm") is not True:
        raise HTTPException(400, "개인 저장 데이터 변경을 확인하세요.")
    if data.get("revision") != item["revision"]:
        raise HTTPException(409, "저장 데이터가 변경됐습니다. 다시 확인하세요.")
    if method == "restore":
        if not item["canRestore"]:
            raise HTTPException(403, "개인 저장소 권한이 있는 플러그인에만 다시 연결할 수 있습니다.")
        if type(data.get("version")) is not int or data["version"] != item["version"]:
            raise HTTPException(409, _CHANGED)
        # Switch without merging or overwriting another set, even on key collisions.
        db.execute("""UPDATE galpi_plugin_installs SET data_key=?,work_key=gen_random_uuid()::text,grant_key=
            (CASE WHEN grant_key LIKE 'market.%' THEN 'market.' ELSE '' END)||gen_random_uuid()::text
            WHERE account=? AND plugin=?""", (dataset,uid,plugin))
    else:
        sql = "DELETE FROM galpi_plugin_data WHERE account=? AND plugin=? AND data_key=?"
        if "key" in data:
            key = data["key"]
            if not isinstance(key, str) or not 1 <= len(key) <= 128 or not key.isprintable():
                raise HTTPException(400, "삭제할 항목을 확인하세요.")
            if not db.execute(sql+" AND name=?", (*target,key)).rowcount:
                raise HTTPException(404, "저장 항목을 찾을 수 없습니다.")
        else:
            db.execute(sql, target)
        # A running app must not save the deleted values back in the background.
        db.execute("""UPDATE galpi_plugin_installs SET work_key=gen_random_uuid()::text,grant_key=
            (CASE WHEN grant_key LIKE 'market.%' THEN 'market.' ELSE '' END)||gen_random_uuid()::text
            WHERE account=? AND plugin=? AND data_key=?""", target)
    return dict(items=_datasets(db, uid, orgs, allow_url))
