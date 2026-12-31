import ssl
from urllib.parse import parse_qs, urlsplit

import httpx

from tests.galpi.test_collection_works_login import (
    CONNECT, CALLBACK, MAIL, works, authenticate, JOBS, manager, browsers, site, register, SECOND,
)

LOOKUP = JOBS + "/directory"
GROUPS = JOBS + "/groups"


def connect(manager, lab, kind, expected):
    url = manager.post(CONNECT + "?" + kind + "=true").json()["url"]
    assert url.startswith(lab.base + "/")
    assert parse_qs(urlsplit(url).query)["scope"] == [expected]
    approval = httpx.get(url, verify=ssl.create_default_context(cafile=lab.ca), trust_env=False)
    assert manager.get(approval.headers["Location"]).status_code == 200
    assert manager.post(CALLBACK).status_code == 204
    return manager.get(MAIL).json()["works"]


def test_member_only_paging_and_grant_changes(manager, works):
    authenticate(manager, works)
    old = dict(generation=manager.get(MAIL).json()["works"]["generation"])
    assert manager.post(LOOKUP, json=old).status_code == 403
    state = connect(manager, works, "contacts", "mail.read contact.read")
    assert state["canReadContacts"] and not state["canSend"]
    assert manager.post(LOOKUP, json=old).status_code == 409
    works.page_size = 1
    works.tags[works.account] = [dict(contactTagId=k, contactTagName=k, type="USER") for k in "ab"]
    works.contacts[works.account] = [
        dict(organizations=[dict(name="가람시")], contactName=dict(lastName="김",firstName="담당"),
             emails=[dict(email="old@example.org"),dict(email="A@example.org",primary=True)], contactTagIds=["a"]),
        dict(organizations=[], emails=[], contactTagIds=["a"]),
        dict(organizations=[dict(name="누리군")], contactTagIds=["b"])]
    works.expired.update(works.access)
    op = dict(generation=state["generation"])
    assert len(manager.post(LOOKUP, json=op).json()) == 2
    assert works.calls["refresh_token"] == 1
    op["tag"] = "a"
    assert manager.post(LOOKUP, json=op).json() == [
        dict(name="가람시",person="김담당",email="a@example.org"),dict(name="",person="",email="")]
    for fault in ("fail","loop"):
        works.directory_fault = fault
        assert manager.post(LOOKUP, json=op).status_code == 503
    works.directory_fault = ""
    works.account = "other@example.org"
    new = connect(manager, works, "send", "mail contact.read")
    assert new["canSend"] and new["canReadContacts"]
    assert manager.post(LOOKUP, json=op).status_code == 409
    assert manager.post(LOOKUP, json=dict(generation=new["generation"],tag="")).json() == []
    assert not works.sent


def test_saved_groups_private_and_versioned(manager, browsers):
    other = browsers()
    register(other, SECOND)
    row = dict(name="가람시",email="a@example.org")
    data = dict(title="교육",rows=[row,row])
    entry, = manager.post(GROUPS,json=data).json()
    assert entry["rows"] == [row]
    assert other.get(GROUPS).json() == []
    assert manager.post(GROUPS,json=data).status_code == 409
    delete = dict(title="교육",revision=entry["revision"])
    assert other.post(GROUPS,json=delete).status_code == 409
    assert manager.post(GROUPS,json=dict(**delete,rows=[dict(name="나",email="a@b,c@d")])).status_code == 422
    assert manager.get(GROUPS).json() == [entry]
    assert manager.post(GROUPS,json=delete).json() == []


def test_only_approved_directory_and_organization_members(manager, works):
    state = connect(manager, works, "directory", "mail.read contact.read directory.read")
    op = dict(generation=state["generation"], directory=True, search="가상")
    result = manager.post(LOOKUP, json=op).json()
    assert [g["name"] for g in result["groups"]] == ["가상행정과", "가상실무단"]
    assert result["people"] == [dict(email="manager@example.test", name="가상행정과", person="김담당")]
    for group in result["groups"]:
        assert manager.post(LOOKUP, json=dict(op, group=group["id"])).json() == result["people"]
    assert manager.post(LOOKUP, json=dict(op, group="group:other")).status_code == 403
    assert not manager.post(MAIL + "/works/disconnect").json()["works"]["connected"]
    state = connect(manager, works, "contacts", "mail.read contact.read")
    assert manager.post(LOOKUP, json=op).status_code == 409
    op.update(generation=state["generation"])
    assert manager.post(LOOKUP, json=op).status_code == 403
