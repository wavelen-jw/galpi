"""Simulated trusted middleware, real Galpi cookies and account data."""
from contextlib import closing
from dataclasses import replace
import json
import time

import pytest
from fastapi.testclient import TestClient

from galpi.institution import Institution, VerifiedIdentity
from galpi.website import Site
from tests.galpi.test_accounts import (
    browsers, site, register, example_data, check_data, HOST, SESSION, LOGIN, REGISTER, SIDEBAR,
)

SSO = "/work/account/institution"


def test_institution_switch(browsers, site, tmp_path, monkeypatch):
    c = browsers()
    register(c)
    uid = c.headers["X-Galpi-Workspace"]
    data = example_data(c)
    assert c.post(SSO, json={}).status_code == 404
    config = tmp_path / "links.json"
    config.write_text(json.dumps(dict(issuer="office", links=[dict(subject="member-a", workspace=uid)])))
    monkeypatch.setenv("GALPI_AUTH_MODE","institution")
    monkeypatch.setenv("GALPI_INSTITUTION_LINKS",str(config))
    app = Site.members(site.web.legacy,site.web.work,site.web.archive)
    valid = VerifiedIdentity("office","member-a","portal-login-a",int(time.time())+300)
    identity = None

    async def verified(scope, receive, send):
        await app({**scope, "galpi.verified_identity":identity}, receive, send)

    # The site fixture already owns the shared backend lifespan.
    with closing(TestClient(verified,base_url=HOST,headers={"Origin":HOST,"X-Galpi-Workspace":uid})) as s:
        s.cookies.update(c.cookies)
        assert s.get(SESSION).json()["institutionLogin"]
        monkeypatch.delenv("GALPI_CLOSED_ATTACHMENTS_APPROVED", raising=False)
        assert not s.get(SESSION).json().get("closedAttachmentsApproved")
        monkeypatch.setenv("GALPI_CLOSED_ATTACHMENTS_APPROVED", "1")
        assert s.get(SESSION).json()["closedAttachmentsApproved"]
        assert not c.get(SESSION).json().get("closedAttachmentsApproved")
        assert not s.get(SESSION).json()["workspace"]
        for url in [LOGIN, REGISTER, "/work/account/recover", "/work/account/recovery-code"]:
            assert s.post(url, json={}).status_code == 403
        for identity in [None,vars(valid),replace(valid,subject="unknown"),replace(valid,issuer="other"),
                         replace(valid,expires_at=int(time.time())-1)]:
            assert s.post(SSO,json={},headers={"X-Remote-User":"member-a"}).status_code == 401
        identity = valid
        assert not s.get(SESSION).json()["workspace"]
        assert s.post(SSO,json={"workspace":uid}).status_code == 400
        assert s.post(SSO,json={},headers={"Origin":"https://example.org"}).status_code == 403
        r=s.post(SSO,json={})
        assert r.status_code==200 and r.json()=={"ok":True}
        cookie = next(v for v in r.headers.get_list("set-cookie") if "galpi-account=" in v)
        assert int(cookie.split("Max-Age=")[1].split(";")[0]) <= 300
        assert valid.subject not in s.get(SESSION).text and valid.session_id not in s.get(SESSION).text
        assert s.get(SESSION).json()["workspace"] == uid
        check_data(s,data)
        for identity in [None,replace(valid,session_id="next"),replace(valid,expires_at=1)]:
            assert not s.get(SESSION).json()["workspace"]
            assert s.get(SIDEBAR).status_code==401
        identity = valid
        assert s.delete(SESSION).status_code==204
        assert not s.get(SESSION).json()["workspace"]
    check_data(c,data)


def test_reject_ambiguous_config(monkeypatch):
    monkeypatch.setenv("GALPI_AUTH_MODE","institution")
    monkeypatch.delenv("GALPI_INSTITUTION_LINKS",raising=False)
    with pytest.raises(ValueError):
        Institution.configured()
    a = dict(subject="a", workspace="a"*32)
    for b in [dict(a,subject="b"),dict(a,workspace="b"*32),dict(a,subject=""),dict(a,workspace="bad")]:
        with pytest.raises(ValueError):
            Institution(dict(issuer="office",links=[a,b]))

def test_reject_unprovisioned_link(site):
    with site.web.db() as db, pytest.raises(ValueError, match="active account"):
        # Set up account tables with no approved account.
        Site.members(site.web.legacy,site.web.work,site.web.archive)
        Institution(dict(issuer="office", links=[dict(subject="new", workspace="a"*32)])).validate(db)
