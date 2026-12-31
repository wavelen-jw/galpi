"""Account and institution checks shared by discovery, grant changes and execution."""
import json

from .backend.store import dump
from . import tool_market_store as store

POLICY = "market.direct_policy"
RECOVERY = "market.recovery"
MODES = ("open", "org", "market")
KINDS = ("skill", "plugin")


def recovering(db):
    return bool(db.execute("SELECT 1 FROM settings WHERE name=? AND value='1'", (RECOVERY,)).fetchone())


def policy(db):
    row = db.execute("SELECT value FROM settings WHERE name=?", (POLICY,)).fetchone()
    return json.loads(row[0]) if row else {"revision": 0, "rules": {}}


def mode(config, org, kind):
    rules = config["rules"]
    return max((rules.get(key, {}).get(kind, "open") for key in ("", org)), key=MODES.index)


def sheet_policy(db, org):
    rules=policy(db)["rules"]
    modes=("basic","warn","block")
    return max((rules.get(key,{}).get("sheet","basic") for key in ("",org)),key=modes.index)


def direct(db, orgs, uid, kind):
    """Return outbound mode and a parameterised SQL filter for the other end.

    Both endpoints must allow the share. Workspaces can include outsiders and
    membership may change after saving a share.
    """
    config = policy(db)
    org = orgs.get(uid, "")
    own = mode(config, org, kind)
    if recovering(db) or own == "market":
        return "market", dict(inclusive=True, peers=[])
    if own == "org":
        peers = [u for u, group in orgs.items() if org and group == org]
        return own, dict(inclusive=True, peers=peers)
    restricted = {k for k in config["rules"] if mode(config, k, kind) != "open"}
    excluded = [u for u, group in orgs.items() if group in restricted]
    return own, dict(inclusive=False, peers=excluded)


def permits(config, orgs, sender, peer_org, kind):
    org = orgs.get(sender, "")
    rules = (mode(config, org, kind), mode(config, peer_org, kind))
    return "market" not in rules and ("org" not in rules or bool(org and org == peer_org))


def role(registry, db, uid):
    if not uid or db.execute("SELECT 1 FROM settings WHERE name=? AND value='1'",
                              ("work.suspended." + uid,)).fetchone():
        return ""
    if registry.site.ops.admin(uid):
        return "root"
    org = registry.organizations.get(uid)
    if (not org or recovering(db) or not db.execute(
            "SELECT to_regclass('galpi_market_delegates') IS NOT NULL").fetchone()[0]):
        return ""
    row = db.execute("SELECT duty FROM galpi_market_delegates WHERE account=? AND org=?", (uid, org)).fetchone()
    return row[0] if row else ""


def scoped(row, org):
    # Expanding a local publication to the whole service needs a global review.
    return bool(org and row["scope"] == "org" and row["org"] == org and
                (not row["review"] or row["review"]["org"] == org))


def allowed_action(duty, action):
    if duty == "root":
        return True
    if duty == "manager" and action in ("market.transfer", "market.stop", "market.recommend",
                                         "market.policy", "market.formActivity"):
        return True
    return bool(duty and action in ("market.list", "market.inspect", "market.releasePreview",
                                    "market.approve", "market.reject"))


def controls(registry, db, uid, duty):
    org = registry.organizations.get(uid, "")
    options = {"duty": duty, "institution": org, "recovery": recovering(db)}
    if duty == "reviewer":
        return options
    config = policy(db)
    rules = config["rules"]
    options.update(policyRevision=config["revision"],
                   policies=rules if duty == "root" else {key: rules.get(key, {}) for key in ("", org)})
    members = {}
    for account, label in db.execute("""SELECT workspace,display_name FROM galpi_accounts
            WHERE first_login IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM settings WHERE name='work.suspended.'||workspace AND value='1')
            ORDER BY display_name,workspace"""):
        group = registry.organizations.get(account)
        if group and (duty == "root" or group == org):
            members[account] = dict(label=(label or "사용자")+" · "+account[:8], org=group)
    options["members"] = members
    if duty == "root":
        options["delegates"] = {r[0]:dict(org=r[1], duty=r[2]) for r in db.execute(
            "SELECT account,org,duty FROM galpi_market_delegates")}
    return options


def configure(registry, db, uid, payload, data, reason):
    from .connectors import Problem
    action = data["action"]
    org = data.get("org")
    if not reason:
        raise Problem("처리 사유를 입력하세요.")
    if action == "market.resume":
        if not payload["recovery"] or data.get("confirm") is not True:
            raise Problem("복원한 권한과 차단 이력을 먼저 확인하세요.", 409)
        db.execute("DELETE FROM settings WHERE name=?", (RECOVERY,))
        store.log_event(db, uid, "복구 확인", "policy", RECOVERY, "", "업무도구 재개", reason=reason)
        return
    if action == "market.delegate":
        target, duty = data.get("account"), data.get("duty")
        previous = payload["delegates"].get(target) if isinstance(target, str) else None
        if not isinstance(target, str) or duty not in ("manager", "reviewer", "") or target == uid:
            raise Problem("담당자와 역할을 확인하세요.")
        if previous != data.get("previous"):
            raise Problem("담당자가 변경되었습니다. 새로고침하세요.", 409)
        if duty:
            if (not org or payload["members"].get(target, {}).get("org") != org or registry.site.ops.admin(target)):
                raise Problem("같은 소속의 유효한 계정을 선택하세요.", 403)
            db.execute("""INSERT INTO galpi_market_delegates VALUES(?,?,?) ON CONFLICT(account)
                DO UPDATE SET org=excluded.org,duty=excluded.duty""", (target, org, duty))
        elif previous:
            org = previous["org"]
            db.execute("DELETE FROM galpi_market_delegates WHERE account=?", (target,))
        else:
            raise Problem("해제할 역할이 없습니다.")
        label = {"manager":"기관 관리자", "reviewer":"검수 담당자", "":"위임 해제"}[duty]
        store.log_event(db, uid, "권한 변경", "policy", target, "", label+" · "+target[:8], org, reason)
        return
    config = policy(db)
    if (not isinstance(org, str) or (payload["duty"] != "root" and org != payload["institution"])
            or (org and org not in payload["orgs"] and org not in config["rules"])):
        raise Problem("담당 기관을 확인하세요.", 403)
    if data.get("policyRevision") != config["revision"]:
        raise Problem("정책이 변경되었습니다. 새로고침하세요.", 409)
    rule = {k: data.get(k) for k in KINDS}
    if not all(v in MODES for v in rule.values()):
        raise Problem("직접 공유 범위를 선택하세요.")
    form=data.get("form",config["rules"].get(org,{}).get("form","inherit"))
    if form not in (*MODES,"inherit"):
        raise Problem("서식 공유 범위를 확인하세요.")
    if form!="inherit":
        rule["form"]=form
    sheet=data.get("sheet",config["rules"].get(org,{}).get("sheet","basic"))
    if sheet not in ("basic","warn","block"):
        raise Problem("표 파일 보호 범위를 확인하세요.")
    if sheet!="basic":
        rule["sheet"]=sheet
    intake=data.get("intake",config["rules"].get(org,{}).get("intake"))
    if intake is not None:
        from .form_links import DEFAULTS
        from .closed_models import SLOTS
        if isinstance(intake,dict):
            intake={"cents":DEFAULTS["cents"], **intake}
        if (not isinstance(intake,dict) or set(intake)!=set(DEFAULTS)
                or type(intake["trial"]) is not bool or intake["external"] not in ("off","member","guest")
                or intake["model"] not in ("","solar","luna","inkling",*SLOTS)
                or any(type(intake[k]) is not int or not 1<=intake[k]<=n
                       for k,n in (("minutes",1440),("people",100),("mib",8),("calls",20),("cents",100000)))):
            raise Problem("체험 및 외부 제출 정책을 확인하세요.")
        rule["intake"]=intake
    config["rules"][org] = rule
    config["revision"] += 1
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (POLICY, dump(config)))
    labels = {"open":"허용", "org":"기관 내부", "market":"마켓만"}
    form_label = {"inherit":"스킬 기준","market":"중지","open":"허용","org":"기관 내부"}[form]
    store.log_event(db, uid, "정책 변경", "policy", POLICY, "",
                    "직접 공유 · 스킬 "+labels[rule["skill"]]+" / 플러그인 "+labels[rule["plugin"]]+" / 빈 서식 "+form_label+" / 인사정보 열 "+{"basic":"기본","warn":"경고","block":"차단"}[sheet],
                    org or "모두의 행정AI 전체", reason, revision=config["revision"])
