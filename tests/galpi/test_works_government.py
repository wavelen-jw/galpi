"""Synthetic tenant. No external DNS, accounts, mail delivery or live application keys."""
import json
import os
from types import SimpleNamespace

import jwt
import pytest
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from galpi import works_government as gov, works_auth as auth
from tests.galpi.test_connector_control import lab, notes_lab, browsers, site, settings, post, office_browser
from tests.galpi.test_collection import JOBS

MAIL = JOBS + "/mail"
LINK = MAIL + "/works/connect"


@pytest.fixture
def government(lab, monkeypatch, tmp_path):
    c, member, portal, _, _, restart, _ = lab
    uid = c.headers["X-Galpi-Workspace"]
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    profile = dict(org=portal.issuer, ref="alpha-mail", environment="alpha",
                   auth_host="auth.example.test", api_host="api.example.test",
                   ips=["10.77.22.11","10.77.22.12","10.77.22.13"],
                   service_account="service@example.test",client_id="example-client",
                   secret_file="app.token",private_key_file="sign.pem",
                   members={uid:"member@example.test"},permissions=["mail.read","mail","contact.read"])
    conf = dict(origin=c.web.config.host,key=Fernet.generate_key().decode(),profiles=[profile])
    for name, data in [("sign.pem",key.private_bytes(serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,serialization.NoEncryption())),
            ("app.token",b"mock-secret"),("government.json",json.dumps(conf).encode())]:
        path=tmp_path/name
        path.write_bytes(data)
        path.chmod(0o600)
    monkeypatch.setenv(gov.FILE,str(path))
    mock=SimpleNamespace(c=c, uid=uid,other=member("other"),path=path,config=conf,
        fail=False,requests=[],tls=[],draft=dict(ref=profile["ref"],users=[uid],permissions=["mail.read"],revision=0))
    class Probe:
        def __init__(self,host,ip,trust):
            mock.tls.append((host,ip))

        def connect(self):
            if mock.fail:
                raise OSError

        def close(self):
            pass

    def remote(config,url,*,form=None,token=None,**kw):
        mock.requests.append(url)
        if form:
            assert url=="https://auth.example.test/oauth2/v2.0/token"
            claims=jwt.decode(form["assertion"],key.public_key(),algorithms=["RS256"])
            assert claims["iss"]==profile["client_id"] and claims["sub"]==profile["service_account"]
            assert claims["delegated_user"]=="member@example.test" and claims["exp"]-claims["iat"]==300
            assert form["grant_type"]=="urn:ietf:params:oauth:grant-type:jwt-bearer"
            assert form["client_secret"]=="mock-secret"
            return dict(token_type="Bearer",access_token="mock-access",expires_in=3600,scope=form["scope"])
        assert url.startswith("https://api.example.test/v1.0/users/member%40example.test/")
        assert token=="mock-access"
        if mock.fail:
            raise auth.Rejected(auth.LOGIN)
        return dict(count=1)
    monkeypatch.setattr(gov,"Pinned",Probe)
    monkeypatch.setattr(auth,"request",remote)
    return mock


def enable(g):
    result=post(g.c,"works.test",**g.draft)
    assert result["ok"]
    post(g.c,"works.apply",proof=result["proof"],**g.draft)
    return result


def test_mail_controls(government):
    g=government
    c=g.c
    post(g.other,"works.list",status=403)
    state=post(c,"works.list")
    assert state["profiles"] and not state["enabled"]
    assert not any(s in str(state) for s in ("member@example","mock-secret","example-client","sign.pem"))
    post(c,"works.test",**dict(g.draft,users=[g.other.headers["X-Galpi-Workspace"]]),status=400)
    post(c,"works.test",**dict(g.draft,api_host="bad.example"),status=400)
    result=post(c,"works.test",**g.draft)
    assert result["ok"] and len(set(g.tls))==6 and not g.requests
    post(c,"works.apply",proof=result["proof"],**dict(g.draft,permissions=["mail.read","mail"]),status=409)
    post(c,"works.apply",proof=result["proof"],**g.draft)
    post(c,"works.apply",proof=result["proof"],**g.draft,status=409)
    assert not g.other.get(MAIL).json()["works"]["available"]
    assert c.post(LINK).status_code==503 and not g.requests
    assert c.post(LINK+"?send=true&consent=true").status_code==503 and not g.requests
    assert c.post(LINK+"?consent=true").status_code==200
    assert c.get(MAIL).json()["works"]["connected"]
    session=auth.Session(c.web.connectors.store,g.uid)
    assert session.get("/mailfolders")==dict(count=1)
    assert post(c,"works.list")["linked"]==1
    g.fail=True
    assert not post(c,"works.test",**dict(g.draft,revision=1))["ok"]
    assert c.get(MAIL).json()["works"]["connected"]
    post(c,"works.pause",revision=1)
    with pytest.raises(auth.Interrupted):
        session.access()
    assert not c.get(MAIL).json()["works"]["available"]
    assert post(c,"works.list")["linked"]==0
    assert "mock-access" not in str(post(c,"works.list"))


def test_rotation_and_consent(government):
    g=government
    c=g.c
    g.draft["permissions"]+=["mail","contact.read"]
    proof=post(c,"works.test",**g.draft)["proof"]
    (g.path.parent/"app.token").write_text("different")
    post(c,"works.apply",proof=proof,**g.draft,status=409)
    (g.path.parent/"app.token").write_text("mock-secret")
    enable(g)
    assert c.post(LINK+"?consent=true&send=true").is_success
    assert c.post(LINK+"?consent=true&contacts=true").is_success
    rights=c.get(MAIL).json()["works"]
    assert rights["canSend"] and rights["canReadContacts"]
    session=auth.Session(c.web.connectors.store,g.uid)
    assert session.get("/contacts",directory=True)==dict(count=1)
    assert session.access(rejected="mock-access")=="mock-access"
    assert c.post(MAIL+"/works/disconnect").is_success
    with pytest.raises(auth.Interrupted):
        session.access()
    g.config["profiles"][0]["ips"][0]="192.0.2.1"
    g.path.write_text(json.dumps(g.config))
    assert post(c,"works.list")["blocked"]
    assert not c.get(MAIL).json()["works"]["available"]
    post(c,"works.pause",revision=1)


@pytest.mark.skipif(not os.getenv("OFFICE_CHROME"),reason="requires local Chromium")
def test_government_browser(government,lab,tmp_path):
    from playwright.sync_api import expect
    def exercise(page, ui, shot):
        def w(key):
            return page.locator("#works-"+key)
        w("tab").click()
        expect(w("profile")).to_have_value("alpha-mail")
        w("guide").locator("summary").click()
        expect(w("guide")).to_contain_text("이관 전에")
        shot("guide")
        w("guide").locator("summary").click()
        w("users").locator("input").check()
        w("test").click()
        expect(w("apply")).to_be_enabled()
        shot("tested")
        w("apply").click()
        expect(w("status")).to_contain_text("사용 중")
        government.fail=True
        w("test").click()
        expect(w("report")).to_contain_text("유지")
        expect(w("apply")).to_be_disabled()
        shot("failed")
        w("pause").click()
        expect(w("status")).to_contain_text("중지")
        page.set_viewport_size(dict(width=390,height=844))
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        shot("mobile")
    office_browser(lab,tmp_path,exercise)


def test_government_preflight_and_send(government,monkeypatch):
    from datetime import date
    from galpi import collection
    from tests.galpi.test_website import FRAME
    monkeypatch.setattr(collection,"today",lambda:date(2026,12,28))
    from galpi.connector_install import inspect_installation
    from tests.galpi.test_collection_dispatch import create
    g=government
    report=inspect_installation(g.config["origin"])
    assert report["worksProfiles"]==report["worksAccounts"]==1 and not g.requests and not g.tls
    g.draft["permissions"].append("mail")
    enable(g)
    c=g.c
    assert c.post(LINK+"?consent=true").is_success
    link=SimpleNamespace(panel={"origin":FRAME,"phase":3},store=c.web.work.state.store)
    monkeypatch.setattr(c.web,"team_link",link)
    monkeypatch.setattr(c.web.work.state,"team_link",link)
    board=create(c)
    path=JOBS+"/"+board["id"]+"/dispatch"
    rows=c.get(path+"?mode=request").json()["rows"]
    key=next(r["key"] for r in rows if not r["reason"])
    def attempt():
        status=c.get(MAIL).json()["works"]
        return c.post(path,json=dict(mode="request",keys=[key],generation=status["generation"]))
    assert attempt().status_code==403
    assert c.post(LINK+"?consent=true&send=true").is_success
    assert attempt().json()=={key:"accepted"}
    assert g.requests[-1].endswith("/member%40example.test/mail")


def test_pinned_tls_uses_hostname(monkeypatch):
    from pathlib import Path
    from contextlib import closing
    import socket
    import ssl
    from scripts.galpi_test_works import WorksLab
    with WorksLab() as lab:
        original=socket.create_connection
        def local(address,timeout):
            assert address==("10.77.22.11",443)
            return original(("127.0.0.1",lab.server.server_port),timeout)
        monkeypatch.setattr(socket,"create_connection",local)
        for host in ["localhost","wrong.example.test"]:
            with closing(gov.Pinned(host,"10.77.22.11",Path(lab.ca).read_bytes())) as conn:
                if host=="localhost":
                    conn.connect()
                else:
                    with pytest.raises(ssl.SSLCertVerificationError):
                        conn.connect()


def test_expired_test_and_revoked_user(government, monkeypatch):
    from galpi import works_admin
    g=government
    result=post(g.c,"works.test",**g.draft)
    with monkeypatch.context() as patch:
        patch.setattr(works_admin,"now",lambda:auth.now()+301)
        post(g.c,"works.apply",proof=result["proof"],**g.draft,status=409)
    enable(g)
    g.fail=True
    assert g.c.post(LINK+"?consent=true").status_code==503
    assert not g.c.get(MAIL).json()["works"]["connected"]
    g.fail=False
    assert g.c.post(LINK+"?consent=true").is_success
    store=g.c.web.connectors.store
    held=auth.Session(store,g.uid)
    store.works_organizations[g.uid]="other"
    with pytest.raises(auth.Interrupted):
        held.access()
    assert not g.c.get(MAIL).json()["works"]["available"]
