"""Named groups of tool references. Membership never grants access or consent."""
from secrets import token_hex

from starlette.exceptions import HTTPException

from . import native_plugins, plugin_store, tool_market_store
from .backend.store import dump
from .connectors import Problem


def _available(items):
    return {(i["kind"], i["id"]) for i in items if i["kind"] != "bundle" and i["available"]}


def edition(db, uid, key, version):
    # Capture only author-controlled public fields. Never persist the viewer's
    # resolved catalog, installation state, audience or a client-supplied copy.
    row = db.execute("""SELECT name,description,members,questions FROM galpi_market_bundles
        WHERE id=? AND owner=? AND version::text=?""", (key, uid, version)).fetchone()
    if not row:
        raise Problem("묶음 버전을 다시 확인하세요.", 409)
    return {field: row[field] for field in ("name", "description", "members", "questions")}


def catalog(db, uid, org, items, *, key=""):
    # Resolve in the viewer's own catalog, after organization, model, network
    # and publication checks. Never return the identity of an unavailable tool.
    allowed = _available(items)
    rows = db.execute("""WITH audience AS (
        SELECT b.*,a.display_name,(:uid=ANY(b.recipients) OR :org=ANY(b.organizations)) AS shared
        FROM galpi_market_bundles b JOIN galpi_accounts a ON a.workspace=b.owner
        WHERE (:key='' OR b.id=:key) AND a.first_login IS NOT NULL AND NOT EXISTS (SELECT 1 FROM settings
            WHERE value='1' AND name='work.suspended.'||b.owner))
        SELECT b.*,m.bundle_edition,m.version AS published_version
        FROM audience b LEFT JOIN galpi_market m ON m.kind='bundle' AND m.source=b.id
            AND m.owner=b.owner AND m.status='public' AND (m.scope='all' OR (m.scope='org' AND m.org=:org))
        WHERE b.owner=:uid OR b.shared OR m.bundle_edition IS NOT NULL
        ORDER BY CASE WHEN b.owner=:uid OR b.shared THEN b.name ELSE m.bundle_edition->>'name' END,b.id""",
        dict(uid=uid, org=org, key=key))
    bundles = []
    recipients = set()
    for row in rows:
        own = row["owner"] == uid
        # Explicit direct shares follow the author. A marketplace user only
        # ever gets the approved snapshot, even when it has since been edited.
        latest = own or row["shared"]
        content = row if latest else row["bundle_edition"]
        refs = (native_plugins.reference(ref["kind"], ref["id"]) for ref in content["members"])
        members = [dict(kind=kind, id=source) if (kind, source) in allowed else None for kind, source in refs]
        entry = dict(key=row["id"], name=content["name"], description=content["description"],
                     questions=content["questions"], author=row["display_name"] or "사용자",
                     version=row["version"] if latest else row["published_version"], owned=own,
                     direct=row["shared"] and not own, members=members,
                     permissions=["각 도구의 이용 권한·설치·인증은 별도로 확인합니다."],
                     conditions=["묶음에는 개인 작업과 저장값이 포함되지 않습니다."])
        if own and not key:
            recipients.update(row["recipients"])
            entry.update(shareUsers=[plugin_store._person(uid, user) for user in row["recipients"]],
                         shareOrgs=row["organizations"], shareRevision=row["share_revision"])
        bundles.append(entry)
    labels = {}
    if recipients:
        for account, name in db.execute("""SELECT workspace,display_name FROM galpi_accounts
                WHERE workspace=ANY(?::text[])""", (sorted(recipients),)):
            labels[plugin_store._person(uid, account)] = name or "사용자"
    return bundles, labels


def shortcuts(db, uid, org, items, key):
    """Resolve only the current viewer's buttons. Never return a grant or a payload."""
    if not isinstance(key, str) or not key or len(key) > 64 or not key.isalnum():
        raise Problem("묶음을 다시 선택하세요.")
    bundles, _ = catalog(db, uid, org, items, key=key)
    if not bundles:
        raise Problem("이 묶음을 더 이상 사용할 수 없습니다.", 403)
    bundle, = bundles
    lookup = {(it["kind"], it["id"]): it for it in items}
    tools = []
    for ref in bundle["members"]:
        if not ref:
            continue
        tool = lookup[ref["kind"], ref["id"]]
        if tool.get("removed"):
            continue
        tools.append({k: tool[k] for k in ("id", "kind", "name", "version", "installed",
                                          "requiresLogin", "builtin", "operation") if k in tool})
    return dict(name=bundle["name"], version=str(bundle["version"]), tools=tools,
                unavailable=len(bundle["members"])-len(tools))


def _contents(data, items, previous=None):
    try:
        name = plugin_store._text(data.get("name", ""), 80)
        description = plugin_store._text(data.get("description", ""), 2000, multiline=True)
    except HTTPException:
        raise Problem("묶음 이름은 80자, 사용 설명은 2,000자 이내로 입력하세요.") from None
    if not name or not description:
        raise Problem("묶음 이름과 사용 설명을 입력하세요.")
    questions = data.get("questions", previous["questions"] if previous else [])
    if not isinstance(questions, list) or len(questions) > 5:
        raise Problem("예시 질문은 5개까지 입력하세요.")
    try:
        questions = [plugin_store._text(question, 300, multiline=True) for question in questions]
    except HTTPException:
        raise Problem("예시 질문은 한 개당 300자 이내로 입력하세요.") from None
    if not all(questions):
        raise Problem("빈 예시 질문을 삭제하거나 내용을 입력하세요.")
    members = data.get("members")
    if not isinstance(members, list) or not 1 <= len(members) <= 100:
        raise Problem("묶음에 넣을 도구를 1~100개 선택하세요.")
    allowed = _available(items)
    seen = set()
    for ref in members:
        if (not isinstance(ref, dict) or set(ref) != {"kind", "id"}
                or ref["kind"] not in ("skill", "plugin", "connector") or not isinstance(ref["id"], str)):
            raise Problem("스킬·플러그인·커넥터만 묶을 수 있습니다.")
        key = (ref["kind"], ref["id"])
        if key not in allowed:
            raise Problem("이용할 수 없는 도구가 있습니다. 목록을 다시 확인하세요.", 403)
        if key in seen:
            raise Problem("같은 도구를 중복해서 담을 수 없습니다.")
        seen.add(key)
    return name, description, dump(members), questions


def _share(db, uid, orgs, data, item):
    if type(data.get("shareRevision")) is not int or data["shareRevision"] != item["shareRevision"]:
        raise Problem("공유 대상이 변경됐습니다. 다시 열어 확인하세요.", 409)
    try:
        groups = plugin_store._targets(data.get("orgs"))
        users = plugin_store._recipients(db, uid, plugin_store._targets(data.get("users")))
    except HTTPException as exc:
        raise Problem(exc.detail, exc.status_code) from None
    if not set(groups) <= set(orgs):
        raise Problem("공유할 조직을 다시 선택하세요.")
    db.execute("""UPDATE galpi_market_bundles SET recipients=?,organizations=?,share_revision=share_revision+1
        WHERE id=? AND owner=?""", (users, groups, item["id"], uid))


def change(db, uid, payload, data, item):
    action = data["action"]
    if action == "market.bundle.create":
        key = token_hex(16)
        db.execute("""INSERT INTO galpi_market_bundles(id,owner,name,description,members,questions)
            VALUES(?,?,?,?,?::jsonb,?)""", (key, uid, *_contents(data, payload["items"])))
        return key
    if not item or item["kind"] != "bundle" or not item["owned"]:
        raise Problem("제작자만 묶음을 관리할 수 있습니다.", 403)
    key = item["id"]
    if action == "market.bundle.share":
        _share(db, uid, payload["bundleOrgs"], data, item)
    elif action == "market.bundle.update":
        db.execute("""UPDATE galpi_market_bundles SET name=?,description=?,members=?::jsonb,
            questions=?,version=version+1 WHERE id=? AND owner=?""", (*_contents(data, payload["items"], item), key, uid))
    elif action == "market.bundle.delete":
        if data.get("confirm") is not True:
            raise Problem("묶음 삭제를 확인하세요.")
        tool_market_store.remove_source(db, "bundle", key)
        db.execute("DELETE FROM galpi_market_bundles WHERE id=? AND owner=?", (key, uid))
    else:
        raise Problem("지원하지 않는 요청입니다.")
