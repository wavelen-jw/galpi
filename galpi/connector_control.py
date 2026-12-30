"""Institution-scoped operator drafts. No browser supplied secrets, hosts or provider identities."""
import json
from dataclasses import dataclass, field
import re
import secrets

import httpx

from . import clovanote_source, connector_ca as ca, connector_logins, market_access, tool_market_store
from .backend.store import digest, dump, now
from .connector_config import _credential
from .institution_oidc import Denied, Unavailable

TTL = 600
STALE = "시험한 설정이 변경되었거나 만료됐습니다. 다시 시험하세요."


@dataclass(frozen=True)
class Profile:
    public: dict
    stamp: str
    headers: dict = field(repr=False)


def profiles(config, entries):
    """Only the trusted installation may pair a credential and an exact route."""
    result = {}
    if not isinstance(entries, list) or (entries and (config.internet_defaults or config.network.allow_public)):
        raise ValueError
    for row in entries:
        if not isinstance(row, dict) or row.keys() - {
            "ref", "org", "kind", "endpoint", "oauth", "auth", "secret_file", "header", "tools"
        }:
            raise ValueError
        ref, org, kind, url = (row[k] for k in ("ref", "org", "kind", "endpoint"))
        if (not re.fullmatch("[a-z][a-z0-9_-]{0,63}", ref) or ref in result
                or not isinstance(org, str) or not org.strip() or org.strip() != org or not org.isprintable() or len(org) > 128
                or kind not in ("clovanote", "get", "mcp") or not config.network.internal(url)):
            raise ValueError
        auth = row.get("auth", "none")
        header = row.get("header", "")
        tools = row.get("tools", [])
        if (not isinstance(header, str) or auth not in ("none", "header", "bearer") or bool(header) != (auth == "header")
                or not isinstance(tools, list) or (kind == "mcp") != bool(tools)
                or any(not isinstance(x, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", x) for x in tools)):
            raise ValueError
        if kind == "clovanote":
            if (auth != "none" or "secret_file" in row or not isinstance(row.get("oauth"), str)
                    or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}",row["oauth"])):
                raise ValueError
        elif "oauth" in row or "{" in url or "}" in url:
            raise ValueError
        headers, version = _credential(config.directory, row, dict(auth=auth, header=header), track_replacement=True)
        public = dict(ref=ref, org=org, kind=kind, endpoint=url, auth=auth, header=header,
                      oauth=row.get("oauth", ""), tools=tools)
        stamp = digest(dump([public, version, config.network.fingerprint(url)]).encode())
        result[ref] = Profile(public, stamp, headers)
    return result


def permitted(config, item):
    profile = config.admin_profiles.get(item["_profile"])
    if not profile or not ca.valid(item) or item.get("_profile_stamp") != profile.stamp:
        return False
    p = profile.public
    if item["endpoint"] != p["endpoint"] or item["_org"] != p["org"]:
        return False
    if p["kind"] == "clovanote":
        return (item.get("oauth") == p["oauth"] and item.get("_clovanote")
                and item["_pins"] == [config.network.fingerprint(s) for s in item["_paths"].values()])
    return (item["kind"] == p["kind"] and item["auth"] == p["auth"] and item["header"] == p["header"]
            and (p["kind"] != "mcp" or item["search_tool"] in p["tools"]))


def _org(reg, db, name, uid):
    from .connectors import Problem
    reg._admin(db, name, uid)
    org = reg.organizations.get(uid)
    if not org or market_access.role(reg, db, uid) != "root" or market_access.recovering(db):
        raise Problem("기관 관리자 권한을 확인하세요.", 403)
    return org


def _public(item):
    return dict(id=item["id"], revision=item["revision"], name=item["name"], models=item["models"],
                endpoint=item["endpoint"], org=item["_org"], profile=item["_profile"],
                workspaceId=item.get("_clovanote", ""), search_param=item["search_param"],
                search_tool=item["search_tool"], users=item["users"], enabled=item["enabled"],
                verified=item.get("_verified_at", 0), tested=item["checked_at"])


def state(reg, db, org):
    from .connectors import _all
    opts = reg.options(db)
    profiles = [dict(p.public, installed=ca.installed(reg.network, p.public["endpoint"]))
                for p in reg.configuration.admin_profiles.values() if p.public["org"] == org]
    items = [dict(_public(i), **ca.describe(reg, i), blocked=not reg.configuration.permitted(i))
             for i in _all(db) if i.get("_org") == org]
    from .connector_install import summary
    installation = summary(reg.configuration, reg.site.institution, reg.provider, reg.organizations, org)
    return dict(org=org, warningSeconds=ca.WARNING, serverTime=now(), installation=installation, profiles=profiles, items=items, audit=_events(db,org), models=opts["models"],
                accounts={k:v for k,v in opts["accounts"].items() if reg.organizations.get(k) == org})


def _events(db,org):
    return [dict(at=t//1000000, action=a, name=n, revision=v, detail=d)
             for t,a,n,v,d in db.execute("""SELECT created,action,name,version,reason FROM galpi_market_events
                WHERE kind='connector' AND scope=? AND action LIKE '기관 연결%'
                ORDER BY created DESC,id DESC LIMIT 20""", (org,))]



def _candidate(reg, db, org, raw):
    from .connectors import Problem, _validate
    if not isinstance(raw, dict) or raw.keys() - {"trust"} != {
        "name", "profile", "org", "endpoint", "models", "users", "workspaceId", "search_param", "search_tool"
    } or not isinstance(raw.get("profile"), str):
        raise Problem("설정 항목을 확인하세요.")
    profile = reg.configuration.admin_profiles.get(raw["profile"])
    if not profile or raw["org"] != org or profile.public["org"] != org or raw["endpoint"] != profile.public["endpoint"]:
        raise Problem("이 기관에서 승인한 주소와 인증 참조를 선택하세요.", 403)
    p = profile.public
    clova = p["kind"] == "clovanote"
    spec: dict = dict(name=raw["name"], kind="get" if clova else p["kind"], endpoint=p["endpoint"],
                auth=p["auth"], header=p["header"], audience="selected", orgs=[org],
                models=raw["models"], search_param=raw["search_param"], search_tool=raw["search_tool"])
    if clova:
        if not reg.provider or raw["search_param"] or raw["search_tool"]:
            raise Problem("기관 인증 프로필을 확인하세요.")
        spec.update(oauth=p["oauth"], auth="bearer", personal=True, clovanote_workspace=raw["workspaceId"])
    elif raw["workspaceId"] or (p["kind"] == "get" and raw["search_tool"]) or (
            p["kind"] == "mcp" and raw["search_tool"] not in p["tools"]):
        raise Problem("자료원의 조회 항목을 확인하세요.")
    opts = reg.options(db)
    users = raw["users"]
    if not isinstance(users, list) or len(users)>len(opts["accounts"]) or any(not isinstance(u,str) or u not in opts["accounts"]
                                          or reg.organizations.get(u) != org for u in users):
        raise Problem("해당 기관의 사용자만 지정할 수 있습니다.", 403)
    item = _validate(spec, opts, reg.network, managed=True)
    if clova:
        try:
            clovanote_source.configure(item, spec, reg.provider.resources[p["oauth"]], reg.network)
        except (ValueError, KeyError, TypeError):
            raise Problem("클로바노트 경로와 workspaceId를 확인하세요.") from None
    if users:
        item.update(orgs=[], users=sorted(set(users)))
    if "trust" in raw and not isinstance(raw["trust"], dict):
        raise Problem("사용할 CA를 선택하세요.")
    item["_ca"] = ca.selection(reg.network, p["endpoint"], raw.get("trust"))
    item.update(_org=org, _profile=p["ref"], _profile_stamp=profile.stamp, has_secret=bool(profile.headers))
    return item


def _trial(reg, item, query, stages):
    """Never impersonate a member. OPTIONS has no credentials, subject or response body."""
    from .connectors import Problem, _LIMIT, _query
    if item.get("_clovanote"):
        if not _LIMIT.acquire(blocking=False):
            raise Problem("다른 시험이 끝난 후 다시 시도하세요.")
        try:
            keys = reg.provider.request("jwks").get("keys")
            if not isinstance(keys,list) or not any(isinstance(k,dict) and k.get("kty")=="RSA"
                    and k.get("kid") and k.get("n") and k.get("e") for k in keys):
                raise Unavailable
            stages.append("기관 인증 공개키 확인")
            url = item["endpoint"]
            transport = ca.transport(reg, item, url)
            from .connector_network import _PinnedTransport
            if isinstance(transport, _PinnedTransport):
                transport.diagnostic = True
            with httpx.Client(transport=transport, trust_env=False, timeout=5, follow_redirects=False) as client:
                with client.stream("OPTIONS", url) as response:
                    if response.status_code not in (200, 204):
                        raise Unavailable
            stages.append("API 경로 응답 확인 · 본인 동의와 내 노트 조회는 별도")
        except (Denied, Unavailable, ValueError, httpx.HTTPError, OSError):
            raise Problem("기관 인증 응답을 확인하세요." if len(stages)==1 else "서버 인증서와 API의 OPTIONS 응답을 확인하세요.", 502) from None
        finally:
            _LIMIT.release()
    else:
        rows, error = reg._remote(item, "search", _query({"query":query}, item))
        if error or not rows:
            raise Problem("검색 응답을 확인할 수 없습니다. 서버 인증서·주소·인증 참조·검색 조건을 확인하세요.", 502)
        stages.extend(["API 인증 및 요청 성공" if item["has_secret"] else "API 요청 성공",
                       "검색 응답 형식 확인 · 원문 비공개"])


def _audit(db, uid, org, action, item, detail):
    tool_market_store.log_event(db, uid, "기관 연결 "+action, "connector", item.get("id",""),
                                item.get("revision",0), item.get("name","설정"), org, detail)


def _base(reg, db, name, uid, data):
    from .connectors import Problem, _current
    org = _org(reg,db,name,uid)
    if ("id" in data) != ("revision" in data) or ("id" in data and not data["id"]):
        raise Problem(STALE,409)
    old = _current(db,data) if data.get("id") else {}
    if old and old.get("_org") != org:
        raise Problem("해당 기관의 설정만 변경할 수 있습니다.",403)
    return org, old


def admin(reg, name, uid, data):
    from .connectors import Problem
    action = data["action"]
    subject = "admin:" + digest(dump([name, uid]).encode())
    token = ""
    stages = []
    failure = None
    with reg.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        org, old = _base(reg,db,name,uid,data)
        if action == "office.list":
            return state(reg,db,org)
        if action == "office.history" and old:
            return dict(items=ca.history(db, org, old))
        if action == "office.restore" and old:
            cfg = ca.restore(db, reg, org, old, data.get("version"))
            candidate = _candidate(reg, db, org, cfg)
            return dict(config=cfg, **ca.describe(reg, candidate))
        if action == "office.inspect":
            # Preview is read-only. No network request or unvalidated material in the DB.
            info = ca.parse(data.get("pem"))
            return dict(certificates=info["certificates"])
        if action == "office.pause" and old:
            paused = dict(old, enabled=False, tested=False, revision=old["revision"]+1, _verified_at=0)
            return _publish(reg, db, uid, org, paused, "중지")
        if action not in ("office.test", "office.apply"):
            raise Problem("지원하지 않는 작업입니다.")
        key = old.get("id", "")
        # This namespace cannot match any member selection (32 hex characters).
        if action == "office.test":
            db.execute("DELETE FROM galpi_connector_results WHERE owner=? AND connector=?", (subject,key))
        try:
            allowed = {"config", "action", "id", "revision", "proof" if action == "office.apply" else "query"}
            if data.keys() - allowed:
                raise Problem("등록할 수 없는 설정 항목입니다.")
            config = data.get("config")
            if (old.get("_ca") and reg.network.internal(old["endpoint"])
                    and old["_ca"]["mode"] != reg.network.binding(old["endpoint"])[1]
                    and (not isinstance(config, dict) or "trust" not in config)):
                raise Problem("등록한 신뢰 설정을 확인하세요.")
            item = _candidate(reg,db,org,config)
            signature = digest(json.dumps([data["config"],item,old.get("revision",0)],sort_keys=True).encode())
            if action == "office.test":
                # Supersede an earlier test for this draft even when the network replies out of order.
                token = "test:" + secrets.token_hex(24)
                db.execute("""INSERT INTO galpi_connector_results
                    (token,connector,revision,owner,workspace,model,epoch,expires,payload)
                    VALUES(?,?,?,?,'','',0,?,'pending')""", (token,key,old.get("revision",0),subject,now()+TTL))
            if action == "office.apply":
                proof = data.get("proof")
                if not isinstance(proof,str) or not re.fullmatch(r"test:[0-9a-f]{48}",proof):
                    raise Problem(STALE,409)
                row = db.execute("""DELETE FROM galpi_connector_results WHERE owner=? AND token=? AND connector=?
                    AND expires>? AND payload=? RETURNING expires""", (subject,proof,key,now(),signature)).fetchone()
                if not row:
                    raise Problem(STALE,409)
                key = key or secrets.token_hex(16)
                item.update(id=key, revision=old.get("revision",0)+1, checked_at=row[0]-TTL,
                            enabled=True, tested=True, error="")
                ca.remember(db, reg, old)
                return _publish(reg, db, uid, org, item, "적용")
        except Problem as exc:
            failure = exc
            _audit(db,uid,org,"적용 거부" if action=="office.apply" else "시험 거부",old,"설정 확인 필요")
    if failure:
        raise failure
    stages.append("기관·모델·승인 경로 확인")
    try:
        _trial(reg,item,data.get("query",""),stages)
    except Problem as exc:
        failure = exc
    with reg.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        org2, base = _base(reg,db,name,uid,data)
        if org2 != org or _candidate(reg,db,org2,data["config"]) != item:
            raise Problem(STALE,409)
        if failure:
            db.execute("DELETE FROM galpi_connector_results WHERE token=? AND owner=?", (token,subject))
            _audit(db,uid,org,"시험 실패",dict(item,id=key,revision=base.get("revision",0)),str(failure))
            return dict(ok=False, stages=stages, message=str(failure), audit=_events(db,org))
        expires = now()+TTL
        if not db.execute("""UPDATE galpi_connector_results SET payload=?,expires=?
            WHERE owner=? AND token=? AND payload='pending' AND expires>?""",
            (signature,expires,subject,token,now())).rowcount:
            raise Problem(STALE,409)
        _audit(db,uid,org,"시험 성공",dict(item,id=key,revision=base.get("revision",0)),stages[-1])
        return dict(ok=True, stages=stages, proof=token, expires=expires, audit=_events(db,org))


def _publish(reg, db, uid, org, item, action):
    from .connectors import _save
    _save(db,item)
    db.execute("DELETE FROM galpi_connector_results WHERE connector=?", (item["id"],))
    connector_logins.revoke(db,item["id"])
    detail = "버전 변경 · 기존 개인 위임 해제" if item.get("personal") else "버전 변경"
    trust = ca.current(reg, item)
    detail += " · " + ca.LABELS[trust["mode"]]
    if trust["mode"] == "pem":
        detail += " · SHA-256 " + item["_ca"]["certificates"][0]["fingerprint"]
    _audit(db, uid, org, action, item, detail)
    return dict(id=item["id"], revision=item["revision"], enabled=item["enabled"])
