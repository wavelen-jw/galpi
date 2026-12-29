"""Disposable member store, signed portal responses, private resource routes only."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import asyncio
import json
import secrets
import time
from urllib.parse import parse_qsl, urlsplit

import httpx
import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from galpi import oauth_sessions
from galpi.institution_oidc import CALLBACK, ENDPOINTS
from galpi.website import Site
from tests.galpi.test_accounts import browsers, register, HOST, SESSION, SECOND
from tests.galpi.test_connector_config import ENTRY, URL, settings, restart
from tests.galpi.test_connector_use import user
from tests.galpi.test_connector_admin import post
from tests.galpi.test_website import site
from tests.galpi.test_pg_backup import restored_store


class Portal:
    issuer = "https://portal.internal:8444"

    def __init__(self):
        self.signing = rsa.generate_private_key(public_exponent=65537,key_size=3072)
        self.codes, self.tokens, self.refresh = {}, {}, {}
        self.rotations = 0
        self.fault = ""
        self.bad = {}
        self.secret = secrets.token_urlsafe()

    def config(self, directory, addresses):
        for name, value in [("client",self.secret),("vault",Fernet.generate_key().decode())]:
            (directory/name).write_text(value)
            (directory/name).chmod(0o600)
        cfg = dict(issuer=self.issuer,ip="10.246.144.10",ca_file="institution-ca.pem",
                   client_id="galpi",client_secret_file="client",key_file="vault",
                   endpoints={k:self.issuer+"/"+k for k in ENDPOINTS},
                   resources=dict(records=dict(label="업무 기록",scope="records.read",
                       audience="https://directory.internal",endpoints=addresses)))
        path = directory/"portal.json"
        path.write_text(json.dumps(cfg))
        return str(path)

    def issue(self, args, subject="staff"):
        assert args["code_challenge_method"]=="S256"
        code = secrets.token_urlsafe()
        self.codes[code] = (args,subject)
        return dict(state=args["state"],code=code)

    def respond(self, op, data):
        if op==self.fault:
            return 503, {}
        if op=="jwks":
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.signing.public_key()))
            return 200, dict(keys=[dict(key,kid="portal",alg="RS256")])
        if op=="introspect":
            return 200,self.tokens.get(data["token"],dict(active=False))
        if op=="revoke":
            self.refresh.pop(data["token"],None)
            self.tokens.pop(data["token"],None)
            return 200, {}
        assert op=="token"
        if data["grant_type"]=="authorization_code":
            args, sub = self.codes.pop(data["code"])
            proof = urlsafe_b64encode(sha256(data["code_verifier"].encode()).digest()).decode().rstrip("=")
            assert proof==args["code_challenge"] and data["redirect_uri"]==args["redirect_uri"]
        else:
            if data["refresh_token"] not in self.refresh:
                return 400,dict(error="invalid_grant")
            args, sub = self.refresh.pop(data["refresh_token"])
            self.rotations+=1
        assert data.get("resource")==args.get("resource")
        access, refresh = secrets.token_urlsafe(), secrets.token_urlsafe()
        self.refresh[refresh] = args,sub
        now = int(time.time())
        self.tokens[access]=dict(sub=sub,active=True,client_id="galpi",exp=now+300,
                                 scope=args["scope"],aud=args.get("resource","galpi"))
        claims=dict(sub=sub,iss=self.issuer,aud="galpi",iat=now,exp=now+300,nonce=args["nonce"])
        signed=jwt.encode({**claims,**self.bad},self.signing,algorithm="RS256",headers={"kid":"portal"})
        return 200,dict(access_token=access,refresh_token=refresh,expires_in=300,token_type="Bearer",id_token=signed)

    def handle(self, req):
        status, data=self.respond(req.url.path[1:],dict(parse_qsl(req.content.decode())))
        return httpx.Response(status,json=data)


@pytest.fixture
def office(browsers,site,tmp_path,monkeypatch,settings):
    original, other = browsers(), browsers()
    register(original)
    register(other,SECOND)
    uid = original.headers["X-Galpi-Workspace"]
    portal = Portal()
    links = tmp_path/"links.json"
    links.write_text(json.dumps(dict(issuer=portal.issuer,links=[dict(subject="staff",workspace=uid),
                        dict(subject="other",workspace=other.headers["X-Galpi-Workspace"])])))
    monkeypatch.setenv("GALPI_OPS_ADMINS",uid)
    monkeypatch.setenv("GALPI_AUTH_MODE","institution")
    monkeypatch.setenv("GALPI_INSTITUTION_LINKS",str(links))
    monkeypatch.setenv("GALPI_OIDC_FILE",portal.config(tmp_path,[URL]))
    import certifi
    (tmp_path/"institution-ca.pem").write_bytes(open(certifi.where(),"rb").read())
    settings(dict(ENTRY,personal=True,oauth="records",auto_enable=True,test_query="검사"))
    from galpi.connector_network import NetworkPolicy
    def resource(req):
        assert req.headers["authorization"].split()[1] in portal.tokens or req.url.params.get("q")=="검사"
        return httpx.Response(200,json=[dict(title="자료",key="1",body="열람")])
    monkeypatch.setattr(NetworkPolicy,"transport",lambda self,url:httpx.MockTransport(resource))
    app = Site.members(site.web.legacy,site.web.work,site.web.archive)
    app.connectors.provider.transport=lambda url:httpx.MockTransport(portal.handle)
    client=TestClient(app,base_url=HOST,headers={"Origin":HOST,"X-Galpi-Workspace":uid})
    client.web=app
    client.issuer_lab=portal
    yield client
    client.close()


def start(c,item=None,subject="staff"):
    result = (user(c,"authorize",item) if item else c.post("/work/account/institution",json={}).json())
    query=c.issuer_lab.issue(dict(parse_qsl(urlsplit(result["authorize"]).query)),subject)
    assert c.get(CALLBACK,params=query).status_code==200
    assert c.get(CALLBACK,params=query).status_code==403


def login(c,item=None):
    start(c,item)
    assert c.post(CALLBACK).is_success
    assert c.post(CALLBACK).status_code==403


def expire(c,source=True):
    provider=c.web.connectors.provider
    with c.web.db() as db:
        key,sealed=db.execute("SELECT id,sealed FROM galpi_oauth WHERE (connector<>'')=(?=1) AND checked_until>0",
                              (source,)).fetchone()
        grant=provider.open(key,sealed)
        grant["expiry"]=0
        db.execute("UPDATE galpi_oauth SET checked_until=0,sealed=? WHERE id=?",(provider.seal(key,grant),key))


def test_login_grant_rotation_and_revocation(office):
    c=office
    login(c)
    uid=c.get(SESSION).json()["workspace"]
    item,=user(c,"list")["items"]
    user(c,"credential",item,secret="manual",status=403)
    before = set(c.issuer_lab.refresh)
    start(c,item,"other")
    assert c.post(CALLBACK).status_code==403
    assert set(c.issuer_lab.refresh) == before
    login(c,item)
    token=user(c,"search",item,query="조회")["records"][0]["token"]
    expire(c)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda _:oauth_sessions.prepare(c.web.connectors,uid),range(4)))
    assert c.issuer_lab.rotations==1
    assert user(c,"list",tokens=[token])["valid"]==[token]
    for grant in c.issuer_lab.tokens.values():
        if grant["aud"]!="galpi":
            grant["scope"]=""
    user(c,"search",item,query="조회",status=403)
    assert not user(c,"list",tokens=[token])["valid"]
    login(c,item)
    assert not user(c,"list",tokens=[token])["valid"]
    start(c,item)
    post(c,"revokeLogins",item)
    assert c.post(CALLBACK).status_code==403
    user(c,"search",item,query="조회",status=403)


def test_outage_logout_and_recovery(office, monkeypatch):
    c=office
    login(c)
    item,=user(c,"list")["items"]
    login(c,item)
    expire(c)
    c.issuer_lab.fault="introspect"
    user(c,"search",item,query="조회",status=503)
    c.issuer_lab.fault=""
    user(c,"search",item,query="조회")
    assert c.issuer_lab.rotations==1
    expire(c,False)
    c.issuer_lab.fault="token"
    assert c.get(SESSION).status_code==503
    c.issuer_lab.fault=""
    assert c.get(SESSION).json()["workspace"]
    assert c.issuer_lab.rotations==2
    c.issuer_lab.fault="revoke"
    user(c,"disconnect",item)
    user(c,"search",item,query="조회",status=403)
    c.issuer_lab.fault=""
    reg = c.web.connectors
    assert not reg.network.allow_public
    monkeypatch.setattr(reg, "_active_addresses", lambda: pytest.fail("public monitor in closed mode"))

    async def recover():
        async with reg.monitor():
            for _ in range(200):
                with reg.store.db() as db:
                    if not db.execute("SELECT 1 FROM galpi_oauth WHERE checked_until=-1").fetchone():
                        return
                await asyncio.sleep(.01)
            pytest.fail("internal revocation was not retried")

    asyncio.run(recover())
    assert c.delete(SESSION).status_code==204
    assert not c.get(SESSION).json()["workspace"]
    assert not c.issuer_lab.refresh


def test_backup_excludes_portal_tokens(office,tmp_path,monkeypatch):
    c=office
    login(c)
    item,=user(c,"list")["items"]
    login(c,item)
    with c.web.db() as db:
        state=str(db.execute("SELECT * FROM galpi_oauth").fetchall())
        assert not any(k in state for k in [*c.issuer_lab.tokens,*c.issuer_lab.refresh])
    with restored_store(c.web.work.state.store.root,tmp_path,monkeypatch) as store, store.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_oauth").fetchone()
        assert not db.execute("SELECT 1 FROM galpi_connector_logins").fetchone()
        assert db.execute("SELECT 1 FROM settings WHERE name='market.recovery'").fetchone()


def test_reject_wrong_identity_and_unregistered_subject(office):
    for bad in (dict(iss="different"),dict(nonce="wrong"),dict(aud="other"),dict(sub="unknown"),dict(exp=1)):
        office.issuer_lab.bad=bad
        start(office)
        assert office.post(CALLBACK).status_code==403
        assert not office.get(SESSION).json()["workspace"]


def test_individual_recall_and_portal_session_end(office):
    c=office
    login(c)
    uid=c.get(SESSION).json()["workspace"]
    item,=user(c,"list")["items"]
    login(c,item)
    other=c.web.institution.links["other"]
    post(c,"revokeMember",item,account=other)
    user(c,"search",item,query="조회")
    post(c,"revokeMember",item,account=uid)
    user(c,"search",item,query="조회",status=403)
    login(c,item)
    for token in c.issuer_lab.tokens.values():
        if token["aud"]=="galpi":
            token["active"]=False
    with c.web.db() as db:
        db.execute("UPDATE galpi_oauth SET checked_until=0 WHERE connector=''")
    assert not c.get(SESSION).json()["workspace"]
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_connector_logins WHERE account=?",(uid,)).fetchone()


def test_revocation_workers_share_queue_and_reclaim_after_crash(office, monkeypatch):
    from threading import Event
    registry = office.web.connectors
    now = int(time.time())
    with registry.store.db() as db:
        for i in range(3):
            oauth_sessions._insert(db, registry.provider, f"oauth:{i}", "member", "records",
                                   now + 600 + i, {"i": i}, -1)
        db.execute("UPDATE galpi_oauth SET busy_until=? WHERE id='oauth:2'", (now + 60,))
    calls = []
    started, release = Event(), Event()

    def revoke(grant):
        calls.append(grant["i"])
        if grant["i"] == 0:
            started.set()
            assert release.wait(10)
            raise oauth_sessions.Unavailable

    monkeypatch.setattr(registry.provider, "revoke", revoke)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(oauth_sessions.drain, registry)
        try:
            assert started.wait(10)
            oauth_sessions.drain(registry)
            assert calls == [0, 1]
        finally:
            release.set()
        first.result()
    monkeypatch.setattr(oauth_sessions, "now", lambda: now + 61)
    monkeypatch.setattr(registry.provider, "revoke", lambda grant: calls.append(grant["i"]))
    oauth_sessions.drain(registry)
    assert calls == [0, 1, 0, 2]


def test_recall_during_slow_rotation_disposes_late_grant(office, monkeypatch):
    from threading import Event
    c = office
    login(c)
    uid = c.get(SESSION).json()["workspace"]
    item, = user(c, "list")["items"]
    login(c, item)
    expire(c)
    reg = c.web.connectors
    original = reg.provider.exchange
    issued, release = Event(), Event()
    late = {}

    def exchange(*args):
        grant = original(*args)
        late.update(grant)
        issued.set()
        assert release.wait(10)
        return grant

    monkeypatch.setattr(reg.provider, "exchange", exchange)
    with ThreadPoolExecutor(max_workers=1) as pool:
        refresh = pool.submit(oauth_sessions.prepare, reg, uid)
        try:
            assert issued.wait(10)
            post(c, "revokeLogins", item)
        finally:
            release.set()
        refresh.result()
    assert late["access"] not in c.issuer_lab.tokens
    assert late["refresh"] not in c.issuer_lab.refresh
    user(c, "search", item, query="조회", status=403)


def test_pre_promotion_cookie_cannot_revoke_new_consent(office):
    c = office
    login(c)
    item, = user(c, "list")["items"]
    login(c, item)
    old = dict(c.cookies)
    with c.web.db() as db:
        # Physical failover preserves settings and login handles, but not the
        # UNLOGGED token table. A different browser reauthenticates first.
        db.execute("DELETE FROM galpi_oauth")
    c.cookies.clear()
    login(c)
    user(c, "search", item, query="재동의 전", status=403)
    login(c, item)
    fresh = dict(c.cookies)
    c.cookies.clear()
    c.cookies.update(old)
    assert not c.get(SESSION).json()["workspace"]
    user(c, "search", item, query="만료된 브라우저", status=403)
    c.cookies.clear()
    c.cookies.update(fresh)
    user(c, "search", item, query="재동의 후")
    assert c.delete(SESSION).status_code == 204
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_connector_logins").fetchone()
