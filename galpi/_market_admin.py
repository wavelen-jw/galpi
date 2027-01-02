"""Operator catalog and moderation of the submitted edition, within the authorized scope."""
from time import time_ns

from . import market_access as access, market_inbox, market_review as review, native_plugins, plugin_store, shared, tool_market_store as store
from ._market_catalog import FIELDS, STALE, connector, decorate, entry, records, skill_material, target, visible_tools
from ._market_publication import publish, review_column, stop
from .backend.store import now
from .connectors import Problem, _all
from .plugins import _Directory
from .writing import market_editions as skill_versions


def _submitted(registry, db, rows):
    # Join only submitted editions. If a private skill was revised, the new
    # title, instructions and material names must not enter an operator view.
    authors = {r[0]: store.publisher_name(*r) for r in db.execute("""SELECT workspace,display_name FROM galpi_accounts
        WHERE workspace IN (SELECT owner FROM galpi_market) AND (first_login IS NOT NULL OR workspace=?)
        AND NOT EXISTS(SELECT 1 FROM settings WHERE name='work.suspended.'||workspace AND value='1')""", (store.PUBLISHER,))}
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
        item = entry(kind, key, row["version"], source["title" if kind == "skill" else "name"]
                      if source else "버전 변경으로 게시 종료", source["description"] if source else "",
                      authors.get(author, "사용 불가"), available=bool(source and author in authors))
        decorate(item, row, "", admin=True)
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
            item["materials"] = [skill_material(a) for a in files]
            item["permissions"] = ["작성 지침"]
            if source["shared_form"]:
                item["permissions"].append("공유용 HWPX 사본과 입력 위치")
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
                item["conditions"].append("긴급 차단된 버전입니다. 해제 전에는 승인하거나 실행할 수 없습니다.")
        item["inspectable"] = (kind in ("skill", "plugin") and item["available"]
                               and item["status"] in ("pending", "public"))
        yield item


def _dashboard(registry, db, uid):
    rows = records(db)
    duty = access.role(registry, db, uid)
    org = registry.organizations.get(uid, "")
    if not duty:
        raise Problem("관리자 권한을 확인하세요.", 403)
    if duty != "root":
        rows = {k: r for k, r in rows.items() if k[0] in access.KINDS and access.scoped(r, org)}
    items = [decorate(connector(registry, c), rows.get(("connector", c["id"])), "", admin=True)
             for c in _all(db) if not c.get("_retired") and
             (not c.get("_builtin") or registry.configuration.permitted(c))] if duty == "root" else []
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
            for tool in visible_tools(registry, db, uid, model, rows):
                if tool["available"]:
                    permissions = list(tool["permissions"])
                    if tool.get("requiresLogin"):
                        permissions.append("개별 로그인 필요")
                    visible[tool["kind"], tool["id"]] = dict(kind=tool["kind"], name=tool["name"],
                        author=tool["author"], permissions=permissions)
        for item in items:
            if (members := item.pop("_reviewMembers", None)) is not None:
                item["reviewMembers"] = [visible.get(native_plugins.reference(r["kind"], r["id"])) for r in members]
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
    reports = [dict(r, name=names.get((r["kind"],r["source"],r["version"]), "삭제되었거나 변경된 버전"))
               for r in db.execute("""SELECT id,kind,source,version,created,reason,resolved IS NOT NULL AS resolved
                   FROM galpi_market_reports WHERE ?=1 OR kind<>'bundle'
                   ORDER BY resolved NULLS FIRST, created DESC""", (int(store.bundles_enabled()),))]
    return store.enrich(db, dict(items=items, fields=FIELDS, orgs=registry.options(db)["orgs"], reports=reports,
            allowGlobalSharing=store.allow_global_sharing(db), editions=review.editions(db), history=review.history(db, until=controls["historyUntil"]), **controls))


def _moderate(registry, db, uid, data, item):
    action = data["action"]
    kind, key = item["kind"], item["id"]
    if action == "market.publish" and kind == "connector":
        publish(registry, db, uid, data, item, admin=True)
    elif action == "market.stop":
        stop(registry, db, item)
    elif action in ("market.approve", "market.reject"):
        approve = action == "market.approve"
        if kind == "connector" or item["status"] != "pending" or (approve and not item["available"]):
            raise Problem(STALE, 409)
        if item.get("selfReview"):
            raise Problem("본인 도구의 심사는 다른 담당자에게 요청하세요.", 403)
        if approve and kind in ("skill", "plugin"):
            review.require_inspection(db, uid, item, data)
        if item.get("live"):
            column = review_column(kind)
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
                    version=?,scope=?,org=?,field=?,extra_fields=?,tags=?,example=?,created=?,recommended=false
                    WHERE kind=? AND source=?""",
                (item["version"], item["scope"], item["org"], item["field"], item["fields"][1:], item["tags"],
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
    if action == "market.formActivity":
        from .form_ops import overview
        return overview(registry, db, uid, data)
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
        return review.inspect(registry, db, name, uid, target(payload, data), data)
    reason = review.note(data)
    if action in ("market.delegate", "market.policy", "market.resume"):
        access.configure(registry, db, uid, payload, data, reason)
    elif action == "market.transfer":
        from .market_transfer import transfer
        transfer(registry, db, uid, payload, target(payload, data), data, review.note(data, required=True))
    elif action in ("market.approval", "market.sharing"):
        if action == "market.sharing":
            field, setting, label = "allowGlobalSharing", "market.allow_global_sharing", "스킬 전체 직접 공유"
        elif data.get("scope") == "all":
            field, setting, label = "approval", "market.approval_all", "온AI 전체 게시 승인제"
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
        item = target(payload, data)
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
