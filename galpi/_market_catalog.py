"""Read the caller's visible editions and check submitted references against that view."""
from . import market_access as access, market_inbox, native_plugins, plugin_store, shared, tool_bundles, tool_market_store as store
from .connector_preferences import GROUPS, NAMES, enabled_groups
from .connector_datagokr import FILE_DESCRIPTION, can_download
from .connectors import Problem, _all
from .plugins import _Directory
from .writing import directory, personal

FIELDS = ["보고서·문서작성", "법령·제도", "예산·회계", "인사·복무", "회의·일정", "민원·상담", "데이터 분석", "업무 자동화", "기타"]
ROLES = {"knowledge": "지식 자료", "example": "모범 사례", "template": "출력 서식"}
STALE = "버전이나 게시 상태가 변경되었습니다. 다시 열어 확인하세요."

FIELD_WORDS = [(word, field) for field in FIELDS[:-1] for word in field.split("·")]


def _fields(name, tags):
    return list(dict.fromkeys(field for word, field in FIELD_WORDS
                              if word in name or word in tags)) or ["기타"]


def entry(kind, key, version, name, description, author, **values) -> dict:
    item = dict(kind=kind, id=key, version=str(version), name=name, description=description, author=author,
                direct=False, owned=False, installed=False, published=False, available=True, permissions=[],
                conditions=[], materials=[], tags=[], example="", scope="all", status="private", revision=0,
                created=0, uses=0, users=0, popularity=0, recommended=False, pinned=False)
    item.update(values)
    if "field" not in item:
        item["fields"] = _fields(name, item["tags"])
        item["field"] = item["fields"][0]
    else:
        item.setdefault("fields", [item["field"]])
    return item


def _permitted(row, org):
    return row["status"] == "public" and (row["scope"] == "all" or row["org"] == org)


def decorate(item, row, org, *, admin=False):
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
                field=row["field"], fields=[row["field"], *row["extra_fields"]],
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
                    fields=[review["field"], *review.get("extra_fields", [])],
                    tags=review["tags"], example=review["example"])
    return item


def connector(registry, c):
    # Describe the required credential, never the operator's test key or a member's session.
    personal = bool(c.get("personal"))
    server_auth = c["auth"] != "none" and not personal
    conditions = ["허용된 계정·조직과 모델에서만 조회", "자료를 고른 뒤 전송할 때 대화에 첨부"]
    if personal:
        auth = "기관 계정 연결 필요" if c.get("oauth") else "본인 인증값 필요"
        conditions.append("관리자 시험 계정은 사용하지 않음")
    else:
        auth = "기관 공통 인증" if server_auth else "별도 인증 없음"
    mode = "MCP" if c["kind"] in ("learn", "mcp") else "API"
    enabled = bool(c["enabled"] and registry.configuration.permitted(c))
    builtin = c.get("_builtin") is True
    if builtin:
        conditions.append("조회할 때 입력한 조건을 인터넷 자료원에 전송")
    description = FILE_DESCRIPTION if can_download(c) else c["description"]
    return entry("connector", c["id"], c["revision"], c["name"], description, store.PUBLISHER_NAME if builtin else "기관 관리자",
                 builtin=builtin, installed=builtin, available=enabled, serverAuth=server_auth, authLabel=auth,
                 permissions=[mode + " 자료 조회", auth], conditions=conditions,
                 example="조회 조건을 입력하고 결과와 출처를 확인하세요.")


def skill_material(a):
    return a["name"] + " · " + ROLES[a["role"]]


def _skills(db, owner, uid, rows, allowed, detail=None):
    for skill in directory.registered(db, owner, include_removed=True):
        yield entry("skill", skill["key"], skill["sha256"], skill["title"], skill["description"],
                     store.PUBLISHER_NAME, field=skill["field"], builtin=True, installed=not skill.get("removed"),
                     removed=skill.get("removed", False), automatic=skill.get("automatic"), tags=skill["aliases"],
                     short=skill["short"], suggestions=directory.SUGGESTIONS.get(str(skill["key"]), []),
                     conditions=["대화에 적용하면 선택한 작성 지침을 사용합니다."],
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
        item = entry("skill", key, s["sha256"], s["title"], s["description"],
                      author if own else s["author"], installed=(own or s["added"]) and not s["removed"],
                      removed=s["removed"], owned=own,
                      direct=s.get("direct", False), available=s["available"], _offerTime=s.get("_offerTime", 0),
                      updatedEdition=s["updatedEdition"], automatic=s["automatic"], tags=s["tags"],
                      example=s["outputType"] or s["description"] or "업무 요청을 입력하고 대화에 적용하세요.")
        # The paged list skips material resolution. Check configured sharing
        # before that fast path, including temporarily paused direct grants.
        if own:
            item["sharing"] = s["audience"] != "private" and (s["audience"] != "all" or global_share)
            if s["audience"] == "private" and (not row or row["status"] not in ("pending", "public")):
                item["privateOnly"] = True
        if key in directory.SEARCH_NAMES and (detail is None or detail == "skill/"+key):
            item["suggestions"] = directory.SUGGESTIONS.get(directory.SEARCH_NAMES[key][0], [])
        if s.get("short"):
            item["short"] = s["short"]
        if detail is not None and "skill/"+key != detail:
            # Keep availability accurate, but only resolve materials for the opened edition.
            conn = s.get("connection")
            if conn and conn["required"] and conn["id"] not in allowed:
                item["available"] = False
            yield item
            continue
        offer = (row["review"] or row) if row and own else row
        selected = offer["assets"] if offer and offer["version"] == s["sha256"] else []
        materials = [skill_material(a) for a in assets.get(key, [])
                     if (a["id"] in selected if own else
                         ((s.get("direct") and a["published"]) or a["id"] in s.get("_marketAssets", [])))]
        item.update(materials=materials, conditions=["대화에 적용하면 지침과 허용한 자료만 사용합니다."],
                    permissions=["작성 지침", *(["공유 자료의 관련 구간"] if materials else [])])
        if form := s.get("sharedForm"):
            item["sharedForm"] = form
            item["permissions"].append("공유용 HWPX 사본과 입력 위치 " + str(form["fields"]) + "곳")
            item["conditions"].append("작성한 답변으로 서식 사본을 만들 수 있습니다. 지침을 복제할 때 서식은 제외됩니다.")
        if own:
            item["assetChoices"] = [dict(id=a["id"], name=skill_material(a), selected=a["id"] in selected)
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
            conditions.insert(0, "관리자가 이 버전의 실행을 긴급 차단했습니다. 저장한 작업은 유지됩니다.")
        if mode == "url":
            conditions.append("내부 서비스 접근 권한과 필요한 경우 본인 로그인이 필요합니다.")
            conditions.append(app["url"])
        latest = app["latest"] if any(v["version"] == app["latest"] and not v.get("blocked") for v in app["versions"]) else app["version"]
        service = directory.apps.get(app.get("url"))
        offer_time = next((v["created"] for v in app["versions"] if v["version"] == latest),0)
        yield entry("plugin", app["id"], app["version"], app["name"], app["description"], app["author"],
                     short=app["short"], requiresLogin=bool(service and service.login),
                     blocked=app.get("blocked", False), available=not app.get("blocked") and directory.allowed(uid, app.get("url")),
                     installed=app["installed"], owned=app["owned"],
                     direct=app["direct"], permissions=app["permissions"], materials=[included[mode]],
                     sharing=bool(app.get("users") or app.get("orgs")), _offerTime=offer_time,
                     marketVersion=str(app.get("marketVersion", "")), latest=str(latest),
                     workKey=app.get("workKey"), workUpdated=app.get("workUpdated"), conditions=conditions,
                     example=("대화에서 @" + app["name"] + " 입력하기" if app["installed"]
                              else "미리보기 후 내 도구에 추가하기"))


def records(db, uid=None):
    bundles = store.bundles_enabled()
    if not store.ready(db) or not db.execute("""SELECT 1 FROM pg_attribute
            WHERE attrelid='galpi_market'::regclass AND attname='plugin_review'
              AND atttypid='jsonb'::regtype AND NOT attisdropped AND NOT attnotnull
              AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='galpi_market'::regclass
                          AND attname='extra_fields' AND atttypid='text[]'::regtype AND NOT attisdropped)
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
        revision,status,scope,org,field,extra_fields,tags,example,assets,created,recommended,
        CASE WHEN ?=1 OR owner=? THEN feedback ELSE '' END AS feedback,
        EXISTS (SELECT 1 FROM galpi_market_skills s WHERE s.skill=m.source AND s.version=m.version
            AND s.owner=m.owner) AS snapshot,
        CASE WHEN ?=1 OR owner=? THEN {review} END AS review FROM galpi_market
        m WHERE ?=1 OR kind<>'bundle'""", (int(uid is None),uid,int(uid is None),uid,int(bundles)))}


def visible_tools(registry, db, uid, model, rows, detail=None):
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
            item = decorate(connector(registry, c), row, org)
            if item["builtin"] and c.get("template") in GROUPS:
                item["template"] = c["template"]
            items.append(item)
    if hasattr(registry.site.work.state, "onedit"):
        for app in native_plugins.registered(db, uid):
            removed = not app["installed"]
            extras = app.get("extra_fields")
            items.append(entry("plugin", app["id"], app["version"], app["name"], app["description"],
                               app["author"], builtin=True, installed=not removed, removed=removed, revision=int(removed),
                               fields=[app["field"], *extras] if isinstance(extras, list) else [app["field"]],
                               aliases=["주간업무보고 취합"] if app["id"] == "weekly-compilation" else [],
                               **{k: app[k] for k in ("operation", "field", "tags", "short", "example",
                                                      "permissions", "conditions")}))
    for item in (*_skills(db, owner, uid, rows, allowed, detail), *_plugins(registry, db, uid)):
        row = rows.get((item["kind"], item["id"]))
        if (item["kind"] == "plugin" and item["owned"] and not item["sharing"]
                and (not row or row["status"] not in ("pending", "public"))):
            item["privateOnly"] = True
        items.append(decorate(item, row, org))
    return items


def agent_setting(uid, key):
    return "galpi.agent.removed." + key + "." + uid


def _agents(registry, db, uid):
    # Account preferences control discovery only, never job ownership or dispatch.
    if not hasattr(registry.site.work.state, "onedit"):
        return []

    def agent(key, name, description, tags, example, condition):
        installed, pinned = store.agent_state(db, uid, key)
        return entry("agent", key, 1, name, description, store.PUBLISHER_NAME, builtin=True,
                      installed=installed, pinned=pinned, removed=not installed, revision=int(not installed),
                      field="업무 자동화", fields=["업무 자동화", "보고서·문서작성"],
                      tags=tags, example=example, conditions=[condition])

    return [
        agent("form-fill", "서식 채우기",
              "한글 서식과 참고자료로 초안을 작성하고 빈 서식을 공유하거나 부서별 제출을 요청합니다.",
              ["HWPX", "신청서", "보고서", "작성방법", "서식 만들기"],
              "사업실적 서식과 근거자료를 열어 제출용 사본을 만듭니다.",
              "선택한 항목과 확인한 근거만 AI로 전송합니다. 저장·공유·제출은 직접 결정합니다."),
        agent("collection", "문서 취합",
              "기관별 제출을 요청하고 진행 상황과 종합보고서를 확인합니다.",
              ["자료 취합", "기관별 제출", "한글 서식", "자동 집계", "종합보고서"],
              "교육 신청 서식을 선택하고 기관별 신청 인원과 예산을 취합합니다.",
              "기관에 요청을 보내거나 AI로 보고서를 작성할 때는 별도 확인이 필요합니다."),
        agent("weekly-report", "주간업무보고",
              "개인 계획을 작성하고 매주 제출받은 업무를 과·국·실·기관 단위 한글 계획으로 정리합니다.",
              ["주간보고", "정기 취합", "반복 일정", "부서별 제출", "주간업무계획"],
              "매주 목요일까지 각 국의 계획을 받아 공동 업무와 기관장이 결정할 안건을 정리합니다.",
              "매주 새 회차가 준비됩니다. AI 작성 자료와 요청 메일 발송, 마감은 담당자가 직접 확인합니다."),
    ]


def source_group(item):
    if item["kind"] == "connector" and item.get("builtin"):
        return GROUPS.get(item.get("template"))


def _group_connectors(db, uid, payload, detail):
    # Bundle authorization and registration use individual editions. Only the
    # regular member catalog groups the operations left after all grant checks.
    operations = {i["template"]: i for i in payload["items"] if source_group(i)}
    if not operations:
        return
    if payload["toolBundles"]:
        payload["bundleConnectors"] = list(operations.values())
    items = [i for i in payload["items"] if not source_group(i)]
    enabled = enabled_groups(db, uid)
    for group, name in NAMES.items():
        children = [operations[k] for k, g in GROUPS.items() if g == group and k in operations]
        if not children:
            continue
        card = children[0].copy()
        del card["template"]
        card.update(name=name, sourceGroup=group, automatic=group in enabled,
                    short=("포털에서 자료를 찾고 공개 파일의 열과 행을 분석합니다."
                           if group == "data" else " · ".join(c["name"].split(" · ")[-1] for c in children)),
                    features=[dict(id=c["id"], name=c["name"]) for c in children],
                    exampleRows=[dict(id=c["id"], task=store.example_task(c["template"], c["example"]),
                                      text=c["example"]) for c in children if c["example"]],
                    aliases=[c["name"] for c in children],
                    description=" ".join(dict.fromkeys(c["description"] for c in children)),
                    example="\n".join(c["example"] for c in children if c["example"]),
                    fields=list(dict.fromkeys(f for c in children for f in c["fields"])),
                    tags=list(dict.fromkeys(t for c in children for t in c["tags"])),
                    recommended=any(c["recommended"] for c in children),
                    created=max(c["created"] for c in children),
                    conditions=[*card["conditions"], "동의한 경우 AI가 필요한 검색어를 인터넷 자료원에 전송"])
        items.append(card)
        for child in children[1:]:
            if detail == "connector/" + child["id"]:
                payload["detail"] = child
    payload["items"] = items


def for_member(registry, db, uid, model, detail=None, *, grouped=True) -> dict:
    rows = records(db, uid)
    org = registry.organizations.get(uid, "")
    items = visible_tools(registry, db, uid, model, rows, detail)
    payload: dict = dict(items=items, fields=FIELDS, org=org, admin=registry.site.ops.admin(uid),
                         marketDuty=access.role(registry, db, uid),
                         toolBundles=store.bundles_enabled())
    if payload["toolBundles"]:
        bundles, accounts = tool_bundles.catalog(db, uid, org, items)
        for bundle in bundles:
            row = rows.get(("bundle", bundle["key"]))
            items.append(decorate(entry("bundle", **bundle), row, org))
        payload.update(bundleAccounts=accounts,
                       bundleOrgs=sorted({group for group in registry.organizations.values() if group}))
    items.extend(_agents(registry, db, uid))
    config = access.policy(db)
    payload["reviewRequired"] = [k for k in access.KINDS if access.mode(config, org, k) == "market"]
    if grouped:
        _group_connectors(db, uid, payload, detail)
    return market_inbox.attach(db, uid, store.enrich(db, payload, uid))


def target(payload, data) -> dict:
    item = next((i for i in payload["items"] if i["id"] == data.get("id") and i["kind"] == data.get("kind")), None)
    if not item:
        raise Problem("이 도구에 접근할 수 없습니다.", 403)
    if (type(data.get("revision")) is not int or data["revision"] != item["revision"]
            or data.get("version") != item["version"]):
        raise Problem(STALE, 409)
    return item
