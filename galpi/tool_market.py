"""Permission-filtered cross-tool discovery. Never part of a model request."""
from . import shared, writing, plugin_store, tool_market_store as store
from .backend.store import now
from .connectors import Problem, _all
from .plugins import _Directory
from .writing import personal

FIELDS = ["보고서·문서작성", "법령·제도", "예산·회계", "인사·복무", "회의·일정", "민원·상담", "데이터 분석", "업무 자동화", "기타"]
ROLES = {"knowledge": "지식 자료", "example": "모범 사례", "template": "출력 서식"}
STALE = "판본이나 게시 상태가 변경되었습니다. 다시 열어 확인하세요."


def _field(name, tags):
    for field in FIELDS[:-1]:
        if any(word in name or word in tags for word in field.split("·")):
            return field
    return "기타"


def _entry(kind, key, version, name, description, author, **values) -> dict:
    item = dict(kind=kind, id=key, version=str(version), name=name, description=description, author=author,
                direct=False, owned=False, installed=False, published=False, available=True, permissions=[],
                conditions=[], materials=[], tags=[], example="", scope="all", status="private", revision=0,
                created=0, uses=0, users=0, popularity=0, recommended=False, pinned=False)
    item.update(values)
    item["field"] = _field(name, item["tags"])
    return item


def _permitted(row, org):
    return row["status"] == "public" and (row["scope"] == "all" or row["org"] == org)


def _decorate(item, row, org, *, admin=False):
    if not row or not (admin or item["owned"] or _permitted(row, org)):
        return item
    current = item["version"] == row["version"]
    if not current and not (admin or item["owned"] or item.get("marketVersion") == row["version"]):
        return item
    item.update(status=row["status"] if current or item.get("marketVersion") == row["version"] else "outdated",
                scope=row["scope"], revision=row["revision"], created=row["created"], field=row["field"],
                example=row["example"], tags=row["tags"], org=row["org"])
    item["published"] = item["status"] == "public"
    return item


def _connector(registry, c):
    auth = "서버에 등록된 인증 사용" if c["auth"] != "none" else "별도 인증 없음"
    mode = "MCP" if c["kind"] in ("learn", "mcp") else "API"
    enabled = bool(c["enabled"] and registry.configuration.permitted(c))
    return _entry("connector", c["id"], c["revision"], c["name"], c["description"], "기관 관리자",
                  available=enabled, permissions=[mode + " 자료 조회", auth],
                  conditions=["허용된 계정·조직과 모델에서만 조회", "자료를 고른 뒤 전송할 때 대화에 첨부"],
                  example="조회 조건을 입력하고 원문과 출처를 확인하세요.")


def _skill_material(a):
    return a["name"] + " · " + ROLES[a["role"]]


def _skills(db, owner, uid, rows, allowed):
    for skill in writing.catalog():
        if skill.get("styleTitle") or skill.get("operation") == "compile-hwpx":
            yield _entry("skill", skill["key"], skill["sha256"], skill["title"], skill["description"],
                         "갈피", builtin=True, installed=True, conditions=["기본 제공 스킬"],
                         example=skill["inputs"], permissions=["사용자가 선택한 자료"])
    names = db.execute("SELECT display_name FROM galpi_accounts WHERE workspace=?", (uid,)).fetchone()
    visible = list(personal._visible(db, owner, discovery=True))
    # One metadata query for all visible skills, never original content, chat or evidence.
    assets: dict[str, list] = {}
    if any(s["attached"] for s in visible):
        for a in db.execute("""SELECT skill,id,role,name,published FROM galpi_skill_assets
                WHERE skill=ANY(?::text[]) ORDER BY skill,position""", ([s["key"] for s in visible if s["attached"]],)):
            assets.setdefault(a["skill"], []).append(a)
    for s in visible:
        key = s["key"]
        row = rows.get(("skill", key))
        own = s["owned"]
        selected = row["assets"] if row and row["version"] == s["sha256"] else []
        materials = [_skill_material(a) for a in assets.get(key, [])
                     if (a["id"] in selected if own else
                         ((s.get("direct") and a["published"]) or a["id"] in s.get("_marketAssets", [])))]
        item = _entry("skill", key, s["sha256"], s["title"], s["description"],
                      (names[0] or "사용자") if own else s["author"], installed=own or s["added"], owned=own,
                      direct=s.get("direct", False), available=s["available"], tags=s["tags"], materials=materials,
                      example=s["outputType"] or s["description"] or "업무 요청을 입력하고 대화에 적용하세요.",
                      conditions=["대화에 적용하면 지침과 허용한 자료만 사용합니다."],
                      permissions=["작성 지침", *(["공유 자료의 관련 구간"] if materials else [])])
        if own:
            item["assetChoices"] = [dict(id=a["id"], name=_skill_material(a), selected=a["id"] in selected)
                                    for a in assets.get(key, [])]
        if conn := s.get("connection"):
            item["conditions"].append(("필수" if conn["required"] else "선택") + " 자료원 · " + conn["purpose"])
            if conn["id"] not in allowed:
                item["conditions"].append("현재 계정이나 모델에서 연결 자료원을 사용할 수 없습니다.")
                if conn["required"]:
                    item["available"] = False
        yield item


def _plugins(registry, db, uid):
    directory = _Directory(registry.site.plugins, db)
    apps = plugin_store.catalog(db, uid, registry.organizations, allow_url=directory.allowed)
    for app in apps["items"]:
        if not directory.allowed(uid, app.get("url")) and not app["owned"]:
            continue
        mode = app["kind"]
        included = {"zip": "ZIP 안의 앱과 모든 리소스", "html": "HTML 전체", "url": "등록한 내부 서비스 주소"}
        conditions = ["격리된 화면에서 실행", "개인 저장값과 실행 내역은 공유되지 않습니다."]
        if mode == "url":
            conditions.append("내부 서비스 접근 권한과 필요한 경우 본인 로그인이 필요합니다.")
            conditions.append(app["url"])
        yield _entry("plugin", app["id"], app["version"], app["name"], app["description"], app["author"],
                     available=directory.allowed(uid, app.get("url")), installed=app["installed"], owned=app["owned"],
                     direct=app["direct"], permissions=app["permissions"], materials=[included[mode]],
                     marketVersion=str(app.get("marketVersion", "")), latest=str(app["latest"]),
                     workKey=app.get("workKey"), conditions=conditions,
                     example="미리보기 후 내 도구에 추가하고 @" + app["name"] + "으로 실행하세요.")


def _records(db):
    if not store.ready(db):
        raise Problem("업무도구 마켓 DB 업그레이드가 필요합니다.", 503)
    return {(r["kind"], r["source"]): r for r in db.execute("SELECT * FROM galpi_market")}


def _catalog(registry, db, uid, model):
    rows = _records(db)
    org = registry.organizations.get(uid, "")
    owner = shared.principal(uid, model, registry.site.models.allowed)
    owner.organization = org
    items = []
    allowed = set()
    for c in _all(db):
        if not registry.allowed(c, uid, model) or registry.network.offline(c["endpoint"]):
            continue
        allowed.add(c["id"])
        row = rows.get(("connector", c["id"]))
        if row and _permitted(row, org) and row["version"] == str(c["revision"]):
            items.append(_decorate(_connector(registry, c), row, org))
    for item in (*_skills(db, owner, uid, rows, allowed), *_plugins(registry, db, uid)):
        row = rows.get((item["kind"], item["id"]))
        items.append(_decorate(item, row, org))
    return dict(items=items, fields=FIELDS, org=org, admin=registry.site.ops.admin(uid), approval=False)


def _target(payload, data):
    item = next((i for i in payload["items"] if i["id"] == data.get("id") and i["kind"] == data.get("kind")), None)
    if not item:
        raise Problem("이 도구에 접근할 수 없습니다.", 403)
    if (type(data.get("revision")) is not int or data["revision"] != item["revision"]
            or data.get("version") != item["version"]):
        raise Problem(STALE, 409)
    return item


def _strings(values, maximum, length):
    if not isinstance(values, list) or len(values) > maximum or any(
            not isinstance(v, str) or not v.strip() or len(v) > length or "\x00" in v for v in values):
        raise Problem("항목 수와 길이를 확인하세요.")
    return list(dict.fromkeys(v.strip() for v in values))


def _publish(registry, db, uid, data, item, *, admin=False):
    scope = data.get("scope")
    org = (data.get("org") if admin else registry.organizations.get(uid)) if scope == "org" else ""
    field = data.get("field")
    example = data.get("example", "")
    assets = _strings(data.get("assets", []), 16, 64)
    tags = _strings(data.get("tags", []), 8, 24)
    if (not item["available"] or scope not in ("all", "org") or field not in FIELDS
            or (scope == "org" and (not org or org not in registry.organizations.values()))
            or data.get("confirm") is not True or not isinstance(example, str) or len(example) > 300
            or not example.strip() or "\x00" in example or not set(assets) <= {x["id"] for x in item.get("assetChoices", [])}):
        raise Problem("공개할 판본, 포함 자료와 게시 범위를 확인하세요.")
    kind, key = item["kind"], item["id"]
    db.execute("""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,field,tags,
        example,assets,created) VALUES(?,?,?,?,1,?,?,?,?,?,?,?,?)
        ON CONFLICT(kind,source) DO UPDATE SET version=excluded.version,owner=excluded.owner,
        revision=galpi_market.revision+1,status=excluded.status,scope=excluded.scope,org=excluded.org,
        field=excluded.field,tags=excluded.tags,example=excluded.example,assets=excluded.assets,
        created=excluded.created,recommended=false""",
        (kind, key, uid, item["version"], "public", scope, org, field, tags, example.strip(), assets, now()))
    if kind == "plugin":
        plugin_store.revoke_market(db, key, registry.organizations)


def _stop(registry, db, item):
    if not item["revision"] or item["status"] == "stopped":
        raise Problem(STALE, 409)
    db.execute("""UPDATE galpi_market SET status='stopped',revision=revision+1,recommended=false
        WHERE kind=? AND source=?""", (item["kind"], item["id"]))
    if item["kind"] == "plugin":
        plugin_store.revoke_market(db, item["id"], registry.organizations)


def user(registry, db, uid, model, data):
    payload = _catalog(registry, db, uid, model)
    action = data["action"]
    if action == "market.list":
        return payload
    item = _target(payload, data)
    if not item["owned"] or item["kind"] == "connector":
        raise Problem("제작자만 게시할 수 있습니다.", 403)
    if action == "market.publish":
        _publish(registry, db, uid, data, item)
    elif action == "market.stop":
        _stop(registry, db, item)
    else:
        raise Problem("지원하지 않는 요청입니다.")
    return _catalog(registry, db, uid, model)


def _dashboard(registry, db):
    rows = _records(db)
    items = [_decorate(_connector(registry, c), rows.get(("connector", c["id"])), "", admin=True)
             for c in _all(db) if not c.get("_retired")]
    return dict(items=items, fields=FIELDS, orgs=registry.options(db)["orgs"], approval=False, reports=[])


def admin(registry, db, uid, data):
    payload = _dashboard(registry, db)
    action = data["action"]
    if action == "market.list":
        return payload
    item = _target(payload, data)
    if action == "market.publish" and item["kind"] == "connector":
        _publish(registry, db, uid, data, item, admin=True)
    elif action == "market.stop":
        _stop(registry, db, item)
    else:
        raise Problem("지원하지 않는 요청입니다.")
    return _dashboard(registry, db)
