"""Disposable accounts and portal. No external connection or real credentials."""
import json
import time

import pytest

from galpi.institution import Institution, VerifiedIdentity
from galpi.model_usage import Settings
from tests.galpi.test_institution_oauth import office, login, settings, browsers, site, SESSION, expire


def test_mapping(monkeypatch, tmp_path):
    uid = "a" * 32
    row = dict(workspace=uid, subject="member")
    scope = {"galpi.verified_identity": VerifiedIdentity("one", "member", "s", int(time.time())+300)}
    legacy = Institution(dict(issuer="one", links=[row]))
    linked = Institution(dict(issuer="one", links=[dict(row, org="가청")]))
    assert Settings(legacy).orgs[uid] == "one"
    assert Settings(linked).orgs[uid] == "가청"
    assert legacy.resolve(scope)[1] != linked.resolve(scope)[1]
    for invalid in ("", " 가청", "A"*129, None):
        with pytest.raises(ValueError):
            Institution(dict(issuer="one", links=[dict(row, org=invalid)]))
    path = tmp_path/"usage.json"
    monkeypatch.setenv("GALPI_USAGE_CONFIG", str(path))
    path.write_text(json.dumps(dict(organizations={uid: "나청"})))
    with pytest.raises(ValueError, match="invalid_GALPI_USAGE_CONFIG"):
        Settings(linked)


def test_linked_org_requires_fresh_login(office):
    uid = office.web.institution.links["staff"]
    office.web.institution.organizations[uid] = "가청"
    login(office)
    expire(office, False)
    assert office.get(SESSION).json()["workspace"] == uid
    office.web.institution.organizations[uid] = "나청"
    assert not office.get(SESSION).json()["workspace"]
