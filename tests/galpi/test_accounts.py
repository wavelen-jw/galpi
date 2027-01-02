"""Private hosted accounts. Real cookies, isolated PostgreSQL and synthetic content only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import secrets
import ssl
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from tests.core.test_app import send
from galpi.backend.preview import ARCHIVE_COOKIE
from galpi import accounts, web_access
from galpi.website import Site
from tests.galpi.test_website import (
    site, HOST, FRAME, ARCHIVE, LUNA, SOLAR, STAMP, UNLOCK, login as legacy_login,
)

REGISTER = "/work/account/register"
LOGIN = "/work/account/login"
SESSION = "/work/session"
SIDEBAR = "/work/sidebar"
NAME = "가상 사용자"
EMAIL = "reader+one@example.org"
SECOND = "two@example.org"


def assert_not_stored(db, *credentials):
    """Scan only this test's tables, without exporting rows or secrets."""
    from galpi.pg_transfer import statement

    tables = db.pg.execute("SELECT tablename FROM pg_tables WHERE schemaname=current_schema()").fetchall()
    assert tables
    for (table,) in tables:
        query = statement("""SELECT EXISTS (
            SELECT FROM {} AS r, unnest(%s::text[]) AS v(secret)
            WHERE strpos(to_jsonb(r)::text, v.secret) > 0)""", table)
        if db.pg.execute(query, (list(credentials),)).fetchone()[0]:
            pytest.fail("plain credential in " + table)


@pytest.fixture
def browsers(site,monkeypatch):
    monkeypatch.delenv("GALPI_ACCOUNT_DELIVERY", raising=False)
    web = Site.members(site.web.legacy,site.web.work,site.web.archive)
    with ExitStack() as close:
        def browser(host=web):
            c=TestClient(host,base_url=HOST,headers={"Origin":HOST})
            close.callback(c.close)
            c.web=host
            c.code=site.code
            c.invite=site.invite
            return c
        yield browser


def register(c,email=EMAIL,**kwargs):
    r=c.post(REGISTER,json={"name":NAME,"email":email,"code":c.invite,**kwargs})
    assert r.status_code==201
    assert "no-store" in r.headers["cache-control"]
    payload=r.json()
    assert payload["delivery"]=="screen"
    assert len(payload["password"])==23
    details=c.get(SESSION).json()
    assert details["workspace"] and details["email"]==email.strip().lower()
    c.headers["X-Galpi-Workspace"]=details["workspace"]
    assert len(r.headers.get_list("set-cookie"))==2
    for cookie in r.headers.get_list("set-cookie"):
        assert all(flag in cookie.lower() for flag in
                   ("httponly","secure","samesite=strict","path=/",f"max-age={accounts.REGISTERED_AGE}"))
    return payload["password"]


def test_archive_and_invitation_grants_are_independent(browsers):
    c = browsers()
    assert c.post(REGISTER, json=dict(name=NAME, email=EMAIL, code=c.code)).status_code == 403
    assert c.post(UNLOCK, json=dict(code=c.invite)).status_code == 401
    assert c.get(ARCHIVE).status_code == 401
    register(c)
    assert c.get(ARCHIVE).status_code == 401
    assert c.post(UNLOCK, json=dict(code=c.code)).status_code == 200
    assert c.get(ARCHIVE).status_code == 200


@pytest.mark.parametrize("bucket", ["archive", "peer"])
def test_archive_limits_run_before_verification(site, bucket):
    from hashlib import sha256
    from galpi.backend import preview

    peer = sha256(b"testclient").hexdigest()
    name, cap = ("archive", 80) if bucket == "archive" else (f"archive:{peer}", 12)
    with site.web.db() as db:
        db.execute("INSERT INTO access_attempts VALUES(?,?,?)", (name, cap, int(time.time()) + 30))
    with patch.object(preview, "archive_key", wraps=preview.archive_key) as verify:
        assert site.post(UNLOCK, json={"code": site.code}).status_code == 429
        verify.assert_not_called()
        with site.web.db() as db:
            db.execute("UPDATE access_attempts SET expires=0")
        assert site.post(UNLOCK, json={"code": site.code}).status_code == 200
        verify.assert_called_once()


def login(c,password,email=EMAIL):
    r=c.post(LOGIN,json={"email":email,"password":password})
    assert r.status_code==200 and set(r.json())=={"email"}
    assert 'no-store' in r.headers['cache-control']
    cookies=r.headers.get_list('set-cookie')
    assert len(cookies)==2
    assert all(all(flag in line.lower() for flag in ("httponly","secure","samesite=strict","path=/")) for line in cookies)
    details=c.get(SESSION).json()
    assert details["email"]==email.lower().strip() and details["workspace"]
    c.headers["X-Galpi-Workspace"]=details["workspace"]
    return details["workspace"]


def example_data(c):
    cid=c.post(SOLAR+"/chats").json()["id"]
    attached=c.post(SOLAR+"/files",headers={"x-filename":"shared.txt"},content=b"orchard upstream sentences").json()["id"]
    assert c.put(SOLAR+'/memories/new',json=dict(body="prefer short lines",scope="global",confirmed=True)).is_success
    send(c,SOLAR+"/chats/"+cid,"question in original",files=[attached],history=True,use_attached=True)
    state=c.get(SIDEBAR).json()
    assert c.post(SIDEBAR,json=dict(version=state["version"],action="addProject",title="실험 자료",id=cid)).is_success
    return cid,attached


def check_data(c,examples):
    cid,attached=examples
    state=c.get(SIDEBAR).json()
    assert state["projects"][0]["title"]=="실험 자료"
    assert state["chats"][0]["id"]==cid and state["chats"][0]["project"]==state["projects"][0]["id"]
    assert c.get(SOLAR+"/chats/"+cid).json()["turns"][0]["question"]=="question in original"
    assert c.get(SOLAR+"/files/"+attached+"/download").content==b"orchard upstream sentences"
    assert "prefer short lines" in c.get(SOLAR+'/memories').text
    if c.get(SESSION).json().get("accountLogin"):
        assert c.get(LUNA+"/chats/"+cid).json()["turns"][0]["question"]=="question in original"
        assert c.get(LUNA+"/files/"+attached+"/download").content==b"orchard upstream sentences"
        assert "prefer short lines" in c.get(LUNA+'/memories').text
        return
    assert c.get(LUNA+"/chats/"+cid).status_code==404
    assert c.get(LUNA+"/files/"+attached+"/download").status_code==404
    assert "prefer short lines" not in c.get(LUNA+'/memories').text


def test_registration_and_auth_boundaries(browsers,site):
    c=browsers()
    initial=c.get(SESSION).json()
    assert initial["accountLogin"] and initial["delivery"]=="screen" and not initial["email"]
    assert not initial["archiveOpen"] and not initial["previous"]
    for route in [REGISTER,LOGIN]:
        assert c.get(route).status_code==405
        assert c.post(route,headers={"Origin":FRAME},json={}).status_code==403
        assert c.post(route,headers={"Sec-Fetch-Site":"cross-site"},json={}).status_code==403
        assert c.post(route,content=b"{}").status_code==415
        assert c.post(route,json={"value":"z"*2200}).status_code==413
        assert c.post(route,headers={"content-type":"application/json"},content=b"{").status_code==400
        assert c.post(route,json=[]).status_code==400
        assert c.post(FRAME+route,json={}).status_code>=400
    assert c.post(REGISTER,json={"name":NAME,"email":EMAIL}).status_code>=400
    assert c.post(REGISTER,json={"name":NAME,"email":EMAIL,"password":"pick","code":c.invite}).status_code==400
    assert c.post(REGISTER,json={"name":NAME,"email":EMAIL,"link":True,"code":c.invite}).status_code==409
    assert c.post(REGISTER,json={"name":NAME,"email":EMAIL,"code":"wrong"}).status_code==403
    assert c.post(REGISTER,json={"name":NAME,"email":EMAIL,"workspace":"0"*32,"code":c.invite}).status_code==400
    assert c.post(UNLOCK,json={"code":c.code}).status_code==200
    assert c.get(SESSION).json()["archiveOpen"] and not c.get(SESSION).json()["workspace"]
    assert c.get(ARCHIVE).is_success
    assert c.get(SOLAR+"/chats",headers={"x-galpi-workspace":"0"*32}).status_code==401
    assert c.post(ARCHIVE+"/lock").is_success
    pw=register(c," Reader+ONE@EXAMPLE.org ")
    assert c.get(ARCHIVE).status_code==401
    assert c.post(REGISTER,json=dict(name=NAME,email=EMAIL,code=c.invite)).status_code==409
    for email in [EMAIL,SECOND]:
        denied=c.post(LOGIN,json=dict(email=email,password="incorrect"))
        assert denied.status_code==401 and denied.json()=={"detail":"credentials"}
    uid=login(c,pw,EMAIL.upper())
    assert c.get(ARCHIVE).status_code==401
    assert c.get(ARCHIVE+'/files/'+STAMP).status_code==401
    assert c.get(SIDEBAR).json()["chats"]==[]
    with c.web.db() as db:
        # Built-in connectors can provision the market publisher before signup.
        entry=db.execute("select * from galpi_accounts where email=?", (EMAIL,)).fetchone()
        assert entry is not None
        assert entry["verifier"].startswith("scrypt$") and entry["workspace"]==uid
        assert_not_stored(db, pw, c.code, c.invite, c.cookies.get(accounts.COOKIE))
    assert not any(m.inputs for m in site.models)


@pytest.mark.parametrize('bad',["", "wrong", "no@local", "a..b@x.host","x@y.com\r\nBcc: he@x.org",
                                "a@-xyz.net","a@a@a.com", "x@"+"y"*64+".org", "a"*65+"@z.io",None,[],4])
def test_malformed_email(bad):
    with pytest.raises(accounts.AccountError):
        accounts.address(bad)


def test_signup_requires_a_display_name_but_login_does_not(browsers):
    pc, mobile = browsers(), browsers()
    base = dict(email=EMAIL, code=pc.invite)
    for invalid in [{}, *[{"name": x} for x in (None, 12, [], "", "   ", "\u200b", "가\n나", "a"*81)]]:
        r = pc.post(REGISTER, json=base | invalid)
        assert r.status_code == 400 and r.json() == {"detail":"name"}
        assert "name" not in pc.get(SESSION).json()
    password = register(pc, name="  한 소라 O'Neil  ")
    assert pc.get(SESSION).json()["name"] == "한 소라 O'Neil"
    assert "name" not in mobile.get(SESSION).json()
    login(mobile, password)
    assert mobile.get(SESSION).json()["name"] == "한 소라 O'Neil"
    assert mobile.delete(SESSION).status_code == 204
    assert "name" not in mobile.get(SESSION).json()


def test_previous_accounts_keep_sessions_and_data_after_name_migration(site,browsers):
    pc = browsers()
    password = register(pc)
    uid = pc.headers["X-Galpi-Workspace"]
    data = example_data(pc)
    # Recreate the previous schema and apply the offline upgrade before startup.
    from galpi.pg_primary import SCHEMA_FILE
    upgrade = SCHEMA_FILE.parents[1] / "scripts/galpi_skill_vectors_upgrade.sql"
    with pc.web.db() as db:
        db.execute("ALTER TABLE galpi_accounts DROP COLUMN display_name")
        db.commit()
        db.pg.execute(upgrade.read_text())
    upgraded = Site.members(site.web.legacy,site.web.work,site.web.archive)
    state = pc.get(SESSION).json()
    assert state["workspace"] == uid and state["email"] == EMAIL and not state["name"]
    phone = browsers(upgraded)
    assert login(phone, password) == uid
    check_data(phone, data)
    other = browsers(upgraded)
    register(other, SECOND)
    assert other.get(SESSION).json()["name"] == NAME
    for client in (pc, phone, other):
        assert client.post("/work/account/name", json={"name": "새 이름"}).status_code in (403, 404, 405)
    assert not phone.get(SESSION).json()["name"]
    assert other.get(SESSION).json()["name"] == NAME
    check_data(phone,data)


def test_two_browsers_and_another_owner(browsers,site):
    pc,mobile,other=browsers(),browsers(),browsers()
    pw=register(pc)
    uid=pc.headers["X-Galpi-Workspace"]
    data=example_data(pc)
    assert EMAIL not in str(site.models[1].inputs) and pw not in str(site.models[1].inputs)
    assert NAME not in str(site.models[1].inputs)
    assert login(mobile,pw)==uid
    check_data(mobile,data)
    assert pc.cookies.get(accounts.COOKIE)!=mobile.cookies.get(accounts.COOKIE)
    assert pc.cookies.get(web_access.COOKIE)!=mobile.cookies.get(web_access.COOKIE)
    # The UID and either cookie alone are insufficient.
    for name in (accounts.COOKIE,web_access.COOKIE):
        other.cookies.set(name,pc.cookies.get(name),domain='galpi.test')
        assert other.get(SESSION).json()["workspace"] is None
        assert other.get(SIDEBAR,headers={"x-galpi-workspace":uid}).status_code==401
        other.cookies.clear()
    second=register(other,SECOND)
    assert second!=pw
    assert other.get(SESSION).json()["name"]==pc.get(SESSION).json()["name"]==NAME
    stranger=login(other,second,SECOND)
    assert stranger!=uid
    assert other.get(SIDEBAR).json()["projects"]==[]
    assert other.get(SIDEBAR,headers={"x-galpi-workspace":uid}).status_code==401
    assert other.get(SOLAR+"/chats/"+data[0]).status_code==404
    assert other.get(SOLAR+"/files/"+data[1]+"/download").status_code==404
    assert "prefer short lines" not in other.get(SOLAR+"/memories").text
    assert other.post(SOLAR+'/onedit/session',json={"chat":data[0],"release":STAMP}).status_code>=400
    # Same device, new member. Old browser or archive credentials cannot select the previous owner.
    token=pc.cookies.get(accounts.COOKIE)
    assert pc.delete(SESSION,headers={"x-galpi-workspace":stranger}).status_code==401
    assert pc.delete(SESSION).status_code==204
    pc.cookies.set(accounts.COOKIE,token,domain='galpi.test')
    assert pc.get(SIDEBAR).status_code==401
    assert login(pc,second,SECOND)==stranger
    assert pc.get(SIDEBAR).json()['projects']==[]
    check_data(mobile,data)
    # Reconstruct the site over the existing storage. No session or data is process-local.
    rebuilt=Site.members(site.web.legacy,site.web.work,site.web.archive)
    again=browsers(rebuilt)
    assert login(again,pw)==uid
    check_data(again,data)


def test_signup_adopts_only_confirmed_browser_and_invalidates_old_sessions(browsers,site):
    uid=legacy_login(site)
    original=example_data(site)
    previous=site.cookies.get(web_access.COOKIE)
    c=browsers()
    c.cookies.set(web_access.COOKIE,previous,domain="galpi.test")
    assert c.get(SESSION).json()["previous"]
    pw=register(c,link=True)
    other=browsers()
    assert c.get(SESSION).json()["workspace"]==uid
    check_data(c,original)
    assert site.get(SIDEBAR).status_code==401
    assert site.get(ARCHIVE).status_code==401
    assert login(other,pw)==uid
    check_data(other,original)
    assert c.delete(SESSION).status_code==204
    assert not c.get(SESSION).json()["previous"]
    assert c.post(REGISTER,json={"name":NAME,"email":SECOND,"code":c.invite,"link":True}).status_code==409
    assert legacy_login(site)!=uid
    assert site.get(SIDEBAR).json()["projects"]==[]
    with site.web.db() as db:
        assert db.execute("select count(*) from chats where id=?", (original[0],)).fetchone()[0]==1
        assert db.execute("select count(*) from sources where id=?", (original[1],)).fetchone()[0]==1


def test_no_implicit_claim_or_forged_workspace(browsers,site):
    uid=legacy_login(site)
    original=example_data(site)
    c=browsers()
    c.cookies.set(web_access.COOKIE,site.cookies.get(web_access.COOKIE),domain='galpi.test')
    pw=register(c)
    assert login(c,pw)!=uid
    assert c.get(SIDEBAR).json()['projects']==[]
    assert c.get(SOLAR+"/files/"+original[1]+"/download").status_code==404
    check_data(site,original)


def test_signout_and_session_expiration_reach_editor(browsers):
    c=browsers()
    pw=register(c)
    uid=c.get(SESSION).json()["workspace"]
    cid=c.post(SOLAR+"/chats").json()["id"]
    grant=c.post(SOLAR+"/onedit/session",json={"chat":cid,"release":STAMP}).json()
    assert c.post(FRAME+'/galpi-connect',headers={"Origin":FRAME},json={'ticket':grant['ticket']}).status_code==204
    assert c.get(FRAME+'/ai/editor/').is_success
    assert c.post(UNLOCK,json={"code":c.code}).is_success
    assert c.get(ARCHIVE).is_success
    assert c.delete(SESSION).is_success
    assert c.get(FRAME+'/ai/editor/').status_code==403
    assert c.get(ARCHIVE).status_code==401
    assert not c.get(SESSION).json()["workspace"]
    assert c.cookies.get(web_access.COOKIE)
    c=browsers()
    assert login(c,pw)==uid
    with patch.object(time,'time',return_value=time.time()+accounts.login_age(int(time.time()))+30):
        assert not c.get(SESSION).json()['workspace']
        assert c.get(SOLAR+'/me').status_code==401


def test_login_cutoff_is_next_calendar_day_at_one_kst():
    from datetime import datetime, timedelta, timezone
    korea = timezone(timedelta(hours=9))
    for h, m, sec in [(0,0,0), (0,59,59), (1,0,0), (20,24,38), (23,59,59)]:
        now = int(datetime(2026,12,31,h,m,sec,tzinfo=korea).timestamp())
        assert now + accounts.login_age(now) == datetime(2027,1,1,1,tzinfo=korea).timestamp()


def test_signup_auto_login_is_persistent_only_on_signup_browser(browsers,site):
    original=browsers()
    now=time.time()
    pw=register(original)
    uid=original.headers["X-Galpi-Workspace"]
    data=example_data(original)
    other=browsers()
    assert other.get(SESSION).json()["workspace"] is None
    assert login(other,pw)==uid
    for client,age in ((original,accounts.REGISTERED_AGE),(other,accounts.login_age(int(now)))):
        expires=next(cookie.expires for cookie in client.cookies.jar if cookie.name==accounts.COOKIE)
        assert abs(expires-now-age)<10
    # Restore only the browser's persistent cookies after a process restart.
    again=browsers(Site.members(site.web.legacy,site.web.work,site.web.archive))
    again.cookies.update(original.cookies)
    again.headers["X-Galpi-Workspace"]=uid
    with patch.object(time,"time",return_value=now+2*86400):
        assert not other.get(SESSION).json()["workspace"]
        r=again.get(SESSION)
        assert r.json()["workspace"]==uid and len(r.headers.get_list("set-cookie"))==2
        assert not again.get(SESSION).headers.get_list("set-cookie")
        check_data(again,data)
    with patch.object(time,"time",return_value=now+accounts.REGISTERED_AGE+30):
        assert again.get(SESSION).json()["workspace"]==uid
        assert again.delete(SESSION).status_code==204
        assert not again.get(SESSION).json()["workspace"]
        # Even a copy made before logout cannot silently resurrect a revoked session.
        assert not original.get(SESSION).json()["workspace"]
        assert original.get(SIDEBAR).status_code==401
        assert not again.get(SESSION).headers.get_list("set-cookie")


def test_server_rejects_expired_auto_login_even_if_cookies_are_replayed(browsers):
    c=browsers()
    register(c)
    header="; ".join(f"{k}={v}" for k,v in c.cookies.items())
    with patch.object(time,"time",return_value=time.time()+accounts.REGISTERED_AGE+15):
        r=c.get(SESSION,headers={"cookie":header})
        assert not r.json()["workspace"] and "set-cookie" not in r.headers
        assert c.get(SIDEBAR,headers={"cookie":header}).status_code==401


def test_throttling_and_recovery(browsers):
    c=browsers()
    pw=register(c)
    for i in range(8):
        assert c.post(LOGIN,json={"email":EMAIL,"password":"no"}).status_code==401
    assert c.post(LOGIN,json={"email":EMAIL,"password":pw}).status_code==429
    with patch.object(time,'time',return_value=time.time()+301):
        assert c.post(LOGIN,json={"email":EMAIL,"password":pw}).is_success


def test_parallel_duplicate_registration_and_delivery(browsers):
    c1,c2=browsers(),browsers()
    delivered=[]
    c1.web.accounts.mailer=lambda email,pw:delivered.append((email,pw))
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts=list(pool.map(lambda c:c.post(REGISTER,json=dict(name=NAME,email=EMAIL,code=c.invite)),(c1,c2)))
    assert sorted(r.status_code for r in attempts)==[201,409] and len(delivered)==1
    _,otp=delivered[0]
    assert all(otp not in r.text for r in attempts)
    with ThreadPoolExecutor(max_workers=2) as pool:
        signin=list(pool.map(lambda c:c.post(LOGIN,json=dict(email=EMAIL,password=otp)),(c1,c2)))
    assert sorted(r.status_code for r in signin)==[200,401]


def test_smtp_disabled_and_message_not_returned_or_logged(browsers,monkeypatch,tmp_path):
    c=browsers()
    with patch("smtplib.SMTP_SSL", side_effect=AssertionError):
        assert not accounts.MailDelivery.configured()
        register(c)
    monkeypatch.setenv("GALPI_ACCOUNT_DELIVERY","smtp")
    with pytest.raises(ValueError):
        accounts.MailDelivery.configured()
    secret=tmp_path/'secret'
    secret.write_text(secrets.token_hex(16))
    for key,val in dict(HOST='mail.example.org',USER='galpi',PASSWORD_FILE=str(secret),FROM='galpi@example.org').items():
        monkeypatch.setenv('GALPI_SMTP_'+key,val)
    c.web.accounts.mailer=accounts.MailDelivery.configured()
    with patch("smtplib.SMTP_SSL") as server:
        r=c.post(REGISTER,json={"name":NAME,"email":SECOND,"code":c.invite})
        assert r.status_code==201 and r.json()==dict(email=SECOND,delivery='email')
        assert server.call_args.kwargs["context"].verify_mode==ssl.CERT_REQUIRED
        transport=server.return_value.__enter__.return_value
        transport.login.assert_called_once()
        message=transport.send_message.call_args.args[0]
        assert message['To']==SECOND and '30분' in message.get_content()
        otp=message.get_content().split("는 ")[1].split(" ")[0]
        assert otp not in r.text
        logged=c.post(LOGIN,json={"email":SECOND,"password":otp})
        assert logged.is_success
        permanent=logged.json()['password']
        assert permanent!=otp and permanent not in message.get_content()
        assert c.post(LOGIN,json={"email":SECOND,"password":otp}).status_code==401
        assert login(browsers(),permanent,SECOND)==c.get(SESSION).json()['workspace']
        with c.web.db() as db:
            assert_not_stored(db, secret.read_text(), otp, permanent)


def test_mail_failure_is_closed_and_expiration_is_recoverable(browsers):
    c=browsers()
    sent=[]
    def fail(email,pw):
        sent.append(pw)
        raise RuntimeError(pw)
    c.web.accounts.mailer=fail
    r=c.post(REGISTER,json={"name":NAME,"email":EMAIL,"code":c.invite})
    assert r.status_code==503 and r.json()=={"detail":"delivery"}
    assert sent[0] not in r.text
    assert c.post(LOGIN,json=dict(email=EMAIL,password=sent[0])).status_code==401
    c.web.accounts.mailer=lambda email,pw:sent.append(pw)
    assert c.post(REGISTER,json={"name":NAME,"email":EMAIL,"code":c.invite}).status_code==201
    with patch.object(time,'time',return_value=time.time()+accounts.MAIL_AGE+5):
        assert c.post(LOGIN,json=dict(email=EMAIL,password=sent[-1])).status_code==401
        assert c.post(REGISTER,json={"name":NAME,"email":EMAIL,"code":c.invite}).status_code==201
    assert len(sent)==3


def test_smtp_existing_data_only_linked_after_proof_on_original_browser(browsers,site):
    original=legacy_login(site)
    items=example_data(site)
    c,other=browsers(),browsers()
    c.cookies.set(web_access.COOKIE,site.cookies.get(web_access.COOKIE),domain='galpi.test')
    out=[]
    c.web.accounts.mailer=lambda email,pw:out.append((email,pw))
    r=c.post(REGISTER,json=dict(name=NAME,email=EMAIL,code=c.invite,link=True))
    assert r.status_code==201
    assert not c.get(SESSION).json()["workspace"] and not c.cookies.get(accounts.COOKIE)
    assert c.get(SESSION).json()["previous"]
    pending=c.post(REGISTER,json=dict(name=NAME,email=SECOND,code=c.invite,link=True))
    assert pending.status_code==409 and pending.json()["detail"]=="link_pending"
    assert len(out)==1
    otp=out[0][1]
    denied=other.post(LOGIN,json=dict(email=EMAIL,password=otp))
    assert denied.status_code==409 and denied.json()["detail"]=="original_browser"
    check_data(site,items)
    r=c.post(LOGIN,json=dict(email=EMAIL,password=otp))
    assert r.status_code==200 and r.json()["persistent"]
    assert c.get(SESSION).json()["workspace"]==original
    assert site.get(SIDEBAR).status_code==401
    assert login(other,r.json()["password"])==original
    check_data(other,items)


def test_auto_signup_rolls_back_link_if_account_setup_fails(browsers,site):
    original=legacy_login(site)
    c=browsers()
    c.cookies.set(web_access.COOKIE,site.cookies.get(web_access.COOKIE),domain='galpi.test')
    with patch.object(web_access,'ensure_libraries',side_effect=RuntimeError("synthetic_failure")):
        with pytest.raises(RuntimeError,match="synthetic_failure"):
            c.post(REGISTER,json=dict(name=NAME,email=EMAIL,code=c.invite,link=True))
    assert site.get(SESSION).json()['workspace']==original
    assert c.get(SESSION).json()['previous']
    assert not c.cookies.get(accounts.COOKIE)
    register(c,link=True)
    assert c.get(SESSION).json()['workspace']==original


def test_hosted_factory_requires_personal_account(site,tmp_path,monkeypatch):
    from pathlib import Path
    from galpi import website
    # Reuse only the local preview module, with empty static and data roots.
    (tmp_path/'chatnext').symlink_to(Path(__file__).resolve().parents[2]/'galpi/backend',target_is_directory=True)
    monkeypatch.setenv('GALPI_PREVIEW_DIR',str(tmp_path))
    monkeypatch.setenv('CHATNEXT_DATA',str(tmp_path/'example-guest'))
    from scripts.galpi_eval_store import provision
    provision(tmp_path/'example-members')
    provision(tmp_path/'example-guest', private=True)
    monkeypatch.setenv('GALPI_WORK_DATA',str(tmp_path/'example-members'))
    monkeypatch.delenv('GALPI_ACCOUNT_DELIVERY',raising=False)
    monkeypatch.delenv('CHATNEXT_LOCAL_URL',raising=False)
    bindings=list(zip((website.LUNA,website.SOLAR),site.models))
    app=website.create_site(bindings=bindings)
    with TestClient(app,base_url=HOST,headers={'Origin':HOST}) as c:
        c.code=site.code
        c.invite=site.invite
        assert c.get(SESSION).json()['accountLogin']
        assert c.post(UNLOCK,json=dict(code=site.code)).is_success
        assert c.get(ARCHIVE).is_success
        assert not c.get(SESSION).json()['workspace']
        assert c.get(LUNA+'/me').status_code==401
        register(c)
        assert c.get(LUNA+'/me').is_success
        assert c.get(SOLAR+'/me').is_success
        assert c.get(SESSION).json()['email']==EMAIL
        uid=c.headers["X-Galpi-Workspace"]
        tokens=c.cookies
    # Load a second app instance using the same test database and persisted cookies.
    with TestClient(website.create_site(bindings=bindings),base_url=HOST,headers={'Origin':HOST}) as c:
        c.cookies.update(tokens)
        assert c.get(SESSION).json()['workspace']==uid


def test_cleared_browser_cannot_recover_a_session_with_only_an_invitation(browsers):
    c=browsers()
    pw=register(c)
    uid=c.headers['X-Galpi-Workspace']
    data=example_data(c)
    c.cookies.clear()
    assert c.post(UNLOCK,json={'code':c.code}).is_success
    assert c.get(SESSION).json()['workspace'] is None
    assert c.get(SIDEBAR).status_code==401
    assert c.post(REGISTER,json=dict(name=NAME,email=EMAIL,code=c.invite)).status_code==409
    assert c.get(SOLAR+'/files/'+data[1]+'/download').status_code==401
    assert login(c,pw)==uid
    check_data(c,data)
    expires=next(item.expires for item in c.cookies.jar if item.name==accounts.COOKIE)
    assert abs(expires-time.time()-accounts.login_age(int(time.time())))<10


def test_old_invitation_does_not_auto_sign_in_a_mail_account_before_activation(browsers):
    c=browsers()
    pending=[]
    c.web.accounts.mailer=lambda email,pw:pending.append(pw)
    assert c.post(REGISTER,json=dict(name=NAME,email=EMAIL,code=c.invite)).is_success
    assert not c.get(SESSION).json()["workspace"]
    assert c.get(SIDEBAR).status_code==401
    other=browsers()
    verified=other.post(LOGIN,json=dict(email=EMAIL,password=pending[0]))
    assert verified.status_code==200 and verified.json()["persistent"] is False
    assert not c.get(SESSION).json()["workspace"]
    assert c.post(LOGIN,json=dict(email=EMAIL,password=pending[0])).status_code==401
    assert other.get(SESSION).json()["email"]==EMAIL


def test_first_question_creates_thread_atomically(browsers):
    c=browsers()
    register(c)
    path=SOLAR+"/chats/new/send"
    question=dict(text="별빛 독서회", approve=True, model="solar", auto_tools=True, parent=None)
    assert not c.post(path,json=dict(question, files=["unavailable"])).is_success
    assert c.get(SIDEBAR).json()["chats"]==[]
    stream=c.post(path,json=question)
    assert stream.is_success
    cid=stream.headers["X-Galpi-Chat"]
    first=c.get(LUNA+"/chats/"+cid).json()
    assert len(first["turns"])==1 and first["turns"][0]["question"]==question["text"]
    assert c.post(path,json=dict(question, parent=first["head"])).status_code==409
    assert len(c.get(SIDEBAR).json()["chats"])==1


def test_private_document_becomes_listed_only_after_first_message(browsers):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    cid = c.post(LUNA + "/chats?document=true").json()["id"]
    assert c.get(SIDEBAR).json()["chats"] == []
    assert c.get(SOLAR + "/chats").json() == []
    assert other.get(LUNA + "/chats/" + cid).status_code == 404
    send(c, SOLAR + "/chats/" + cid, "문서의 배경을 검토해 줘")
    row, = c.get(SIDEBAR).json()["chats"]
    assert row["id"] == cid and "배경" in row["title"]


@pytest.mark.parametrize("affected,delete",[(False,False),(False,True),(True,False),(True,True)])
def test_account_file_change_while_generating(browsers,site,affected,delete):
    import asyncio
    from threading import Event
    pc, other = browsers(), browsers()
    login(other,register(pc))
    def upload(name):
        return other.post(SOLAR+"/files",headers={"x-filename":name},content=name.encode()).json()["id"]
    unrelated=upload("unrelated.txt")
    attached=upload("active.txt")
    cid=pc.post(SOLAR+"/chats").json()["id"]
    chat=SOLAR+"/chats/"+cid
    parent=send(pc,chat,"Use attached material",files=[attached],history=True,use_attached=True)
    started,finish=Event(),Event()
    model=site.models[1]
    stream=model.stream
    async def wait(*args,**kw):
        started.set()
        assert await asyncio.to_thread(finish.wait,10)
        async for event in stream(*args,**kw):
            yield event
    model.stream=wait
    with ThreadPoolExecutor() as pool:
        pending=pool.submit(pc.post,chat+"/send",json=dict(text="Revise",approve=True,parent=parent,history=True))
        try:
            assert started.wait(6)
            target=LUNA+"/files/"+(attached if affected else unrelated)
            response=other.delete(target) if delete else other.put(target+"/permission",json={"enabled":False})
            assert response.is_success, response.text
        finally:
            finish.set()
        result=pending.result()
        result.raise_for_status()
    turns=pc.get(chat).json()["turns"]
    assert turns[-1]["status"]==("cancelled" if affected else "completed"),turns[-1]["receipts"]
    assert turns[-1]["question"]=="Revise"
    assert bool(turns[-1]["answer"])!=affected
    assert pc.get(SOLAR+"/turns/"+parent+"/references/1").is_success!=affected


def test_privacy_notice_is_one_time_per_account_and_does_not_grant_consent(browsers):
    a, b, other = browsers(), browsers(), browsers()
    path = "/work/privacy-notice"
    assert a.put(path).status_code in (401, 403)
    password = register(a)
    register(other, SECOND)
    assert a.put("/work/model-improvement", content="false").status_code == 204
    assert a.put(path, headers={"Origin": "https://other.invalid"}).status_code == 403
    assert a.put(path, headers={"X-Galpi-Workspace": other.headers["X-Galpi-Workspace"]}).status_code == 403
    assert a.get(SESSION).json()["showPrivacyNotice"]
    assert a.put(path).status_code == a.put(path).status_code == 204
    login(b, password)
    session = b.get(SESSION).json()
    assert not session.get("showPrivacyNotice")
    assert session["modelImprovement"] is False
    assert other.get(SESSION).json()["showPrivacyNotice"]


def test_model_improvement_account_preference(browsers):
    a, b, other = browsers(), browsers(), browsers()
    path = "/work/model-improvement"
    assert a.put(path, content="true").status_code in (401,403)
    password = register(a)
    register(other, SECOND)
    assert a.get(SESSION).json()["modelImprovement"] is True
    assert a.put(path,content="false",headers={"Origin":"https://other.invalid"}).status_code==403
    assert a.put(path,content="false",headers={"X-Galpi-Workspace":other.headers["X-Galpi-Workspace"]}).status_code==403
    assert a.put(path,content="1").status_code==400
    assert a.put(path,content="false").status_code==204
    login(b,password)
    assert b.get(SESSION).json()["modelImprovement"] is False
    assert other.get(SESSION).json()["modelImprovement"] is True
    assert b.put(path,content="true").status_code==204
    assert a.get(SESSION).json()["modelImprovement"] is True


def test_screen_id_signup_and_recovery(browsers):
    device, phone = browsers(), browsers()
    handle = "Trial_26"
    body = dict(name=NAME, email=handle, code=device.invite)
    assert device.post(REGISTER, json={**body,"code":"wrong"}).status_code == 403
    for invalid in ("a b", ".invalid", "a"*33, "id\n", "bad@local"):
        assert device.post(REGISTER, json={**body,"email":invalid}).status_code == 400
    password = register(device, handle)
    uid = device.get(SESSION).json()["workspace"]
    assert phone.post(REGISTER, json={**body,"email":handle.lower()}).status_code == 409
    assert login(phone, password, handle.lower()) == uid
    code = device.post("/work/account/recovery-code", json=dict(email=handle,workspace=uid)).json()["recovery"]
    fresh = browsers()
    proof = dict(email=handle,recovery=code)
    replacement = fresh.post("/work/account/recover",json=proof).json()["password"]
    assert fresh.post("/work/account/recover",json=proof).status_code == 401
    assert not phone.get(SESSION).json()["workspace"]
    assert phone.post(LOGIN,json=dict(email=handle,password=password)).status_code == 401
    assert login(phone, replacement, handle) == uid


def test_operator_trial_entry(browsers):
    from galpi import trial_entry
    c, other = browsers(), browsers()
    path = trial_entry.PATH
    assert c.get(path).headers["cache-control"] == "private, no-store, no-transform"
    assert c.get(path+".js").status_code == 200
    with c.web.accounts.db() as db:
        token, end = trial_entry.issue(db)
        expired, _ = trial_entry.issue(db)
        db.execute("UPDATE settings SET value='1' WHERE name=?", (web_access.key("test-entry",expired),))
    assert c.post(path, json={"code":expired}).status_code == 403
    assert c.post(path, json={"code":token,"workspace":"a"*32}).status_code == 400
    assert c.post(path, json={"code":token},headers={"origin":FRAME}).status_code == 403
    register(other)
    assert other.post(path,json={"code":token}).status_code == 409
    assert c.post(path,json={"code":token}).status_code == 204
    assert browsers().post(path,json={"code":token}).status_code == 403
    details=c.get(SESSION+"?startup=1").json()
    assert details["workspace"] and not details.get("operations") and not details["signupDevice"]
    assert not details["modelImprovement"] and details["workspace"] != other.get(SESSION).json()["workspace"]
    with c.web.accounts.db() as db:
        value=details["workspace"]+":"+str(end)
        assert db.execute("UPDATE settings SET value=? WHERE value=? AND name GLOB 'work.account-session.*'",
                          (details["workspace"]+":1",value)).rowcount == 1
    assert not c.get(SESSION).json()["workspace"]
    assert c.get(SIDEBAR).status_code == 401


def test_private_practice_lifecycle(browsers):
    from galpi.experience import _key
    a, b = browsers(), browsers()
    path = SOLAR + "/experience"
    assert a.get(path).status_code in (401, 403)
    password = register(a)
    register(b, SECOND)
    assert a.get(SOLAR + "/me").json()["experience"]
    initial = a.get(path).json()
    assert initial["installed"] and not initial["documents"]
    data = dict(action="save", title="창작", body="only-in-practice", revision=initial["revision"])
    doc = a.post(path, json=data).json()
    assert a.post(path, json=data).status_code == 409
    assert not b.get(path).json()["documents"]
    assert b.post(path, json=dict(data, id=doc["documents"][0]["id"])).status_code == 404
    assert a.post(path, json=dict(data, owner="other")).status_code == 422
    for route in ("/me", "/memories", "/files", "/workspaces"):
        result = a.get(SOLAR + route)
        assert result.is_success and "only-in-practice" not in result.text
    kept = a.post(path, json=dict(action="keep", revision=doc["revision"])).json()
    assert not kept["installed"] and kept["documents"][0]["kept"]
    assert not kept["samples"] and a.get(path+"/sample/0").status_code == 404
    other = browsers()
    login(other, password)
    assert other.get(LUNA + "/experience").json() == kept
    # Account created before rollout, with no installation marker.
    uid = b.headers["X-Galpi-Workspace"]
    with b.web.accounts.db() as db:
        db.execute("DELETE FROM settings WHERE name=?", (_key(uid),))
    assert b.get(path).json()["installed"] and b.get(SOLAR + "/me").json()["experience"]
    assert b.get(path+"/sample/0").status_code == 200
    removed = b.post(path, json=dict(action="keep", revision="")).json()
    assert not b.get(path).json()["installed"] and not b.get(SOLAR + "/me").json()["experience"]
    assert b.post(path, json=dict(action="install", revision=removed["revision"])).json()["installed"]


def test_owned_attachment_rechecks_access_after_unrelated_change(browsers):
    c = browsers()
    register(c)
    path = LUNA+'/chats/'+c.post(LUNA+'/chats').json()['id']

    def upload(name):
        return c.post(LUNA+'/files', headers={'x-filename':name+'.txt'}, content=name.encode()).json()['id']

    doc = upload("citation_keep")

    assert c.put(LUNA+'/files/'+doc+'/permission',json=dict(enabled=True)).is_success
    turn = send(c,path,"질문",model="solar",files=[doc],use_attached=True)
    ref = LUNA+'/turns/'+turn+'/references/'
    assert c.get(ref+"1").is_success
    with c.web.work.state.store.db() as db:
        c.web.work.state.store.invalidate(db, "@account-"+c.headers["X-Galpi-Workspace"])
    assert c.get(ref+"1").json()["source"] == doc
    assert c.get(ref+"2").json()["excerpt"] == "citation_keep"
    assert c.put(LUNA+'/files/'+doc+'/permission',json=dict(enabled=False)).is_success
    assert c.get(ref+"1").status_code == c.get(ref+"2").status_code == 404


@pytest.mark.parametrize("distributed", [False, True])
def test_preload_revision(browsers, distributed):
    from galpi.onedit.policy import SCOPES, WIRE
    from tests.galpi.test_onedit import LOCAL

    a, other, second = browsers(), browsers(), browsers()
    password = register(a)
    register(other, SECOND)
    login(second, password)
    editor = a.web.work.state.onedit
    editor.distributed = distributed
    own = a.post(LUNA+"/chats").json()["id"]
    foreign = other.post(LUNA+"/chats").json()["id"]
    owner = "@account-"+a.headers["X-Galpi-Workspace"]

    def revision():
        with editor.store.db() as db:
            editor.store.invalidate(db, owner)

    def preload():
        grant = a.post(LUNA+"/onedit/session", json=dict(chat="", preload=True, release=STAMP)).json()
        return grant, editor.admit(grant["ticket"], "")

    grant, cookie = preload()
    revision()
    assert editor.has_asset_grant(cookie)
    data = dict(**WIRE, sessionId=grant["sessionId"], sessionProof=grant["sessionProof"], origin=HOST)
    assert editor.authorize(dict(data, method="connect", permissions=list(SCOPES)), cookie)
    assert editor.authorize(dict(data, method="getState", binding=LOCAL), cookie)
    assert not editor.authorize(dict(data, method="exportDocument", binding=LOCAL), cookie)

    def bind(client, chat):
        return client.post(LUNA+"/onedit/bind-chat", json=dict(sessionId=grant["sessionId"], chat=chat))

    assert bind(a, foreign).status_code == 403
    assert bind(second, own).status_code == 403
    assert bind(a, own).is_success
    assert editor.has_asset_grant(cookie)
    revision()
    assert not editor.has_asset_grant(cookie)
    assert not editor.authorize(dict(data, method="getState", binding=LOCAL), cookie)
    assert bind(a, own).status_code == 403

    _, cookie = preload()
    revision()
    assert editor.has_asset_grant(cookie)
    assert a.delete(SESSION).status_code == 204
    assert not editor.has_asset_grant(cookie)


def test_library_only_pin_and_mixed_sidebar(browsers):
    from galpi.onedit.reading import render

    a, other = browsers(), browsers()
    register(a)
    register(other, SECOND)
    recent = LUNA + "/teams/recent-documents"
    source = a.post(LUNA+"/files", headers={"x-filename":"meeting.hwpx"},
                    content=render("회의 자료")).json()["id"]
    text = a.post(LUNA+"/files", headers={"x-filename":"note.txt"}, content=b"note").json()["id"]
    assert a.put(recent+"/source-"+text+"?pinned=true").status_code == 404
    link = recent+"/source-"+source+"?pinned=true"
    assert other.put(link).status_code == 404
    assert a.put(link).is_success
    doc, = a.get(recent).json()
    assert doc["source"] == source and doc["pinned"] and not doc["recent"]
    assert other.get(recent).json() == []
    chat = a.post(LUNA+"/chats").json()["id"]

    def move(item, anchor=None):
        version = a.get(SIDEBAR).json()["version"]
        return a.post(SIDEBAR,json=dict(version=version, action="move", id=item,
                                       anchor=anchor, to="pinned", after=True))

    assert move(chat).is_success
    key = "doc:"+doc["key"]
    assert move(key,chat).json()["pinSlots"] == [[key,1]]
    second = a.post(LUNA+"/chats").json()["id"]
    assert move(second,key).json()["pinSlots"] == [[key,1]]
    assert a.post(SIDEBAR, json=dict(version=a.get(SIDEBAR).json()["version"],
                                     action="unpin", id=chat)).json()["pinSlots"] == [[key,0]]
    assert move("doc:missing",chat).status_code == 404
    assert move(chat,key).json()["pinSlots"] == [[key,0]]
    assert a.put(recent+"/"+doc["key"]+"?pinned=false").is_success
    assert not a.get(recent).json()
    assert move(key,chat).status_code == 404


def test_search_folder_independent_of_turn_scope(browsers):
    a, other = browsers(), browsers()
    register(a)
    register(other, SECOND)
    cid, _ = example_data(a)
    project = a.get(SIDEBAR).json()["projects"][0]
    path = SOLAR+"/chats?q=original"
    row, = a.get(path).json()
    assert row["id"] == cid and row["project"] == project["id"]
    assert not row["scope"]
    assert other.get(path).json() == []
    for target in ("pinned", "recent"):
        assert a.post(SIDEBAR, json=dict(version=a.get(SIDEBAR).json()["version"],
                      action="move", id=cid, to=target)).is_success
        row, = a.get(path).json()
        assert row["project"] == (project["id"] if target=="pinned" else None)
        assert not row["scope"]


def test_sidebar_child_created_in_own_tree(browsers):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)

    def add(account, title, **options):
        return account.post(SIDEBAR, json=dict(action="addProject", title=title,
            version=account.get(SIDEBAR).json()["version"], **options))

    parent = add(a, "온누리사업").json()["projects"][-1]
    assert add(b, "다른 계정", parent=parent["space"]).status_code == 404
    for title in ["실무팀", "분과", "세부과제"]:
        tree = add(a, title, parent=parent["space"]).json()["projects"]
        child = next(item for item in tree if item["title"] == title)
        assert child["parent"] == parent["id"]
        assert child in a.get(SIDEBAR).json()["projects"]
        parent = child
