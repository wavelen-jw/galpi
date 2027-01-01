"""Market joins are optional on existing member schemas until the SQL upgrade."""
import os
from time import time_ns

from .backend.store import now
from . import native_plugins


PUBLISHER = "galpi-publisher"  # No email address, login, personal workspace or direct grants.
PUBLISHER_NAME = "행정안전부 정준우"


def publisher_name(workspace, display_name):
    # The service account predates market attribution. Keep its identity and all
    # member profiles intact, including copies of a service-published skill.
    return PUBLISHER_NAME if workspace == PUBLISHER else display_name or "사용자"


_CONNECTOR_LISTINGS = {
    "law": ("법령·제도", ["법제처", "법령", "조문"],
            "‘행정절차법’을 검색해 시행일을 확인하고 원하는 시행본을 골라 제1조를 조회하세요."),
    "law-cases": ("법령·제도", ["판례", "판결문"],
                  "‘부당해고’를 검색하고 사건번호를 확인한 뒤 판결문을 열어 보세요."),
    "law-interpretations": ("법령·제도", ["법제처", "법령해석례", "회답"],
                            "‘지방자치법’을 검색해 관련 안건을 선택하고 법제처의 회답과 이유를 확인하세요."),
    "public-data": ("데이터 분석", ["공공데이터포털", "파일데이터", "OpenAPI", "표준데이터"],
                    "‘공영주차장’을 검색해 필요한 지역의 자료를 고르고 제공기관과 이용 방법을 확인하세요."),
    "kosis-search": ("데이터 분석", ["KOSIS", "통계표", "국가통계포털"],
                     "‘주민등록인구’를 검색해 통계표의 수록 기간과 기관 코드, 통계표 ID를 확인하세요."),
    "kosis-data": ("데이터 분석", ["KOSIS", "통계값", "집계"],
                   "서울과 부산의 인구를 비교하려면 기관 코드 101, 통계표 ID DT_1B040A3, 항목 코드 T20, "
                   "분류 1 코드 11+26, 주기 Y, 시작 시점 2023, 종료 시점 2024를 입력하세요."),
}


# Present short tasks only for unchanged starter examples. Keep the exact
# published text for search, review and the optional input instructions.
_TASKS = {
    "law": "행정절차법 제1조와 시행일 확인하기",
    "law-cases": "부당해고 관련 판결문 찾기",
    "law-interpretations": "지방자치법에 대한 법제처 해석 찾기",
    "public-data": "지역별 공영주차장 자료 찾기",
    "kosis-search": "주민등록인구 통계표와 수록 기간 찾기",
    "kosis-data": "2023~2024년 서울과 부산 인구 비교하기",
}


def example_task(template, example):
    if template in _TASKS and example == _CONNECTOR_LISTINGS[template][2]:
        return _TASKS[template]
    return example


def bundles_enabled() -> bool:
    return os.getenv("GALPI_TOOL_BUNDLES") == "1"


def ready(db):
    if not hasattr(db, "require_tables"):
        return False
    return bool(db.execute("SELECT to_regclass('galpi_market') IS NOT NULL").fetchone()[0])


def ensure_publisher(db):
    # Provisioning may precede the first member login and starter skill import.
    db.execute("""INSERT INTO galpi_accounts(email,workspace,display_name,verifier,created,signup_browser,first_login)
        VALUES('!galpi-publisher',?,'온AI 베타','!',?,'',NULL) ON CONFLICT(workspace) DO NOTHING""", (PUBLISHER, now()))


def ensure_default_connectors(db, items):
    """Seed the first listing only. Operator stops, edits and edition checks survive restarts."""
    defaults = [c for c in items if c.get("_builtin") is True and c["enabled"]]
    if not defaults or not ready(db):
        return
    ensure_publisher(db)
    for c in defaults:
        field, tags, example = _CONNECTOR_LISTINGS[c["template"]]
        db.execute("""INSERT INTO galpi_market(kind,source,owner,version,revision,status,scope,org,field,tags,example,created)
            VALUES('connector',?,?,?,1,'public','all','',?,?,?,?) ON CONFLICT(kind,source) DO NOTHING""",
            (c["id"], PUBLISHER, str(c["revision"]), field, tags, example, now()))


def advance_default_connector(db, item):
    # Pausing a source revokes selections. Only a service-owned listing can
    # follow its new revision automatically. Never republish a stopped listing.
    if ready(db):
        db.execute("""UPDATE galpi_market SET version=?,revision=revision+1
            WHERE kind='connector' AND source=? AND owner=? AND status='public' AND version=?""",
            (str(item["revision"]), item["id"], PUBLISHER, str(item["revision"] - 1)))


def remove_source(db, kind, key):
    if ready(db):
        db.execute("DELETE FROM galpi_market WHERE kind=? AND source=?", (kind, key))
        if db.execute("SELECT to_regclass('galpi_market_pins') IS NOT NULL").fetchone()[0]:
            db.execute("DELETE FROM galpi_market_pins WHERE kind=? AND source=?", (kind, key))
        db.execute("DELETE FROM galpi_market_activity WHERE kind=? AND source=?", (kind, key))


def day():
    return (now() + 9 * 3600) // 86400


def record_use(db, uid, kind, key):
    if not ready(db):
        return
    db.execute("DELETE FROM galpi_market_activity WHERE day<?", (day()-29,))
    db.execute("""INSERT INTO galpi_market_activity(kind,source,account,day,uses)
        SELECT ?,?,?,?,1 WHERE EXISTS(SELECT 1 FROM galpi_accounts WHERE workspace=?)
        ON CONFLICT(kind,source,account,day) DO UPDATE SET uses=galpi_market_activity.uses+1""",
        (kind, key, uid, day(), uid))


def delivered_skills(db, owner, receipts):
    from .shared import Member
    if not isinstance(owner, Member) or not owner.startswith("@account-"):
        return
    # Accounting consumes the existing delivery receipts. A selection, a draft
    # trial, a menu impression or a failed model call is not a delivered skill.
    keys = {s["key"] for receipt in receipts
            for s in [receipt.get("writingSkill"), *receipt.get("writingSkills", [])]
            if isinstance(s, dict) and s.get("kind") in ("personal", "builtin") and s.get("key")}
    for key in keys:
        # Opening the plugin already counted it. A cover is not a second launch.
        if key not in native_plugins.FORMER_SKILLS:
            record_use(db, owner.removeprefix("@account-"), "skill", key)


def agent_state(db, uid, key):
    """Return registration and sidebar visibility, preserving explicit legacy pins."""
    removed, hidden, registered = (f"galpi.agent.{flag}.{key}.{uid}"
                                   for flag in ("removed", "hidden", "registered"))
    flags = {row[0] for row in db.execute("SELECT name FROM settings WHERE name IN (?,?,?)",
                                          (removed, hidden, registered))}
    if removed in flags:
        return False, False
    if key == "weekly-report":
        if not db.execute("SELECT to_regclass('galpi_market_pins') IS NOT NULL").fetchone()[0]:
            return registered in flags, False
        pinned = db.execute("SELECT 1 FROM galpi_market_pins WHERE account=? AND kind='agent' AND source=?",
                            (uid, key)).fetchone() is not None
        return registered in flags or pinned, pinned and hidden not in flags
    return True, hidden not in flags


def enrich(db, payload: dict, uid=None) -> dict:
    # At most five points per person, regardless of the number of button
    # presses. A return on a later day carries more weight than same-day reuse.
    # Retain operation totals for direct links, and count a member who used
    # several visible operations only once on their shared source card.
    sources = {f["id"]: i["sourceGroup"] for i in payload["items"] if i.get("sourceGroup")
               for f in i["features"]}
    today = day()
    ranks = {(r["kind"], r["source"]): r for r in db.execute("""
        WITH activity AS (
          SELECT CASE WHEN kind='skill' AND source=ANY(?::text[]) THEN 'plugin' ELSE kind END AS kind,
                 source,account,day,uses
          FROM galpi_market_activity WHERE day BETWEEN ? AND ?
          UNION ALL
          SELECT 'source',g.source_group,a.account,a.day,a.uses
          FROM unnest(?::text[],?::text[]) AS g(child,source_group)
            JOIN galpi_market_activity a ON a.kind='connector' AND a.source=g.child
          WHERE a.day BETWEEN ? AND ?
        ), by_account AS (
          SELECT kind,source,account,count(DISTINCT day) AS days,sum(uses) AS uses
          FROM activity GROUP BY kind,source,account)
        SELECT kind,source,count(*) AS users,sum(uses)::bigint AS uses,
          count(*) FILTER (WHERE days>1) AS repeaters,
          3*count(*) + count(*) FILTER (WHERE uses>1) + count(*) FILTER (WHERE days>1) AS popularity
        FROM by_account GROUP BY kind,source""",
        (list(native_plugins.FORMER_SKILLS), today-29, today, list(sources), list(sources.values()), today-29, today))}
    pins = {native_plugins.reference(r[0], r[1]) for r in db.execute(
        "SELECT kind,source FROM galpi_market_pins WHERE account=?", (uid,))} if uid else set()
    items = [*payload["items"], *payload.get("bundleConnectors", [])]
    if "detail" in payload:
        items.append(payload["detail"])
    for item in items:
        if item.get("sourceGroup"):
            key = ("source", item["sourceGroup"])
            item["pinned"] = any(("connector", f["id"]) in pins for f in item["features"])
        else:
            key = (item["kind"], item["id"])
            if item["kind"] != "agent":
                item["pinned"] = key in pins
        if r := ranks.get(key):
            item.update(users=r["users"], uses=r["uses"], popularity=r["popularity"])
        if not uid:
            item["repeaters"] = r["repeaters"] if r else 0
    payload["approval"], payload["approvalAll"] = approvals(db)
    return payload


def approvals(db) -> tuple[bool, bool]:
    # An explicitly configured legacy setting covered both audiences.
    flags = {r[0]: r[1] for r in db.execute("""SELECT name,value FROM settings
        WHERE name IN ('market.approval','market.approval_all')""")}
    org = flags.get("market.approval", "1") != "0"
    return org, flags["market.approval_all"] != "0" if "market.approval_all" in flags else org


def allow_global_sharing(db):
    return bool(db.execute(
        "SELECT 1 FROM settings WHERE name='market.allow_global_sharing' AND value='1'").fetchone())


def blocked(db, key, version):
    return bool(db.execute("SELECT 1 FROM galpi_market_blocks WHERE plugin=? AND version=? AND active IS TRUE",
                           (key, version)).fetchone())


def log_event(db, uid, action, kind, key, version, name, scope="", reason="", *, revision=0, feedback=""):
    return db.execute("""INSERT INTO galpi_market_events
        (created,actor,action,kind,source,version,revision,name,scope,reason,feedback)
        VALUES(?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (time_ns() // 1000, uid, action, kind, key, str(version), revision, name, scope, reason, feedback)).fetchone()[0]
