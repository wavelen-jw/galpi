"""Publish, withdraw and stop listings without changing account registration."""
from secrets import token_hex
from time import time_ns

from . import market_access as access, market_review as review, plugin_store, tool_bundles, tool_market_store as store
from ._market_catalog import FIELDS, STALE
from .backend.store import dump, now
from .connectors import Problem
from .writing import personal, market_editions as skill_versions


def _strings(values, maximum, length):
    if not isinstance(values, list) or len(values) > maximum or any(
            not isinstance(v, str) or not v.strip() or len(v) > length or "\x00" in v for v in values):
        raise Problem("항목 수와 길이를 확인하세요.")
    return list(dict.fromkeys(v.strip() for v in values))


def review_column(kind):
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
    db.execute(f"""UPDATE galpi_market SET {review_column(kind)}=?::jsonb,
              revision=revision+1,scope=?,org=?,feedback='' WHERE kind=? AND source=?""",
        (dump(review), "org" if narrow else live["scope"], review["org"] if narrow else live["org"], kind, key))
    if narrow and kind == "plugin":
        plugin_store.revoke_market(db, key, registry.organizations)
    return True


def publish(registry, db, uid, data, item, *, admin=False):
    scope = data.get("scope")
    org = (data.get("org") if admin else registry.organizations.get(uid)) if scope == "org" else ""
    field = data.get("field")
    # A client that predates secondary fields must not silently erase them.
    extras = _strings(data.get("extraFields", item["fields"][1:]), len(FIELDS), 32)
    if any(value not in FIELDS for value in extras):
        raise Problem("업무 분야를 확인하세요.")
    extras = [value for value in extras if value != field]
    example = data.get("example", "")
    assets = _strings(data.get("assets", []), personal.MAX_MATERIALS, 64)
    tags = _strings(data.get("tags", []), 8, 24)
    if (not item["available"] or scope not in ("all", "org") or field not in FIELDS
            or (scope == "org" and (not org or org not in registry.organizations.values()))
            or data.get("confirm") is not True or not isinstance(example, str) or len(example) > 300
            or not example.strip() or "\x00" in example or not set(assets) <= {x["id"] for x in item.get("assetChoices", [])}):
        raise Problem("공개할 버전, 포함 자료와 게시 범위를 확인하세요.")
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
        if (item.get("sharedForm") or {}).get("id") != data.get("sharedFormId"):
            raise Problem("게시할 공유용 서식 사본을 확인하세요.", 409)
        skill_versions.capture(db,uid,key,item["version"],assets)
    if kind in ("plugin", "bundle", "skill") and approval:
        request: dict = dict(status=status, submitted=now(), version=item["version"], scope=scope, org=org,
                            field=field, extra_fields=extras, tags=tags, example=example.strip())
        if edition:
            request["edition"] = edition
        if kind == "skill":
            request["assets"] = assets
        if _queue_update(registry, db, uid, kind, key, request):
            return
    db.execute(f"""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,field,extra_fields,tags,
        example,assets,created) VALUES(?,?,?,?,1,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(kind,source) DO UPDATE SET version=excluded.version,owner=excluded.owner,
        revision=galpi_market.revision+1,status=excluded.status,scope=excluded.scope,org=excluded.org,
        field=excluded.field,extra_fields=excluded.extra_fields,tags=excluded.tags,example=excluded.example,assets=excluded.assets,
        created=excluded.created,recommended=false,feedback='',{review_column(kind)}=NULL""",
        (kind, key, uid, item["version"], status, scope, org, field, extras, tags, example.strip(), assets,
         time_ns() // 1_000_000))
    if kind == "bundle":
        db.execute("UPDATE galpi_market SET bundle_edition=?::jsonb WHERE kind='bundle' AND source=?",
                   (dump(edition), key))
    if kind == "plugin":
        plugin_store.revoke_market(db, key, registry.organizations)


def stop(registry, db, item):
    if not item["revision"] or item["status"] == "stopped":
        raise Problem(STALE, 409)
    db.execute(f"""UPDATE galpi_market SET status='stopped',revision=revision+1,recommended=false,
        {review_column(item["kind"])}=NULL
        WHERE kind=? AND source=?""", (item["kind"], item["id"]))
    if item["kind"] == "plugin":
        plugin_store.revoke_market(db, item["id"], registry.organizations)


def report(db, uid, item, data):
    if item["owned"] or not item["published"]:
        raise Problem("현재 게시된 도구만 신고할 수 있습니다.", 403)
    reason, = _strings([data.get("reason")], 1, 500)
    review.check_public_text(reason)
    db.execute("""INSERT INTO galpi_market_reports(id,kind,source,version,reporter,reason,created)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""", (token_hex(16), item["kind"], item["id"],
        item.get("marketVersion") or item["version"], uid, reason, now()))


def change_listing(registry, db, uid, data, item):
    action = data["action"]
    if not item["owned"] or item["kind"] == "connector":
        raise Problem("제작자만 게시할 수 있습니다.", 403)
    if action == "market.publish":
        publish(registry, db, uid, data, item)
    elif action == "market.withdraw":
        if item["status"] != "pending" or (not item.get("live") and item["kind"] != "bundle"):
            raise Problem(STALE, 409)
        if item.get("live"):
            db.execute(f"""UPDATE galpi_market SET {review_column(item["kind"])}=NULL,revision=revision+1,feedback=''
                WHERE kind=? AND source=?""", (item["kind"], item["id"]))
        else:
            stop(registry, db, item)
    elif action == "market.stop":
        stop(registry, db, item)
    else:
        raise Problem("지원하지 않는 요청입니다.")
    if action in ("market.stop", "market.withdraw"):
        event = "신청 취소" if action == "market.withdraw" or not item["published"] else "게시 중지"
        review.log_listing(db, uid, event, item, withdraw=action == "market.withdraw" and bool(item.get("live")))
    if item["kind"] == "skill" and action in ("market.stop","market.withdraw","market.publish"):
        skill_versions.prune(db,item["id"])
