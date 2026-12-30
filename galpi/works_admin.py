"""Institution-scoped WORKS controls. The browser can select only pre-approved bindings."""
import json
import secrets

from .backend.store import digest, dump, now
from .connector_control import _audit, _events, _org
from .connectors import Problem, _all
from . import works_government as gov

STALE = "설정이 바뀌었거나 시험이 만료됐습니다. 새로 조회한 뒤 다시 시험하세요."
ITEM = "정부 네이버웍스 메일"


def _load(reg, org):
    return gov.profiles(org, reg.store.works_origin, reg.organizations)


def _view(reg, db, org, old):
    error = ""
    try:
        profiles = _load(reg, org) if gov.enabled() else {}
    except gov.auth.Interrupted:
        error = gov.INVALID
        profiles = {}
    accounts = reg.options(db)["accounts"]
    options = [dict(ref=p.ref, environment=p.environment, api=p.mail_url.removesuffix("/users/"),
                    token=p.token_url, allowed=p.allowed, ca=bool(p.trust),
                    users={uid: accounts[uid] for uid, _ in p.members if uid in accounts})
               for p in profiles.values()]
    clova = [dict(name=i["name"], enabled=i["enabled"] and reg.configuration.permitted(i),
                  verified=bool(i.get("_verified_at")))
             for i in _all(db) if i.get("_org")==org and i.get("_clovanote")]
    active = profiles.get(old.get("ref"))
    linked = db.execute("""SELECT COUNT(*) FROM collection_works_grants
                          WHERE environment LIKE ? AND sealed IS NOT NULL""",
                        (gov.namespace_prefix(org)+"%",)).fetchone()[0]
    return dict(org=org, linked=linked, revision=old["revision"], enabled=old["enabled"],
                blocked=old["enabled"] and (not active or active.stamp != old["stamp"]),
                ref=old.get("ref"), permissions=old.get("permissions", []), users=old.get("users", []),
                error=error, profiles=options, clova=clova, audit=_events(db,org))


def _draft(reg, db, org, data):
    try:
        profile = _load(reg, org)[data["ref"]]
        users = data["users"]
        permissions = data["permissions"]
        if (not isinstance(users,list) or not users or len(users) != len(set(users))
                or not set(users) <= dict(profile.members).keys() & reg.options(db)["accounts"].keys()
                or not isinstance(permissions,list) or "mail.read" not in permissions
                or len(permissions) != len(set(permissions)) or not set(permissions) <= set(profile.allowed)):
            raise ValueError
        return profile, dict(ref=profile.ref, permissions=sorted(permissions), users=sorted(users),
                             stamp=profile.stamp, enabled=True, revision=data["revision"]+1)
    except (KeyError, TypeError, ValueError, gov.auth.Interrupted):
        raise Problem(gov.INVALID) from None


def _save(db, org, new):
    db.execute("DELETE FROM collection_works_grants WHERE environment LIKE ?", (gov.namespace_prefix(org)+"%",))
    db.execute("""INSERT INTO settings(name,value) VALUES(?,?)
                  ON CONFLICT(name) DO UPDATE SET value=excluded.value""",
               ("works.gov."+digest(org.encode()), dump(new)))


def admin(reg, name, uid, data):
    if reg.network.allow_public or reg.configuration.internet_defaults:
        raise Problem("폐쇄망 설정을 확인하세요.", 403)
    action = data["action"]
    owner = "works:" + digest(dump([name,uid]).encode())
    failure = None
    with reg.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        org = _org(reg,db,name,uid)
        old = gov.current(db,org)
        if action == "works.list":
            return _view(reg,db,org,old)
        key = digest(org.encode())
        item = dict(id=key, name=ITEM, revision=old["revision"])
        if action == "works.test":
            db.execute("DELETE FROM galpi_connector_results WHERE owner=?", (owner,))
        try:
            if type(data.get("revision")) is not int or data["revision"] != old["revision"]:
                raise Problem(STALE,409)
            if action == "works.pause" and old["enabled"] and data.keys() == {"action","revision"}:
                new = dict(old, enabled=False, revision=old["revision"]+1)
                _save(db, org, new)
                _audit(db,uid,org,"중지",dict(item,revision=new["revision"]),"개인 연결 해제")
                return dict(ok=True)
            allowed = {"action","revision","ref","permissions","users"}
            if action == "works.apply":
                allowed.add("proof")
            if data.keys() != allowed or action not in ("works.test","works.apply"):
                raise Problem(gov.INVALID)
            profile, draft = _draft(reg,db,org,data)
            signature = digest(json.dumps(draft,sort_keys=True).encode())
            if action == "works.apply":
                if not isinstance(data["proof"],str) or not db.execute("""DELETE FROM galpi_connector_results
                    WHERE token=? AND owner=? AND connector=? AND expires>? AND payload=? RETURNING token""",
                    (data["proof"],owner,key,now(),signature)).fetchone():
                    raise Problem(STALE,409)
                _save(db,org,draft)
                detail = f'{profile.environment} · {len(draft["users"])}명 · ' + ", ".join(draft["permissions"])
                _audit(db,uid,org,"적용",dict(item,revision=draft["revision"]),detail)
                return dict(ok=True)
            token = "works:" + secrets.token_hex(24)
            db.execute("""INSERT INTO galpi_connector_results
                (token,connector,revision,owner,workspace,model,epoch,expires,payload)
                VALUES(?,?,?,?,'','',0,?,'pending')""", (token,key,old["revision"],owner,now()+300))
        except Problem as exc:
            failure = exc
            _audit(db,uid,org,"거부",item,"권한·설정·시험 유효성 확인 필요")
    if failure:
        raise failure
    message = ""
    try:
        gov.diagnose(profile)
    except gov.auth.Interrupted as exc:
        message = str(exc)
    with reg.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if (_org(reg,db,name,uid) != org or gov.current(db, org) != old
                or _draft(reg,db,org,data)[1] != draft):
            raise Problem(STALE,409)
        if not db.execute("""UPDATE galpi_connector_results SET payload=? WHERE token=? AND owner=?
                          AND payload='pending' AND expires>?""",
                          ("failed" if message else signature,token,owner,now())).rowcount:
            raise Problem(STALE,409)
        detail = message or "서명 및 인증·API TLS 경로 확인 · 개인 메일 미조회"
        _audit(db,uid,org,"시험 실패" if message else "시험 성공",item,detail)
        return dict(ok=not message, message=detail, proof="" if message else token, audit=_events(db,org))
