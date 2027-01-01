"""Operator checks on the submitted edition only, never on private drafts."""
from starlette.exceptions import HTTPException

from . import plugin_compat, plugin_package, tool_market_store as store, market_diff, market_inbox
from .writing import market_editions as skill_versions
from .backend.store import now
from .plugin_privacy import CONTACT
from .connectors import Problem

PAGE = 12000
STALE = "버전 또는 처리 상태가 변경되었습니다. 새로고침 후 다시 선택하세요."


def check_public_text(*parts):
    if any(CONTACT.search(part) for part in parts):
        raise Problem("개인정보·인증정보로 보이는 값을 제외한 뒤 다시 확인하세요.")


def note(data, *, required=False):
    value = data.get("reason", "")
    if not isinstance(value, str) or "\0" in value or len(value)>500 or (required and not value.strip()):
        raise Problem("처리 사유를 1~500자로 입력하세요.")
    check_public_text(value)
    return value.strip()


def feedback(data, *, required):
    value = data.get("feedback", "")
    if not isinstance(value, str) or "\0" in value or len(value)>500 or (required and not value.strip()):
        raise Problem("제작자에게 전달할 보완 의견을 1~500자로 입력하세요.")
    check_public_text(value)
    return value.strip()


def log(db, uid, action, item, reason="", *, feedback=""):
    scope = item.get("org") if item.get("scope") == "org" else "온AI 전체"
    return store.log_event(db, uid, action, item["kind"], item["id"], item["version"], item["name"],
                           scope, reason, revision=item["revision"], feedback=feedback)


def log_listing(db, uid, action, item, reason="", *, withdraw=False):
    # The author's draft, the review queue and the live listing can all be
    # different editions. Never take a title from a newer private draft.
    if withdraw:
        target = dict(item, version=item["reviewVersion"])
    else:
        row = db.execute("SELECT version,scope,org FROM galpi_market WHERE kind=? AND source=?",
                         (item["kind"], item["id"])).fetchone()
        target = {**item, **row}
    if target["version"] != item["version"]:
        target["name"] = ""
        if item["kind"] == "plugin":
            title = db.execute("SELECT name FROM galpi_plugin_versions WHERE plugin=? AND version=?",
                               (item["id"], int(target["version"]))).fetchone()
            if title:
                target["name"] = title[0]
        elif item["kind"] == "skill":
            title = db.execute("SELECT title FROM galpi_market_skills WHERE skill=? AND version=?",
                               (item["id"], target["version"])).fetchone()
            if title:
                target["name"] = title[0]
    return log(db, uid, action, target, reason)


def history(db, *, offset=0, until=2**63-1):
    # The full event ID is a short-lived inspection receipt, never a list field.
    return [dict(id=r["id"][:12], actor=r["actor"], action=r["action"], kind=r["kind"],
                 name=r["name"], source=r["source"], version=r["version"], scope=r["scope"],
                 **({"handover":r["handover"]} if r["handover"] else {}), created=r["created"] / 1_000_000, reason=r["reason"], feedback=r["feedback"])
            for r in db.execute("""SELECT e.id,e.created,e.action,e.kind,e.name,e.source,
                e.version,e.scope,e.reason,e.feedback,CASE WHEN t.event IS NOT NULL THEN
                coalesce(a1.display_name,'이전 계정')||' · '||left(t.previous_owner,8)||' → '||
                coalesce(a2.display_name,'이전 계정')||' · '||left(t.successor,8) END AS handover,coalesce(nullif(a.display_name,''),'이전 계정') AS actor
                FROM galpi_market_events e LEFT JOIN galpi_accounts a ON a.workspace=e.actor
                LEFT JOIN galpi_market_transfers t ON t.event=e.id
                LEFT JOIN galpi_accounts a1 ON a1.workspace=t.previous_owner
                LEFT JOIN galpi_accounts a2 ON a2.workspace=t.successor
                WHERE (?=1 OR e.kind<>'bundle') AND e.created<=? ORDER BY e.created DESC,e.id LIMIT 200 OFFSET ?""",
                (int(store.bundles_enabled()),until,offset))]


def editions(db):
    # Never enumerate a private app or an unsubmitted update. Include an older
    # release still installed by a peer, even when a newer one is on the market.
    return [dict(kind="plugin", id=r["plugin"], version=str(r["version"]), name=r["name"],
                 author=r["display_name"], mode=r["kind"], permissions=r["permissions"],
                 direct=r["direct"], market=r["market"], blocked=r["active"],
                 revision=r["revision"], reason=r["reason"])
            for r in db.execute("""WITH versions AS (
                SELECT v.plugin,v.version,v.name,v.kind,v.permissions,a.display_name,
                  coalesce(b.active,false) AS active,coalesce(b.revision,0) AS revision,
                  coalesce(b.reason,'') AS reason,
                  (v.version=p.latest AND (cardinality(p.recipients)>0 OR cardinality(p.organizations)>0))
                  AS direct, coalesce(v.version::text IN (m.version,m.plugin_review->>'version'),false)
                  AS market, EXISTS (SELECT 1 FROM galpi_plugin_history h
                      WHERE h.plugin=p.id AND h.version=v.version AND h.account<>p.owner) AS distributed
                FROM galpi_plugin_versions v JOIN galpi_plugins p ON v.plugin=p.id
                JOIN galpi_accounts a ON a.workspace=p.owner
                LEFT JOIN galpi_market m ON m.kind='plugin' AND m.source=p.id AND m.owner=p.owner
                LEFT JOIN galpi_market_blocks b ON b.plugin=p.id AND b.version=v.version)
              SELECT * FROM versions WHERE direct OR market OR distributed OR active IS TRUE
              ORDER BY active DESC,name,plugin,version DESC""")]


def control(db, uid, payload, data):
    item = next((i for i in payload["editions"] if i["id"] == data.get("id")
                 and i["version"] == data.get("version")), None)
    if not item or data.get("kind") != "plugin":
        raise Problem("공유되거나 게시된 플러그인 버전을 선택하세요.", 403)
    active = data["action"] == "market.block"
    reason = note(data, required=True)
    if type(data.get("revision")) is not int or data["revision"] != item["revision"] or item["blocked"] == active:
        raise Problem(STALE, 409)
    key, version = item["id"], int(item["version"])
    row = db.execute("""INSERT INTO galpi_market_blocks(plugin,version,active,revision,reason)
        VALUES(?,?,?=1,1,?) ON CONFLICT(plugin,version) DO UPDATE
        SET active=excluded.active,revision=galpi_market_blocks.revision+1,reason=excluded.reason
        WHERE galpi_market_blocks.revision=? RETURNING revision""",
        (key, version, int(active), reason, item["revision"])).fetchone()
    if not row:
        raise Problem(STALE, 409)
    if active:
        # Expire active grants across workers, without rotating work_key or data_key.
        db.execute("""UPDATE galpi_plugin_installs SET grant_key=
            (CASE WHEN left(grant_key,7)='market.' THEN 'market.' ELSE '' END)||gen_random_uuid()::text
            WHERE plugin=? AND version=?""", (key, version))
    db.execute("""UPDATE galpi_market SET revision=revision+1 WHERE kind='plugin' AND source=?
        AND (version=? OR plugin_review->>'version'=?)""", (key, str(version), str(version)))
    event = store.log_event(db, uid, "긴급 차단" if active else "차단 해제", "plugin", key, version,
                            item["name"], "모든 실행 경로", reason, revision=row[0])
    market_inbox.deliver(db,event,block=True)


def check_preview(db, key, version, revision):
    if not db.execute("""SELECT 1 FROM galpi_market m JOIN galpi_plugins p
            ON p.id=m.source AND p.owner=m.owner
            WHERE kind='plugin' AND source=? AND revision=? AND status IN ('pending','public')
            AND coalesce(plugin_review->>'version',version)=?
            AND coalesce(plugin_review->>'status',status) IN ('pending','public')
            AND NOT EXISTS(SELECT 1 FROM settings WHERE name='work.suspended.'||p.owner AND value='1')""",
            (key, revision, str(version))).fetchone() or store.blocked(db, key, version):
        raise HTTPException(403, STALE)


def require_inspection(db, uid, item, data):
    token = data.get("reviewToken")
    if not isinstance(token, str) or len(token)!=36 or not db.execute("""SELECT 1 FROM galpi_market_events
            WHERE id=? AND actor=? AND action='검수 열람' AND kind=? AND source=? AND version=?
            AND revision=? AND created>=? AND created>coalesce((
                SELECT max(created) FROM galpi_market_events WHERE kind='policy'
                AND (action='복구 확인' OR (action='권한 변경' AND source=?))),0)""",
                (token, uid, item["kind"], item["id"], item["version"],
                 item["revision"], (now()-1800)*1_000_000,uid)).fetchone():
        raise Problem("현재 신청 버전의 검수 자료를 열고 확인한 뒤 승인하세요.", 409)


def _page(text, offset):
    return dict(text=text[offset:offset+PAGE], next=offset+PAGE if len(text)>offset+PAGE else None)


def _material_page(db, asset, offset):
    # Join only the requested window (plus one lookahead character), never
    # the full document. A single newline separates consecutive blocks.
    return db.execute("""WITH parts AS (
        SELECT n,body FROM blocks WHERE source=? UNION ALL
        SELECT n,body FROM galpi_skill_passages WHERE material=?),
        spans AS (
          SELECT n,body || CASE WHEN lead(n) OVER w IS NULL THEN '' ELSE chr(10) END AS piece,
                 sum(length(body)+1) OVER w - length(body)-1 AS pos
          FROM parts WINDOW w AS (ORDER BY n)),
        bounds AS (SELECT ?::bigint AS lo, ?::bigint AS hi)
        SELECT coalesce(string_agg(substr(piece, greatest(0,lo-pos)::int+1,
               (hi-greatest(lo,pos))::int),'' ORDER BY n)
               FILTER (WHERE pos<hi AND pos+length(piece)>lo),''),
               coalesce(sum(octet_length(piece)),0)
        FROM spans CROSS JOIN bounds""",
        (asset["source"], asset["material"], offset, offset+PAGE+1)).fetchone()


def _skill(db, item, index, offset) -> dict:
    key = item["id"]
    row, assets = skill_versions.read(db,key,item["version"])
    if not row or any(not a["available"] for a in assets):
        raise Problem(STALE, 409)
    prompt = row["prompt"]
    if len(assets) != len(item["materials"]):
        raise Problem(STALE, 409)
    files = []
    warnings = [f"지침 {i}행 · {label} 포함 가능성" for label, i in plugin_compat.signals(prompt)]
    for i, a in enumerate(assets):
        if index is not None and index != i:
            continue
        text, size = _material_page(db, a, offset)
        if index is not None:
            return dict(text=text[:PAGE], next=offset+PAGE if len(text)>PAGE else None)
        role = {"example":"모범 사례", "template":"출력 서식", "knowledge":"지식 자료"}[a["role"]]
        files.append(dict(name=a["name"], role=role, size=size, text=True))
        warnings.extend(f'{a["name"]} {n}행 · {label} 포함 가능성' for label, n in plugin_compat.signals(text))
        if len(text)>PAGE:
            warnings.append(a["name"] + " · 첫 구간만 자동 점검했습니다. 뒷부분도 확인하세요.")
    if index is not None:
        raise Problem(STALE, 409)
    import json
    from .onedit import skill_form
    form = json.loads(row.get("meta") or "{}").get("sharedForm")
    details = {}
    if form:
        try:
            raw, mapping = skill_form.read(db, key, form)
            details["sharedForm"] = skill_form.review_copy(raw, mapping)
        except HTTPException as exc:
            raise Problem("공유용 서식 사본을 검사할 수 없습니다.", 409) from exc
        warnings.append("공유용 HWPX의 고정 문구·그림·입력 위치에 공개할 수 없는 정보가 남지 않았는지 확인하세요.")
    return dict(instructions=prompt, files=files, warnings=warnings, canPreview=False, **details,
                summary="게시할 지침과 선택한 자료의 추출문입니다. 개인 대화와 제작 근거는 제외됩니다.")


def _plugin(registry, db, name, uid, item, index, offset, preview) -> dict:
    key, version = item["id"], int(item["version"])
    r = db.execute("""SELECT kind,notes,address,content FROM galpi_plugin_versions
                    WHERE plugin=? AND version=?""", (key, version)).fetchone()
    if not r:
        raise Problem(STALE, 409)
    if r["kind"] == "url":
        if index is not None or preview:
            raise Problem("내부 서비스는 별도 연결 시험에서 확인하세요.")
        return dict(instructions=r["notes"], files=[], canPreview=False, warnings=[],
                    summary="내부 서비스 · " + r["address"] + " · 실행 계정의 권한과 별도 연결 시험을 확인하세요.")
    try:
        package = plugin_package.files(None, r["kind"], bytes(r["content"]))
    except ValueError:
        raise Problem("신청한 패키지를 읽을 수 없습니다.", 409) from None
    if preview:
        return registry.site.plugins.review_preview(name, uid, key, version, item["revision"], package)
    if index is not None:
        if index >= len(package):
            raise Problem(STALE, 409)
        path = sorted(package)[index]
        if not path.lower().endswith(plugin_compat.REVIEW_TEXT):
            raise Problem("텍스트 파일을 선택하세요.")
        return _page(package[path].decode("utf-8", errors="replace"), offset)
    warnings = [f'{w["file"]} {w["line"]}행 · {w["reason"]} {w["fix"]}'
                for w in plugin_compat.inspect_files(package, sharing=True)]
    files = []
    for path, body in sorted(package.items()):
        text = path.lower().endswith(plugin_compat.REVIEW_TEXT)
        files.append(dict(name=path, role="앱 파일", size=len(body), text=text))
    result: dict = dict(instructions=r["notes"], files=files, warnings=warnings, canPreview=True,
                summary="정적 앱 전체가 공유됩니다. 민감정보 점검은 텍스트 파일별 앞 128 KiB, 합계 2 MiB까지입니다. "
                        "동적 코드와 이미지도 확인하세요. 미리보기에는 온AI 연계 권한이 없습니다.")
    if item.get("live"):
        result["comparison"] = market_diff.compare(db,item,package=package)
    return result


def inspect(registry, db, name, uid, item, data):
    if not item.get("inspectable"):
        raise Problem("검수 가능한 신청 또는 게시 버전을 선택하세요.", 403)
    index = data.get("file")
    offset = data.get("offset", 0)
    if ((index is not None and (type(index) is not int or index<0))
            or type(offset) is not int or not 0 <= offset < 2**31-1):
        raise Problem("자료와 구간을 다시 선택하세요.")
    preview = data.get("preview") is True
    if preview or index is not None:
        require_inspection(db, uid, item, data)
    if item["kind"] == "skill":
        if preview:
            raise Problem("플러그인만 실행할 수 있습니다.")
        result = _skill(db, item, index, offset if index is not None else 0)
    else:
        result = _plugin(registry, db, name, uid, item, index, offset, preview)
    if index is None and not preview:
        if item.get("live") and "comparison" not in result:
            result["comparison"] = market_diff.compare(db,item)
        result["reviewToken"] = log(db, uid, "검수 열람", item)
    return result
