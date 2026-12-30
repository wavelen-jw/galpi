"""Short-lived portal sessions and independently revocable resource grants."""
import secrets
import time

from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, JSONResponse, Response

from . import connector_logins as logins, market_access, web_access
from .backend.store import digest, now
from .institution_oidc import CALLBACK, Denied, Unavailable

COOKIE = "__Host-galpi-oidc"
RETRY = "기관 인증 서버에 연결할 수 없습니다. 복구 후 다시 시도해 주세요."
AGAIN = "기관 인증이 만료되었거나 접근 권한이 없습니다. 다시 연결하세요."
RESOURCE_AGE = 8*3600


def _key(kind, value):
    return kind+":"+digest(value.encode())


def _insert(db, provider, key, uid, connector, expires, payload, checked=0):
    db.execute("""INSERT INTO galpi_oauth(id,account,connector,expires,sealed,checked_until)
                  VALUES(?,?,?,?,?,?)""",(key,uid,connector,expires,provider.seal(key,payload),checked))


def begin(registry, name="", uid="", model="", space="", data=None):
    from .connectors import Problem, _current
    provider = registry.provider
    state = secrets.token_urlsafe(32)
    proof = secrets.token_urlsafe(32)
    flow: dict = dict(session=name, proof=digest(proof.encode()), resource="", uid=uid)
    connector = ""
    with registry.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        if data is not None:
            if not isinstance(model,str) or not isinstance(space,str):
                raise Problem("모델과 업무공간을 확인하세요.")
            registry._scope(db,name,uid,model,space)
            item = _current(db,data)
            if (not item.get("oauth") or not registry.allowed(item,uid,model) or market_access.recovering(db)):
                raise Problem("기관 인증을 사용할 수 없습니다.",403)
            connector = item["id"]
            flow.update(resource=item["oauth"], stamp=item["_oauth"], org=registry.organizations.get(uid,""),
                        item=dict(id=connector,revision=item["revision"]), model=model, space=space)
        address = provider.authorize(state,flow)
        db.execute("DELETE FROM galpi_oauth WHERE expires<=?",(now(),))
        _insert(db,provider,_key("flow",state),uid,connector,now()+300,flow)
    response = JSONResponse(dict(authorize=address))
    response.set_cookie(COOKIE,proof,secure=True,httponly=True,samesite="strict",max_age=300)
    return response


def _land(registry, query):
    # Never depend on Strict session cookies during the cross-site return.
    # Only the same browser can spend the receipt on the following same-site POST.
    provider = registry.provider
    if (len(query.getlist("state"))!=1 or len(query.getlist("code"))!=1 or "error" in query
            or query.get("iss",provider.issuer)!=provider.issuer or not 0<len(query["code"])<=4096):
        raise Denied
    key = _key("flow",query["state"])
    receipt = secrets.token_urlsafe(32)
    with registry.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("DELETE FROM galpi_oauth WHERE id=? AND expires>? RETURNING sealed,connector",
                         (key,now())).fetchone()
        if not row:
            raise Denied
        flow = provider.open(key,row[0])
        _insert(db,provider,_key("receipt",receipt),flow["uid"],row[1],now()+90,dict(flow,code=query["code"]))
    response = HTMLResponse('<!doctype html><meta charset="utf-8"><body>기관 계정을 확인하고 있습니다.'
                            '<script src="'+CALLBACK+'.js"></script></body>')
    response.set_cookie(COOKIE+"-return",receipt,secure=True,httponly=True,samesite="strict",max_age=90)
    return response


def _check_target(registry, db, flow):
    from .connectors import _current
    uid = flow["uid"]
    registry._scope(db,flow["session"],uid,flow["model"],flow["space"])
    item = _current(db,flow["item"])
    if (not registry.allowed(item,uid,flow["model"]) or item.get("_oauth")!=flow["stamp"]
            or flow["org"]!=registry.organizations.get(uid,"") or market_access.recovering(db)):
        raise Denied
    return item


def _finish(site, req, name):
    registry = site.connectors
    provider = registry.provider
    ticket = _key("receipt",req.cookies.get(COOKIE+"-return",""))
    proof = digest(req.cookies.get(COOKIE,"").encode())
    claim = "exchange:"+secrets.token_hex(32)
    with site.db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("UPDATE galpi_oauth SET id=? WHERE id=? AND expires>? RETURNING sealed",
                         (claim,ticket,now())).fetchone()
        if not row:
            raise Denied
        flow = provider.open(ticket,row[0])
        if not secrets.compare_digest(flow["proof"],proof) or flow["session"]!=name:
            raise Denied
        if flow["resource"]:
            _check_target(registry,db,flow)
    from .connectors import Problem
    grant = provider.exchange(flow)
    uid = provider.links[grant["sub"]]
    try:
        return _accept(site, name, flow, claim, grant, uid)
    except (Denied, Unavailable, Problem):
        _discard_unclaimed(registry, uid, grant)
        raise


def _discard_unclaimed(registry, uid, grant):
    # A consent or refresh may complete after access was revoked. Keep the
    # newly issued tokens only for disposal, never in a live session.
    pending = "retired:"+secrets.token_hex(32)
    with registry.store.db() as db:
        _insert(db,registry.provider,pending,uid,"",now()+RESOURCE_AGE,grant,-1)
    drain(registry, pending)


def _accept(site, name, flow, claim, grant, uid):
    registry = site.connectors
    provider = registry.provider
    if flow["resource"] and flow["uid"]!=uid:
        raise Denied
    grant["linked_org"] = getattr(site.institution, "organizations", {}).get(uid)
    checked = provider.inspect(grant)
    if not flow["resource"]:
        with site.db() as db:
            if not db.execute("DELETE FROM galpi_oauth WHERE id=? AND expires>?",(claim,now())).rowcount:
                raise Denied
        accounts = site.accounts
        _, credentials = accounts.institution_session(uid,provider.fingerprint,now()+RESOURCE_AGE,name)
        token,device,age = credentials
        login = accounts.session(token,device,provider.fingerprint)
        with site.db() as db:
            _insert(db,provider,login,uid,"",now()+age,grant,checked)
        response = JSONResponse({"login":True})
        site.member_cookies(response,*credentials)
    else:
        with site.db() as db:
            db.execute("BEGIN IMMEDIATE")
            item = _check_target(registry,db,flow)
            if not db.execute("DELETE FROM galpi_oauth WHERE id=? AND expires>?",(claim,now())).rowcount:
                raise Denied
            retired = logins.revoke(db,item["id"],uid)
            handle = "oauth:"+secrets.token_hex(32)
            expires = now()+RESOURCE_AGE
            grant["stamp"] = item["_oauth"]
            _insert(db,provider,handle,uid,item["id"],expires,grant,checked)
            db.execute("""INSERT INTO galpi_connector_logins
                       (connector,account,org,revision,expires,handle,grant_id) VALUES(?,?,?,?,?,?,?)""",
                       (item["id"],uid,flow["org"],item["revision"],expires,handle,(1<<60)+secrets.randbits(60)))
        logins.discard(registry,retired)
        response = JSONResponse({"login":False})
    for cookie in (COOKIE,COOKIE+"-return"):
        response.delete_cookie(cookie,secure=True,httponly=True,samesite="strict")
    return response


def callback(site,req,name):
    from .connectors import Problem
    if req.url.path==CALLBACK+".js" and req.method=="GET":
        return Response("""
history.replaceState(null,"",location.pathname);
fetch(location.pathname,{method:"POST",credentials:"same-origin",redirect:"error"}).then(async r=>{
  if (!r.ok) throw Error();
  const result=await r.json();
  if(result.login){location.replace("/");return;}
  document.body.textContent="기관 인증을 완료했습니다. 모두의 행정AI로 돌아가세요.";
  const channel=new BroadcastChannel("galpi-source-login");
  channel.postMessage("refresh");channel.close();window.close();
}).catch(()=>document.body.replaceChildren("기관 인증을 완료하지 못했습니다. 계정과 이용 권한을 확인하고 모두의 행정AI에서 다시 시도하세요. ",
  Object.assign(document.createElement("a"),{href:"/#login",textContent:"모두의 행정AI로 돌아가기"})));
""",media_type="application/javascript")
    if req.url.path!=CALLBACK:
        raise HTTPException(404)
    try:
        if req.method=="GET":
            return _land(site.connectors,req.scope.pop("galpi.oidc_query"))
        if req.method=="POST":
            return _finish(site,req,name)
    except Unavailable:
        return JSONResponse({"error":RETRY},status_code=503)
    except (Denied,Problem):
        return HTMLResponse('<meta charset="utf-8">인증이 취소되었거나 만료되었습니다. '
                            '<a href="/#login">모두의 행정AI로 돌아가기</a>',status_code=403)
    raise HTTPException(405)


def retire(db, key):
    db.execute("UPDATE galpi_oauth SET checked_until=-1,busy_until=0 WHERE id=?", (key,))


def drain(registry, key=None):
    """Local denial commits first. A provider outage leaves an encrypted retry."""
    # Claim one grant per transaction. Other workers can progress while the
    # provider is slow, and a crashed worker's lease expires automatically.
    for _ in range(8):
        stamp = now()
        lease = stamp + 60
        with registry.store.db() as db:
            row = db.execute("""UPDATE galpi_oauth SET busy_until=? WHERE id=(
                SELECT id FROM galpi_oauth WHERE checked_until=-1 AND expires>?
                AND busy_until<=? AND id=coalesce(?,id)
                ORDER BY busy_until,expires,id LIMIT 1 FOR UPDATE SKIP LOCKED)
                RETURNING id,sealed""", (lease,stamp,stamp,key)).fetchone()
        if not row:
            return
        slot, sealed = row
        try:
            registry.provider.revoke(registry.provider.open(slot,sealed))
        except Unavailable:
            # Put this grant behind untried ones. Bound timeout cost per pass.
            with registry.store.db() as db:
                db.execute("""UPDATE galpi_oauth SET busy_until=? WHERE id=? AND checked_until=-1
                           AND busy_until=? AND sealed=?""", (now(),slot,lease,sealed))
            return
        except Denied:
            pass
        with registry.store.db() as db:
            db.execute("""DELETE FROM galpi_oauth WHERE id=? AND checked_until=-1
                       AND busy_until=? AND sealed=?""", (slot,lease,sealed))


def logout(registry, name, uid):
    with registry.store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM settings WHERE name=?",(name,))
        # Session settings survive promotion, but the UNLOGGED portal grants
        # do not. An old browser must not tear down a later login's consent.
        if not db.execute("""UPDATE galpi_oauth SET checked_until=-1,busy_until=0
                WHERE id=? AND account=? AND connector='' AND checked_until>=0""",
                (name,uid)).rowcount:
            return
        rows = db.execute("""DELETE FROM galpi_connector_logins WHERE account=? AND handle LIKE 'oauth:%'
                           RETURNING handle""",(uid,)).fetchall()
        for row in rows:
            retire(db,row[0])
        db.execute("""DELETE FROM galpi_oauth WHERE account=? AND
                   (id LIKE 'flow:%' OR id LIKE 'receipt:%' OR id LIKE 'exchange:%')""",(uid,))
    drain(registry)


def _ensure(registry, key, uid, resource="", stamp="", force=False):
    """One refresh at a time across workers, without holding a DB lock over HTTP."""
    provider = registry.provider
    until = time.monotonic()+10
    while True:
        with registry.store.db() as db:
            row = db.execute("""SELECT sealed,checked_until FROM galpi_oauth
                WHERE id=? AND account=? AND expires>? AND checked_until>=0""",(key,uid,now())).fetchone()
            if not row:
                raise Denied
            sealed, checked = row
            grant = provider.open(key,sealed)
            if (provider.links.get(grant["sub"])!=uid or grant["resource"]!=resource
                    or grant.get("linked_org") != getattr(registry.site.institution, "organizations", {}).get(uid)
                    or grant.get("stamp","")!=stamp):
                raise Denied
            if checked>now() and not force:
                return
            lease = now()+25
            if db.execute("""UPDATE galpi_oauth SET busy_until=? WHERE id=? AND busy_until<=?
                          AND sealed=? AND checked_until>=0""",(lease,key,now(),sealed)).rowcount:
                break
        if time.monotonic()>until:
            raise Unavailable
        force = False
        time.sleep(.05)
    try:
        if grant["expiry"]-grant["lead"]<=now():
            if not grant["refresh"]:
                raise Denied
            grant = dict(provider.exchange(grant,grant),stamp=stamp,linked_org=grant.get("linked_org"))
            sealed = provider.seal(key,grant)
            # Commit a rotated refresh token before the separate introspection call.
            with registry.store.db() as db:
                saved = db.execute("""UPDATE galpi_oauth SET sealed=?,checked_until=0
                       WHERE id=? AND busy_until=? AND checked_until>=0 AND expires>?""",
                       (sealed,key,lease,now())).rowcount
            if not saved:
                _discard_unclaimed(registry, uid, grant)
                raise Denied
        checked = provider.inspect(grant)
        with registry.store.db() as db:
            if not db.execute("""UPDATE galpi_oauth SET checked_until=?,busy_until=0 WHERE id=?
                    AND busy_until=? AND checked_until>=0 AND expires>?""",(checked,key,lease,now())).rowcount:
                raise Denied
    except (Unavailable,Denied):
        with registry.store.db() as db:
            db.execute("""UPDATE galpi_oauth SET checked_until=0,busy_until=0
                       WHERE id=? AND busy_until=? AND checked_until>=0""",(key,lease))
        raise


def session(registry, name, *, ending=False):
    if not name:
        return ""
    with registry.store.db() as db:
        uid = web_access.identify(db,name)
    if not uid:
        return ""
    if not ending:
        try:
            _ensure(registry,name,uid)
        except Denied:
            logout(registry,name,uid)
            return ""
        except Unavailable:
            raise HTTPException(503) from None
    return name


def prepare(registry, uid, source=None, *, strict=False):
    from .connectors import Problem, _one
    with registry.store.db() as db:
        if market_access.recovering(db):
            return
        rows = db.execute("""SELECT connector,handle,revision FROM galpi_connector_logins WHERE account=?
            AND connector=coalesce(?,connector) AND org=? AND handle LIKE 'oauth:%' AND expires>?""",
            (uid,source,registry.organizations.get(uid,""),now())).fetchall()
        targets = [(key,handle,item) for key,handle,revision in rows if (item:=_one(db,key))
                   and item.get("oauth") and item["revision"]==revision and item["enabled"]
                   and registry.configuration.permitted(item)]
    for key,handle,item in targets:
        try:
            _ensure(registry,handle,uid,item["oauth"],item["_oauth"],force=strict)
        except Denied:
            with registry.store.db() as db:
                db.execute("DELETE FROM galpi_connector_logins WHERE handle=?",(handle,))
                retire(db,handle)
            if strict:
                raise Problem(AGAIN,403) from None
        except Unavailable:
            if strict:
                raise Problem(RETRY,503) from None


def member_grant(registry, item):
    with registry.store.db() as db:
        row = db.execute("""SELECT sealed FROM galpi_oauth WHERE id=? AND connector=?
            AND expires>? AND checked_until>?""",(item["_secret"],item["id"],now(),now())).fetchone()
    if not row:
        raise ValueError("secret_missing")
    try:
        grant = registry.provider.open(item["_secret"],row[0])
    except Denied:
        raise ValueError("secret_missing") from None
    return grant


def headers(registry, item):
    return {"Authorization":"Bearer "+member_grant(registry, item)["access"]}
