"""Permission-filtered cross-tool discovery. Never part of a model request."""
from . import shared, plugin_store, tool_bundles, tool_market_store as store, market_review as review
from secrets import token_hex
from time import time_ns
from starlette.exceptions import HTTPException
from .backend.store import dump, now
from .connectors import Problem, _all
from .plugins import _Directory
from .writing import directory, personal, preferences, market_editions as skill_versions
from . import market_inbox, market_access as access

FIELDS = ["보고서·문서작성", "법령·제도", "예산·회계", "인사·복무", "회의·일정", "민원·상담", "데이터 분석", "업무 자동화", "기타"]
ROLES = {"knowledge": "지식 자료", "example": "모범 사례", "template": "출력 서식"}
STALE = "판본이나 게시 상태가 변경되었습니다. 다시 열어 확인하세요."

FIELD_WORDS = [(word, field) for field in FIELDS[:-1] for word in field.split("·")]


def _field(name, tags):
    for word, field in FIELD_WORDS:
        if word in name or word in tags:
            return field
    return "기타"


def _entry(kind, key, version, name, description, author, **values) -> dict:
    item = dict(kind=kind, id=key, version=str(version), name=name, description=description, author=author,
                direct=False, owned=False, installed=False, published=False, available=True, permissions=[],
                conditions=[], materials=[], tags=[], example="", scope="all", status="private", revision=0,
                created=0, uses=0, users=0, popularity=0, recommended=False, pinned=False)
    item.update(values)
    if "field" not in item:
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
    status = row["status"]
    if item["kind"] == "bundle" or ((admin or item["owned"]) and item["kind"] in ("plugin","skill")):
        if status == "public":
            item["marketVersion"] = row["version"]
        elif status in ("pending", "rejected"):
            item["reviewVersion"] = row["version"]
        if item["kind"] == "skill" and not row["snapshot"] and status in ("pending","public"):
            status = "outdated"
    elif not current and item.get("marketVersion") != row["version"] and status in ("public", "pending"):
        status = "outdated"
    # Older listings used whole seconds. Break same-second ties on new submissions.
    created = row["created"]
    item.update(status=status,
                scope=row["scope"], revision=row["revision"], created=created / 1000 if created >= 10**12 else created,
                field=row["field"],
                example=row["example"], tags=row["tags"], org=row["org"])
    item["published"] = item["status"] == "public"
    item["recommended"] = item["published"] and row["recommended"]
    if admin or item["owned"]:
        item["feedback"] = row["feedback"]
        item["draftChanged"] = item["version"] != (row["review"] or row)["version"]
    # Only the author and the reviewer see the requested edition. Everyone
    # else gets the live metadata, including its original recommendation.
    if (admin or item["owned"]) and (review := row["review"]):
        item.update(published=True, recommended=row["recommended"],
                    live=dict(version=row["version"], scope=row["scope"], org=row["org"]),
                    reviewVersion=review["version"], status=review["status"],
                    scope=review["scope"], org=review["org"], field=review["field"],
                    tags=review["tags"], example=review["example"])
    return item


def _connector(registry, c):
    auth = "서버에 등록된 인증 사용" if c["auth"] != "none" else "별도 인증 없음"
    if c.get("personal"):
        auth = "본인의 자료원 인증 필요 · 관리자 시험 계정은 사용하지 않음"
    mode = "MCP" if c["kind"] in ("learn", "mcp") else "API"
    enabled = bool(c["enabled"] and registry.configuration.permitted(c))
    return _entry("connector", c["id"], c["revision"], c["name"], c["description"], "기관 관리자",
                  available=enabled, serverAuth=c["auth"] != "none", permissions=[mode + " 자료 조회", auth],
                  conditions=["허용된 계정·조직과 모델에서만 조회", "자료를 고른 뒤 전송할 때 대화에 첨부"],
                  example="조회 조건을 입력하고 원문과 출처를 확인하세요.")


def _skill_material(a):
    return a["name"] + " · " + ROLES[a["role"]]


def _skills(db, owner, uid, rows, allowed, detail=None):
    for skill in directory.registered(db, owner, include_removed=True):
        combine = skill.get("operation") == "compile-hwpx"
        yield _entry("skill", skill["key"], skill["sha256"], skill["title"], skill["description"],
                     "갈피", field=skill["field"], builtin=True, installed=not skill.get("removed"),
                     removed=skill.get("removed", False), automatic=skill.get("automatic"), tags=skill["aliases"],
                     short=skill["short"], operation=skill.get("operation"),
                     conditions=["직접 실행" if combine else "기본 제공 스킬"],
                     example=skill["example"], permissions=["사용자가 선택한 자료"])
    visible = list(personal._visible(db, owner, discovery=True))
    author = "사용자"
    global_share = False
    if any(s["owned"] for s in visible):
        names = db.execute("SELECT display_name FROM galpi_accounts WHERE workspace=?", (uid,)).fetchone()
        author = (names and names[0]) or author
        global_share = store.allow_global_sharing(db)
    # Read metadata in batches. Never look up the author's newer private
    # attachments for the recipient of a different, published edition.
    assets: dict[str, list] = {}
    detailed = visible if detail is None else [s for s in visible if "skill/"+s["key"] == detail]
    current = [s["key"] for s in detailed if s["attached"] and not s.get("_snapshot")]
    snapshots = [s for s in detailed if s["attached"] and s.get("_snapshot")]
    if current:
        for a in db.execute("""SELECT skill,id,role,name,published FROM galpi_skill_assets
                WHERE skill=ANY(?::text[]) ORDER BY skill,position""", (current,)):
            assets.setdefault(a["skill"], []).append(a)
    if snapshots:
        for a in db.execute("""SELECT f.skill,f.id,f.role,f.name FROM galpi_market_skill_assets f
                JOIN unnest(?::text[],?::text[]) AS v(skill,version) USING(skill,version)
                JOIN galpi_market m ON m.kind='skill' AND m.source=f.skill AND m.version=f.version
                    AND m.status='public' AND f.id=ANY(m.assets)
                ORDER BY f.skill,f.position""",
                ([s["key"] for s in snapshots],[s["sha256"] for s in snapshots])):
            assets.setdefault(a["skill"], []).append(a)
    for s in visible:
        key = s["key"]
        row = rows.get(("skill", key))
        own = s["owned"]
        item = _entry("skill", key, s["sha256"], s["title"], s["description"],
                      author if own else s["author"], installed=(own or s["added"]) and not s["removed"],
                      removed=s["removed"], owned=own,
                      direct=s.get("direct", False), available=s["available"], _offerTime=s.get("_offerTime", 0),
                      updatedEdition=s["updatedEdition"], automatic=s["automatic"], tags=s["tags"],
                      example=s["outputType"] or s["description"] or "업무 요청을 입력하고 대화에 적용하세요.")
        if detail is not None and "skill/"+key != detail:
            # Keep availability accurate, but only resolve materials for the opened edition.
            conn = s.get("connection")
            if conn and conn["required"] and conn["id"] not in allowed:
                item["available"] = False
            yield item
            continue
        offer = (row["review"] or row) if row and own else row
        selected = offer["assets"] if offer and offer["version"] == s["sha256"] else []
        materials = [_skill_material(a) for a in assets.get(key, [])
                     if (a["id"] in selected if own else
                         ((s.get("direct") and a["published"]) or a["id"] in s.get("_marketAssets", [])))]
        item.update(materials=materials, conditions=["대화에 적용하면 지침과 허용한 자료만 사용합니다."],
                    permissions=["작성 지침", *(["공유 자료의 관련 구간"] if materials else [])])
        if own:
            item["sharing"] = s["audience"] != "private" and (s["audience"] != "all" or global_share)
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
    apps = plugin_store.catalog(db, uid, registry.organizations, allow_url=directory.allowed, market_only=True)
    for app in apps["items"]:
        if not directory.allowed(uid, app.get("url")) and not app["owned"]:
            continue
        mode = app["kind"]
        included = {"zip": "ZIP 안의 앱과 모든 리소스", "html": "HTML 전체", "url": "등록한 내부 서비스 주소"}
        conditions = ["격리된 화면에서 실행", "개인 저장값과 실행 내역은 공유되지 않습니다."]
        if app.get("blocked"):
            conditions.insert(0, "관리자가 이 판본의 실행을 긴급 차단했습니다. 저장한 작업은 유지됩니다.")
        if mode == "url":
            conditions.append("내부 서비스 접근 권한과 필요한 경우 본인 로그인이 필요합니다.")
            conditions.append(app["url"])
        latest = app["latest"] if any(v["version"] == app["latest"] and not v.get("blocked") for v in app["versions"]) else app["version"]
        service = directory.apps.get(app.get("url"))
        offer_time = next((v["created"] for v in app["versions"] if v["version"] == latest),0)
        yield _entry("plugin", app["id"], app["version"], app["name"], app["description"], app["author"],
                     requiresLogin=bool(service and service.login),
                     blocked=app.get("blocked", False), available=not app.get("blocked") and directory.allowed(uid, app.get("url")),
                     installed=app["installed"], owned=app["owned"],
                     direct=app["direct"], permissions=app["permissions"], materials=[included[mode]],
                     sharing=bool(app.get("users") or app.get("orgs")), _offerTime=offer_time,
                     marketVersion=str(app.get("marketVersion", "")), latest=str(latest),
                     workKey=app.get("workKey"), workUpdated=app.get("workUpdated"), conditions=conditions,
                     example="미리보기 후 내 도구에 추가하고 @" + app["name"] + "으로 실행하세요.")


def _records(db, uid=None):
    bundles = store.bundles_enabled()
    if not store.ready(db) or not db.execute("""SELECT 1 FROM pg_attribute
            WHERE attrelid='galpi_market'::regclass AND attname='plugin_review'
              AND atttypid='jsonb'::regtype AND NOT attisdropped AND NOT attnotnull
              AND to_regclass('galpi_market_delegates') IS NOT NULL
              AND to_regclass('galpi_market_transfers') IS NOT NULL
              AND to_regclass('galpi_market_custody') IS NOT NULL
              AND to_regclass('galpi_market_pins') IS NOT NULL
              AND to_regclass('galpi_market_events') IS NOT NULL
              AND to_regclass('galpi_market_inbox') IS NOT NULL
              AND to_regclass('galpi_market_update_reads') IS NOT NULL
              AND to_regclass('galpi_market_skill_files') IS NOT NULL
              AND to_regclass('galpi_market_blocks') IS NOT NULL""").fetchone():
        raise Problem("업무도구 마켓 DB 업그레이드가 필요합니다.", 503)
    if bundles and not db.execute("""SELECT 1 WHERE
              (SELECT count(*) FROM pg_attribute WHERE attrelid='galpi_market'::regclass
                  AND attname IN ('bundle_review','bundle_edition')
                  AND atttypid='jsonb'::regtype AND NOT attisdropped AND NOT attnotnull)=2
              AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=to_regclass('galpi_market_bundles')
                          AND attname='questions' AND atttypid='text[]'::regtype AND NOT attisdropped)
              AND EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='galpi_market'::regclass
                          AND conname='galpi_market_tool_kind_check')""").fetchone():
        raise Problem("업무도구 묶음을 사용하려면 마켓 DB 업그레이드가 필요합니다.", 503)
    # With bundles off, the existing three-tool market needs no bundle columns.
    review = "coalesce(plugin_review,skill_review,bundle_review)" if bundles else "coalesce(plugin_review,skill_review)"
    return {(r["kind"], r["source"]): r for r in db.execute(f"""SELECT kind,source,owner,version,
        revision,status,scope,org,field,tags,example,assets,created,recommended,
        CASE WHEN ?=1 OR owner=? THEN feedback ELSE '' END AS feedback,
        EXISTS (SELECT 1 FROM galpi_market_skills s WHERE s.skill=m.source AND s.version=m.version
            AND s.owner=m.owner) AS snapshot,
        CASE WHEN ?=1 OR owner=? THEN {review} END AS review FROM galpi_market
        m WHERE ?=1 OR kind<>'bundle'""", (int(uid is None),uid,int(uid is None),uid,int(bundles)))}


def _visible_tools(registry, db, uid, model, rows, detail=None):
    org = registry.organizations.get(uid, "")
    owner = shared.principal(uid, model, registry.site.models.allowed)
    owner.organizations = registry.organizations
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
    for item in (*_skills(db, owner, uid, rows, allowed, detail), *_plugins(registry, db, uid)):
        row = rows.get((item["kind"], item["id"]))
        items.append(_decorate(item, row, org))
    return items


def _agent_setting(uid, key):
    return "galpi.agent.removed." + key + "." + uid


def _agents(registry, db, uid):
    # Account preferences control discovery only, never job ownership or dispatch.
    if not hasattr(registry.site.work.state, "onedit"):
        return []

    def agent(key, name, description, tags, example, condition):
        removed = db.execute("SELECT 1 FROM settings WHERE name=?", (_agent_setting(uid, key),)).fetchone() is not None
        return _entry("agent", key, 1, name, description, "갈피", builtin=True,
                      installed=not removed, removed=removed, revision=int(removed),
                      field="업무 자동화", tags=tags, example=example, conditions=[condition])

    return [
        agent("collection", "자료 취합",
              "기관별 제출을 요청하고 진행 상황과 종합보고서를 확인합니다.",
              ["기관별 제출", "한글 서식", "자동 집계", "종합보고서"],
              "교육 신청 서식을 선택하고 기관별 신청 인원과 예산을 취합합니다.",
              "기관에 요청을 보내거나 AI로 보고서를 작성할 때는 별도 확인이 필요합니다."),
        agent("weekly-report", "주간업무보고",
              "개인 계획을 작성하고 매주 제출받은 업무를 과·국·실·기관 단위 한글 계획으로 정리합니다.",
              ["주간보고", "정기 취합", "반복 일정", "부서별 제출", "주간업무계획"],
              "매주 목요일까지 각 국의 계획을 받아 공동 업무와 기관장이 결정할 안건을 정리합니다.",
              "매주 새 회차가 준비됩니다. AI 작성 자료와 요청 메일 발송, 마감은 담당자가 직접 확인합니다."),
    ]


def _catalog(registry, db, uid, model, detail=None) -> dict:
    rows = _records(db, uid)
    org = registry.organizations.get(uid, "")
    items = _visible_tools(registry, db, uid, model, rows, detail)
    payload: dict = dict(items=items, fields=FIELDS, org=org, admin=registry.site.ops.admin(uid),
                         marketDuty=access.role(registry, db, uid),
                         toolBundles=store.bundles_enabled())
    if payload["toolBundles"]:
        bundles, accounts = tool_bundles.catalog(db, uid, org, items)
        for bundle in bundles:
            row = rows.get(("bundle", bundle["key"]))
            items.append(_decorate(_entry("bundle", **bundle), row, org))
        payload.update(bundleAccounts=accounts,
                       bundleOrgs=sorted({group for group in registry.organizations.values() if group}))
    items.extend(_agents(registry, db, uid))
    config = access.policy(db)
    payload["reviewRequired"] = [k for k in access.KINDS if access.mode(config, org, k) == "market"]
    return market_inbox.attach(db, uid, store.enrich(db, payload, uid))


def _target(payload, data) -> dict:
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


def _review_column(kind):
    return {"bundle":"bundle_review", "skill":"skill_review"}.get(kind, "plugin_review")


def _queue_update(registry, db, uid, kind, key, review):
    # BEGIN IMMEDIATE serializes requests, moderation, releases and stops.
    # Keep the intersection of approved and requested audiences. A reduction
    # takes effect now and is never undone by rejection or withdrawal.
    live = db.execute("""SELECT scope,org FROM galpi_market m
        WHERE kind=? AND source=? AND owner=? AND status='public'
          AND (kind<>'skill' OR EXISTS (SELECT 1 FROM galpi_market_skills e
            WHERE e.skill=m.source AND e.version=m.version AND e.owner=m.owner))""", (kind, key, uid)).fetchone()
    if not live or (live["scope"] == review["scope"] == "org" and live["org"] != review["org"]):
        return False
    narrow = live["scope"] == "all" and review["scope"] == "org"
    db.execute(f"""UPDATE galpi_market SET {_review_column(kind)}=?::jsonb,
              revision=revision+1,scope=?,org=?,feedback='' WHERE kind=? AND source=?""",
        (dump(review), "org" if narrow else live["scope"], review["org"] if narrow else live["org"], kind, key))
    if narrow and kind == "plugin":
        plugin_store.revoke_market(db, key, registry.organizations)
    return True


def _publish(registry, db, uid, data, item, *, admin=False):
    scope = data.get("scope")
    org = (data.get("org") if admin else registry.organizations.get(uid)) if scope == "org" else ""
    field = data.get("field")
    example = data.get("example", "")
    assets = _strings(data.get("assets", []), personal.MAX_MATERIALS, 64)
    tags = _strings(data.get("tags", []), 8, 24)
    if (not item["available"] or scope not in ("all", "org") or field not in FIELDS
            or (scope == "org" and (not org or org not in registry.organizations.values()))
            or data.get("confirm") is not True or not isinstance(example, str) or len(example) > 300
            or not example.strip() or "\x00" in example or not set(assets) <= {x["id"] for x in item.get("assetChoices", [])}):
        raise Problem("공개할 판본, 포함 자료와 게시 범위를 확인하세요.")
    kind, key = item["kind"], item["id"]
    review.check_public_text(example, *tags)
    approval = not admin and (store.approvals(db)[1 if scope == "all" else 0]
                              or access.mode(access.policy(db), registry.organizations.get(uid, ""), kind) == "market")
    if not admin and data.get("approval", approval) is not approval:
        raise Problem("게시 승인제 설정이 변경되었습니다. 다시 열어 확인하세요.", 409)
    if not admin and scope == "org" and data.get("confirmedOrg", org) != org:
        raise Problem("소속 기관이 변경되었습니다. 다시 열어 확인하세요.", 409)
    status = "pending" if approval else "public"
    review.log(db, uid, "게시 신청" if approval else "마켓 게시", dict(item, scope=scope, org=org))
    edition = tool_bundles.edition(db, uid, key, item["version"]) if kind == "bundle" else None
    if kind == "skill":
        skill_versions.capture(db,uid,key,item["version"],assets)
    if kind in ("plugin", "bundle", "skill") and approval:
        request: dict = dict(status=status, submitted=now(), version=item["version"], scope=scope, org=org,
                            field=field, tags=tags, example=example.strip())
        if edition:
            request["edition"] = edition
        if kind == "skill":
            request["assets"] = assets
        if _queue_update(registry, db, uid, kind, key, request):
            return
    db.execute(f"""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,field,tags,
        example,assets,created) VALUES(?,?,?,?,1,?,?,?,?,?,?,?,?)
        ON CONFLICT(kind,source) DO UPDATE SET version=excluded.version,owner=excluded.owner,
        revision=galpi_market.revision+1,status=excluded.status,scope=excluded.scope,org=excluded.org,
        field=excluded.field,tags=excluded.tags,example=excluded.example,assets=excluded.assets,
        created=excluded.created,recommended=false,feedback='',{_review_column(kind)}=NULL""",
        (kind, key, uid, item["version"], status, scope, org, field, tags, example.strip(), assets,
         time_ns() // 1_000_000))
    if kind == "bundle":
        db.execute("UPDATE galpi_market SET bundle_edition=?::jsonb WHERE kind='bundle' AND source=?",
                   (dump(edition), key))
    if kind == "plugin":
        plugin_store.revoke_market(db, key, registry.organizations)


def _stop(registry, db, item):
    if not item["revision"] or item["status"] == "stopped":
        raise Problem(STALE, 409)
    db.execute(f"""UPDATE galpi_market SET status='stopped',revision=revision+1,recommended=false,
        {_review_column(item["kind"])}=NULL
        WHERE kind=? AND source=?""", (item["kind"], item["id"]))
    if item["kind"] == "plugin":
        plugin_store.revoke_market(db, item["id"], registry.organizations)


def _register_skill(db, owner, item, enabled):
    pin = None if item.get("builtin") or item["owned"] else item["version"]
    preferences.register(db, owner, item["id"], enabled, shared_pin=pin)


def _add_selected(registry, db, uid, model, payload, bundle, selected):
    """One write transaction. Check each consent against the viewer's current offer."""
    if bundle["kind"] != "bundle" or not isinstance(selected, list) or not 1 <= len(selected) <= 100:
        raise Problem("추가할 구성 도구를 선택하세요.")
    remaining = {(r["kind"], r["id"]) for r in bundle["members"] if r}
    tools = []
    for choice in selected:
        if not isinstance(choice, dict) or choice.get("confirm") is not True:
            raise Problem("도구별 권한을 확인하세요.")
        tool = _target(payload, choice)
        key = (tool["kind"], tool["id"])
        if key not in remaining or not tool["available"]:
            raise Problem("이용 가능한 구성 도구를 다시 확인하세요.", 403)
        remaining.remove(key)
        if (choice.get("permissions") != tool["permissions"]
                or choice.get("requiresLogin", False) is not tool.get("requiresLogin", False)
                or tool["owned"] or tool["installed"] or (tool["kind"] == "connector" and tool["pinned"])):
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
            elif tool["kind"] == "plugin":
                plugin_store.add_offered(db, uid, registry.organizations,
                    dict(id=key, version=int(tool["version"]), permissions=tool["permissions"]), directory.allowed)
            else:
                db.execute("INSERT INTO galpi_market_pins VALUES(?,?,?) ON CONFLICT DO NOTHING",
                           (uid, "connector", key))
    except HTTPException as exc:
        raise Problem("도구를 추가하지 못했습니다. 이용 권한과 판본을 다시 확인하세요.", exc.status_code) from None


def user(registry, db, uid, model, data):
    action = data["action"]
    if access.recovering(db):
        raise Problem("복구된 업무도구의 권한을 관리자가 확인하고 있습니다.", 503)
    if not store.bundles_enabled() and (action.startswith("market.bundle.")
            or action in ("market.shortcuts", "market.addSelected") or data.get("kind") == "bundle"):
        raise Problem("이 도구에 접근할 수 없습니다.", 403)
    if action == "market.shortcuts":
        items = _visible_tools(registry, db, uid, model, _records(db, uid))
        return tool_bundles.shortcuts(db, uid, registry.organizations.get(uid, ""), items, data.get("id"))
    if action == "market.list" and "view" in data and not store.bundles_enabled():
        from .market_page import paginate
        view = data["view"]
        if not isinstance(view, dict):
            raise Problem("검색 조건을 확인하세요.")
        return paginate(_catalog(registry, db, uid, model, view.get("detail", "")), view)
    payload = _catalog(registry, db, uid, model)
    if action == "market.list":
        return payload
    if action == "market.read":
        return market_inbox.mark(db, uid, payload, data)
    if action.startswith("market.bundle."):
        target = None if action == "market.bundle.create" else _target(payload, data)
        key = tool_bundles.change(db, uid, payload, data, target)
        result = _catalog(registry, db, uid, model)
        if key:
            result["bundleId"] = key
        return result
    item = _target(payload, data)
    if action == "market.addSelected":
        _add_selected(registry, db, uid, model, payload, item, data.get("selected"))
    elif action == "market.agentRegistration":
        enabled = data.get("enabled")
        if item["kind"] != "agent" or type(enabled) is not bool:
            raise Problem("에이전트 등록 설정을 확인하세요.")
        setting = _agent_setting(uid, item["id"])
        if enabled:
            db.execute("DELETE FROM settings WHERE name=?", (setting,))
        else:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (setting, "1"))
            db.execute("DELETE FROM galpi_market_pins WHERE account=? AND kind='agent' AND source=?",
                       (uid, item["id"]))
    elif action in ("market.skillAutomatic", "market.skillRegistration"):
        enabled = data.get("enabled")
        if item["kind"] != "skill" or item.get("operation") or type(enabled) is not bool:
            raise Problem("스킬 설정을 확인하세요.")
        owner = shared.principal(uid, model, registry.site.models.allowed)
        if action == "market.skillAutomatic":
            if not item["installed"]:
                raise Problem("내 스킬에 등록한 후 설정하세요.", 409)
            preferences.automatic(db, owner, item["id"], enabled)
        else:
            if enabled and not item["available"]:
                raise Problem("스킬 자료와 권한을 확인하세요.", 403)
            _register_skill(db, owner, item, enabled)
    elif action == "market.pin":
        if item["kind"] == "agent" and item["removed"]:
            raise Problem("내 도구에 등록한 후 고정하세요.", 409)
        if type(data.get("pinned")) is not bool:
            raise Problem("고정 여부를 확인하세요.")
        values = (uid, item["kind"], item["id"])
        if data["pinned"]:
            db.execute("INSERT INTO galpi_market_pins VALUES(?,?,?) ON CONFLICT DO NOTHING", values)
        else:
            db.execute("DELETE FROM galpi_market_pins WHERE account=? AND kind=? AND source=?", values)
    elif action == "market.report":
        if item["owned"] or not item["published"]:
            raise Problem("현재 게시된 도구만 신고할 수 있습니다.", 403)
        reason, = _strings([data.get("reason")], 1, 500)
        review.check_public_text(reason)
        db.execute("""INSERT INTO galpi_market_reports(id,kind,source,version,reporter,reason,created)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""", (token_hex(16), item["kind"], item["id"],
            item.get("marketVersion") or item["version"], uid, reason, now()))
    elif not item["owned"] or item["kind"] == "connector":
        raise Problem("제작자만 게시할 수 있습니다.", 403)
    elif action == "market.publish":
        _publish(registry, db, uid, data, item)
    elif action == "market.withdraw":
        if item["status"] != "pending" or (not item.get("live") and item["kind"] != "bundle"):
            raise Problem(STALE, 409)
        if item.get("live"):
            db.execute(f"""UPDATE galpi_market SET {_review_column(item["kind"])}=NULL,revision=revision+1,feedback=''
                WHERE kind=? AND source=?""", (item["kind"], item["id"]))
        else:
            _stop(registry, db, item)
    elif action == "market.stop":
        _stop(registry, db, item)
    else:
        raise Problem("지원하지 않는 요청입니다.")
    if action in ("market.stop", "market.withdraw"):
        event = "신청 취소" if action == "market.withdraw" or not item["published"] else "게시 중지"
        review.log_listing(db, uid, event, item, withdraw=action == "market.withdraw" and bool(item.get("live")))
    if item["kind"] == "skill" and action in ("market.stop","market.withdraw","market.publish"):
        skill_versions.prune(db,item["id"])
    return _catalog(registry, db, uid, model)


def _submitted(registry, db, rows):
    # Join only submitted editions. If a private skill was revised, the new
    # title, instructions and material names must not enter an operator view.
    authors = {r[0]: r[1] or "사용자" for r in db.execute("""SELECT workspace,display_name FROM galpi_accounts
        WHERE workspace IN (SELECT owner FROM galpi_market) AND first_login IS NOT NULL
        AND NOT EXISTS(SELECT 1 FROM settings WHERE name='work.suspended.'||workspace AND value='1')""")}
    skills, attachments = skill_versions.submitted(db)
    apps = {r[0]: r for r in db.execute("""SELECT v.plugin,v.name,v.description,v.kind,v.permissions,v.address,
            coalesce(b.active,false) AS blocked,
            active.name AS live_name,active.permissions AS live_permissions
        FROM galpi_market m JOIN galpi_plugins p ON p.id=m.source AND m.owner=p.owner
        JOIN galpi_plugin_versions active ON active.plugin=p.id AND active.version::text=m.version
        JOIN galpi_plugin_versions v ON v.plugin=p.id
            AND v.version::text=coalesce(m.plugin_review->>'version',m.version)
        LEFT JOIN galpi_market_blocks b ON b.plugin=v.plugin AND b.version=v.version WHERE m.kind='plugin'""")}
    # Operators review the submitted references, even after the author edits
    # their own copy. Neither a later draft nor the sharing list is joined.
    bundles = {key: {**(requested or current), "live_name": current["name"],
                     "live_permissions": ["개별 도구 권한 별도 확인"]}
               for key, current, requested in db.execute("""SELECT m.source,m.bundle_edition,
                    m.bundle_review->'edition' FROM galpi_market m
                    JOIN galpi_market_bundles b ON b.id=m.source AND b.owner=m.owner
                    WHERE m.kind='bundle' AND m.bundle_edition IS NOT NULL""")} if store.bundles_enabled() else {}
    directory = _Directory(registry.site.plugins, db)
    for (kind, key), row in rows.items():
        if kind == "connector":
            continue
        author = row["owner"]
        source = {"skill": skills, "plugin": apps, "bundle": bundles}[kind].get(key)
        item = _entry(kind, key, row["version"], source["title" if kind == "skill" else "name"]
                      if source else "판본 변경으로 게시 종료", source["description"] if source else "",
                      authors.get(author, "사용 불가"), available=bool(source and author in authors))
        _decorate(item, row, "", admin=True)
        if item.get("live"):
            item["version"] = item["reviewVersion"]
            if source:
                item["live"].update(name=source["live_name"], permissions=source["live_permissions"])
        if not source:
            if item["status"] in ("public", "pending"):
                item.update(status="outdated", published=False, recommended=False)
        elif kind == "bundle":
            item["materials"] = [f"구성 도구 {len(source['members'])}개"]
            item["permissions"] = ["개별 도구 권한 별도 확인"]
            item["questions"] = source["questions"]
            item["_reviewMembers"] = source["members"]
        elif kind == "skill":
            files = attachments.get(key, [])
            item["materials"] = [_skill_material(a) for a in files]
            item["permissions"] = ["작성 지침"]
            if len(files) != len((row["review"] or row)["assets"]) or not all(f["available"] for f in files):
                item["available"] = False
        else:
            item["permissions"] = source["permissions"]
            item["materials"] = [source["kind"].upper() + " · " +
                ("서비스별 인증·접근 권한 필요" if source["address"] else "패키지 전체")]
            if not directory.allowed(author, source["address"]):
                item["available"] = False
            if source["blocked"]:
                item.update(available=False, blocked=True)
                item["conditions"].append("긴급 차단된 판본입니다. 해제 전에는 승인하거나 실행할 수 없습니다.")
        item["inspectable"] = (kind in ("skill", "plugin") and item["available"]
                               and item["status"] in ("pending", "public"))
        yield item


def _dashboard(registry, db, uid):
    rows = _records(db)
    duty = access.role(registry, db, uid)
    org = registry.organizations.get(uid, "")
    if not duty:
        raise Problem("관리자 권한을 확인하세요.", 403)
    if duty != "root":
        rows = {k: r for k, r in rows.items() if k[0] in access.KINDS and access.scoped(r, org)}
    items = [_decorate(_connector(registry, c), rows.get(("connector", c["id"])), "", admin=True)
             for c in _all(db) if not c.get("_retired")] if duty == "root" else []
    for item in _submitted(registry, db, rows):
        row = rows[item["kind"], item["id"]]
        item["selfReview"] = row["owner"] == uid
        if item["kind"] in access.KINDS:
            item["needsOwner"] = item["author"] == "사용 불가" or bool(
                row["org"] and registry.organizations.get(row["owner"]) != row["org"])
            if item["status"] == "pending":
                item["waitingSince"] = (row["review"] or {}).get("submitted", item["created"] if not row["review"] else 0)
        if (duty != "reviewer" and item["kind"] in access.KINDS and row["status"] == "public"
                and (row["review"] or not item.get("blocked"))):
            # For a departed author use only the approved organisational scope.
            group = row["org"] or registry.organizations.get(row["owner"])
            if group:
                item.update(transferOrg=group, custodian=row["owner"])
        items.append(item)
    controls = access.controls(registry, db, uid, duty)
    if duty != "root":
        return store.enrich(db, dict(items=items, fields=FIELDS, orgs=[org], reports=[], **controls))
    if any("_reviewMembers" in item for item in items):
        # A review does not confer access to a child. Only resolve metadata
        # available to this operator as a member, under an allowed model.
        visible = {}
        for model in registry.site.models.for_workspace(db, uid):
            if model not in shared.ACCOUNT_MODELS:
                continue
            for tool in _visible_tools(registry, db, uid, model, rows):
                if tool["available"]:
                    permissions = list(tool["permissions"])
                    if tool.get("requiresLogin"):
                        permissions.append("개별 로그인 필요")
                    visible[tool["kind"], tool["id"]] = dict(kind=tool["kind"], name=tool["name"],
                        author=tool["author"], permissions=permissions)
        for item in items:
            if (members := item.pop("_reviewMembers", None)) is not None:
                item["reviewMembers"] = [visible.get((r["kind"], r["id"])) for r in members]
    # Counts only. No operator receives personal titles, files or tokens.
    usage = {}
    for account, size, count in db.execute("""SELECT account,sum(bytes),sum(n) FROM (
            SELECT account,sum(octet_length(payload)) AS bytes,count(*) AS n
              FROM galpi_plugin_work GROUP BY account
            UNION ALL
            SELECT account,sum(octet_length(payload)),0 FROM galpi_plugin_data GROUP BY account
        ) t GROUP BY account"""):
        org_name = registry.organizations.get(account) or "미지정"
        row_usage = usage.setdefault(org_name, dict(size=0,works=0))
        row_usage["size"] += int(size)
        row_usage["works"] += int(count)
    controls["storageStats"] = usage
    controls["nearQuota"] = db.execute("""SELECT count(*) FROM (
        SELECT account,plugin FROM galpi_plugin_work GROUP BY account,plugin
        HAVING sum(octet_length(payload))>=?) q""",(plugin_store.STORAGE_LIMIT*9//10,)).fetchone()[0]
    controls["expiring"] = db.execute("""SELECT count(*) FROM galpi_connector_logins
        WHERE expires>? AND expires<=?""",(now(),now()+900)).fetchone()[0]
    controls["historyUntil"] = time_ns() // 1000
    names = {(i["kind"], i["id"], i["version"]):i["name"] for i in items}
    for i in items:
        if (live := i.get("live")) and live.get("name"):
            names[i["kind"], i["id"], live["version"]] = live["name"]
    reports = [dict(r, name=names.get((r["kind"],r["source"],r["version"]), "삭제되었거나 변경된 판본"))
               for r in db.execute("""SELECT id,kind,source,version,created,reason,resolved IS NOT NULL AS resolved
                   FROM galpi_market_reports WHERE ?=1 OR kind<>'bundle'
                   ORDER BY resolved NULLS FIRST, created DESC""", (int(store.bundles_enabled()),))]
    return store.enrich(db, dict(items=items, fields=FIELDS, orgs=registry.options(db)["orgs"], reports=reports,
            allowGlobalSharing=store.allow_global_sharing(db), editions=review.editions(db), history=review.history(db, until=controls["historyUntil"]), **controls))


def _moderate(registry, db, uid, data, item):
    action = data["action"]
    kind, key = item["kind"], item["id"]
    if action == "market.publish" and kind == "connector":
        _publish(registry, db, uid, data, item, admin=True)
    elif action == "market.stop":
        _stop(registry, db, item)
    elif action in ("market.approve", "market.reject"):
        approve = action == "market.approve"
        if kind == "connector" or item["status"] != "pending" or (approve and not item["available"]):
            raise Problem(STALE, 409)
        if item.get("selfReview"):
            raise Problem("본인 도구의 심사는 다른 담당자에게 요청하세요.", 403)
        if approve and kind in ("skill", "plugin"):
            review.require_inspection(db, uid, item, data)
        if item.get("live"):
            column = _review_column(kind)
            if not approve:
                db.execute(f"""UPDATE galpi_market SET revision=revision+1,
                    {column}=jsonb_set({column},'{{status}}','"rejected"')
                    WHERE kind=? AND source=?""", (kind, key))
                return
            # Promote exactly what the operator reviewed, never the author's
            # latest upload. The database transaction also reconciles grants.
            edition = "bundle_edition=bundle_review->'edition'," if kind == "bundle" else ""
            if kind == "skill":
                edition = "assets=ARRAY(SELECT jsonb_array_elements_text(skill_review->'assets')),"
            db.execute(f"""UPDATE galpi_market SET revision=revision+1, {edition}{column}=NULL,
                    version=?,scope=?,org=?,field=?,tags=?,example=?,created=?,recommended=false
                    WHERE kind=? AND source=?""",
                (item["version"], item["scope"], item["org"], item["field"], item["tags"],
                 item["example"], time_ns() // 1_000_000, kind, key))
        else:
            db.execute("""UPDATE galpi_market SET status=?,revision=revision+1,created=?
                       WHERE kind=? AND source=?""",
                       ("public" if approve else "rejected", time_ns() // 1_000_000, kind, key))
        if kind == "plugin":
            plugin_store.revoke_market(db, key, registry.organizations)
    elif action == "market.recommend":
        if not item["published"] or item.get("blocked") or type(data.get("recommended")) is not bool:
            raise Problem("게시 중인 도구와 추천 여부를 확인하세요.")
        db.execute("UPDATE galpi_market SET recommended=(?=1),revision=revision+1 WHERE kind=? AND source=?",
                   (data["recommended"], kind, key))
    else:
        raise Problem("지원하지 않는 요청입니다.")


def admin(registry, db, uid, data, name):
    action = data["action"]
    if action == "market.history":
        offset, until = data.get("offset"), data.get("until")
        if (access.role(registry, db, uid) != "root" or type(offset) is not int
                or not 0 <= offset < 2**31 or type(until) is not int or not 0 < until < 2**53):
            raise Problem("이력 조회 권한과 범위를 확인하세요.",403)
        return dict(history=review.history(db, offset=offset, until=until))
    if action == "market.releasePreview":
        registry.site.plugins.release_review(name, uid, data.get("run"))
        return {}
    payload = _dashboard(registry, db, uid)
    if action == "market.list":
        return payload
    if action == "market.inspect":
        return review.inspect(registry, db, name, uid, _target(payload, data), data)
    reason = review.note(data)
    if action in ("market.delegate", "market.policy", "market.resume"):
        access.configure(registry, db, uid, payload, data, reason)
    elif action == "market.transfer":
        from .market_transfer import transfer
        transfer(registry, db, uid, payload, _target(payload, data), data, review.note(data, required=True))
    elif action in ("market.approval", "market.sharing"):
        if action == "market.sharing":
            field, setting, label = "allowGlobalSharing", "market.allow_global_sharing", "스킬 전체 직접 공유"
        elif data.get("scope") == "all":
            field, setting, label = "approval", "market.approval_all", "갈피 전체 게시 승인제"
        elif data.get("scope") == "org":
            field, setting, label = "approval", "market.approval", "기관 게시 승인제"
            # A site which only had the old common switch keeps the previous
            # all-member choice when an operator first changes the org switch.
            db.execute("""INSERT INTO settings VALUES('market.approval_all',?)
                       ON CONFLICT(name) DO NOTHING""", ("1" if payload["approvalAll"] else "0",))
        elif "scope" not in data:
            field, setting, label = "approval", "market.approval", "기본 게시 승인제"
        else:
            raise Problem("게시 범위를 확인하세요.")
        if type(data.get(field)) is not bool:
            raise Problem("공유와 게시 정책을 확인하세요.")
        db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (setting, "1" if data[field] else "0"))
        store.log_event(db, uid, "정책 변경", "policy", setting, "", label,
                        "켜짐" if data[field] else "꺼짐", reason)
    elif action in ("market.block", "market.unblock"):
        review.control(db, uid, payload, data)
    elif action == "market.resolve":
        report = data.get("report")
        if not isinstance(report, str) or not db.execute("""UPDATE galpi_market_reports
                SET resolved=?,moderator=? WHERE id=? AND resolved IS NULL
                AND (?=1 OR kind<>'bundle') RETURNING id""",
                (now(), uid, report, int(store.bundles_enabled()))).fetchone():
            raise Problem("이미 처리했거나 확인할 수 없는 신고입니다.", 409)
        r = next(r for r in payload["reports"] if r["id"] == report)
        store.log_event(db, uid, "신고 처리", r["kind"], r["source"], r["version"], r["name"], reason=reason)
    else:
        item = _target(payload, data)
        _moderate(registry, db, uid, data, item)
        if action != "market.publish":
            label = {"market.stop":"게시 중지", "market.approve":"승인", "market.reject":"반려",
                     "market.recommend":"추천" if data.get("recommended") else "추천 해제"}[action]
            if action in ("market.stop", "market.recommend"):
                event = review.log_listing(db, uid, label, item, reason)
            else:
                feedback = review.feedback(data, required=action == "market.reject")
                db.execute("UPDATE galpi_market SET feedback=? WHERE kind=? AND source=?",
                           (feedback,item["kind"],item["id"]))
                event = review.log(db, uid, label, item, reason, feedback=feedback)
            if action != "market.recommend":
                market_inbox.deliver(db,event)
                if item["kind"] == "skill":
                    skill_versions.prune(db,item["id"])
    return _dashboard(registry, db, uid)
