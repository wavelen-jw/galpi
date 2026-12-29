"""Market joins are optional on existing member schemas until the SQL upgrade."""
import os
from time import time_ns

from .backend.store import now
from . import native_plugins


PUBLISHER = "galpi-publisher"  # No email address, login, personal workspace or direct grants.


def bundles_enabled() -> bool:
    return os.getenv("GALPI_TOOL_BUNDLES") == "1"


def ready(db):
    if not hasattr(db, "require_tables"):
        return False
    return bool(db.execute("SELECT to_regclass('galpi_market') IS NOT NULL").fetchone()[0])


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


def enrich(db, payload: dict, uid=None) -> dict:
    # At most five points per person, regardless of the number of button
    # presses. A return on a later day carries more weight than same-day reuse.
    ranks = {(r["kind"], r["source"]): r for r in db.execute("""
        WITH activity AS (
          SELECT CASE WHEN kind='skill' AND source=ANY(?::text[]) THEN 'plugin' ELSE kind END AS kind,
                 source,account,day,uses
          FROM galpi_market_activity WHERE day BETWEEN ? AND ?
        ), by_account AS (
          SELECT kind,source,account,count(DISTINCT day) AS days,sum(uses) AS uses
          FROM activity GROUP BY kind,source,account)
        SELECT kind,source,count(*) AS users,sum(uses)::bigint AS uses,
          count(*) FILTER (WHERE days>1) AS repeaters,
          3*count(*) + count(*) FILTER (WHERE uses>1) + count(*) FILTER (WHERE days>1) AS popularity
        FROM by_account GROUP BY kind,source""", (list(native_plugins.FORMER_SKILLS), day()-29, day()))}
    pins = {native_plugins.reference(r[0], r[1]) for r in db.execute(
        "SELECT kind,source FROM galpi_market_pins WHERE account=?", (uid,))} if uid else set()
    for item in payload["items"]:
        key = (item["kind"], item["id"])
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
