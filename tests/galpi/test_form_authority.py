"""Synthetic invitations, session revocation and document retention on isolated PostgreSQL."""
from datetime import date
from types import SimpleNamespace
from uuid import uuid4

import pytest

from galpi import collection, email_login, form_agent, form_links, form_writer, market_access, weekly_plan
from galpi.backend.store import dump
from tests.galpi.test_collection import JOBS, SECOND, invitation, manager, register, start
from tests.galpi.test_form_receipts import GUEST, MEMBER, upload
from tests.galpi.test_teams import browsers, site


def workspace(c):
    return c.headers["X-Galpi-Workspace"]


def opened(c, base, target):
    link = invitation(target)
    current = c.post(base + "/receive", json=link)
    assert current.is_success
    return dict(link, version=current.json()["version"], attempt=uuid4().hex)


def denied(c, base, link, code):
    for action in ("status", "receive"):
        data = link if action == "status" else invitation(link)
        response = c.post(base + "/" + action, json=data)
        assert response.status_code == code
        assert not {"file", "receipt", "latest", "version"}.intersection(response.json())
    assert upload(c, base + "/submit", link).status_code == code


@pytest.mark.parametrize("base", [GUEST, MEMBER])
def test_closed_expired_withdrawn_link_does_not_replay_receipt(manager, browsers, monkeypatch, base):
    job = start(manager, names=["교육과"]).json()
    target = job["targets"][0]
    client = browsers()
    if base == MEMBER:
        register(client, SECOND)
    link = opened(client, base, target)
    receipt = upload(client, base + "/submit", link).json()["receipt"]
    with manager.web.db() as db:
        db.execute("INSERT INTO collection_closures(job,closed,receipt) VALUES(?,?,?)",
                   (job["id"], 1, dump({"id": "closed"})))
    denied(client, base, link, 423)
    with manager.web.db() as db:
        db.execute("DELETE FROM collection_closures WHERE job=?", (job["id"],))
    with monkeypatch.context() as clock:
        clock.setattr(collection, "today", lambda: date(2027, 2, 1))
        denied(client, base, link, 410)
    assert client.post(base + "/status", json=link).json()["latest"]["receipt"] == receipt
    path = JOBS + "/" + job["id"]
    assert manager.post(path + "/" + target["id"] + "/reissue",
                        json=dict(previous=link["token"], stop=True)).is_success
    denied(client, base, link, 410)
    history = manager.get(path).json()["targets"][0]["history"]
    assert [row["id"] for row in history] == [receipt["id"]]


def test_organization_transfer_and_account_suspension_recheck_current_grants(manager, browsers, monkeypatch):
    staff = browsers()
    register(staff, SECOND)
    owner, member = workspace(manager), workspace(staff)
    job = start(manager, names=["가상시"]).json()
    target = job["targets"][0]
    store = manager.web.work.state.store
    orgs = store.form_directory.organizations
    orgs.update({owner: "기관가", member: "기관가"})
    link = opened(staff, MEMBER, target)
    orgs[member] = "기관나"
    assert upload(staff, MEMBER + "/submit", link).status_code == 409
    # Cross-organization invitations remain valid when current policy permits.
    link = opened(staff, MEMBER, target)
    assert upload(staff, MEMBER + "/submit", link).is_success
    with manager.web.db() as db:
        email_login.write(db, "work.suspended." + member, "1")
    denied(staff, MEMBER, link, 403)
    assert staff.post(MEMBER + "/save", json=dict(kind="draft", name="가상", file="가상")).status_code == 403
    with manager.web.db() as db:
        email_login.write(db, "work.suspended." + member, "")
        policy = dict(revision=1, rules={"기관다": {"intake": dict(form_links.DEFAULTS, external="off")}})
        email_login.write(db, market_access.POLICY, dump(policy))
    orgs[owner] = "기관다"
    denied(staff, MEMBER, link, 403)
    orgs[owner] = "기관가"
    registry = SimpleNamespace(organizations=orgs, site=SimpleNamespace(institution=SimpleNamespace(
        links={"owner": owner, "staff": member})))
    monkeypatch.setattr(store, "form_directory", registry)
    assert staff.post(MEMBER + "/status", json=link).is_success
    del registry.site.institution.links["staff"]
    denied(staff, MEMBER, link, 403)
    del registry.site.institution.links["owner"]
    denied(browsers(), GUEST, link, 403)


def test_login_withdrawn_during_correction_preserves_first_receipt(manager, browsers, monkeypatch):
    staff = browsers()
    register(staff, SECOND)
    job = start(manager, names=["가상시"]).json()
    target = job["targets"][0]
    first = upload(staff, MEMBER + "/submit", opened(staff, MEMBER, target)).json()["receipt"]
    link = opened(staff, MEMBER, target)
    inspect = form_agent.collection_validation.inspect

    def changed(*args, **kwargs):
        issues = inspect(*args, **kwargs)
        with manager.web.db() as db:
            email_login.revoke(db, workspace(staff))
        return issues

    monkeypatch.setattr(form_agent.collection_validation, "inspect", changed)
    assert upload(staff, MEMBER + "/submit", link).status_code == 401
    history = manager.get(JOBS + "/" + job["id"]).json()["targets"][0]["history"]
    assert [row["id"] for row in history] == [first["id"]]


def test_manager_suspended_while_opening_guest_form_returns_no_document(manager, browsers, monkeypatch):
    target = start(manager, names=["교육과"]).json()["targets"][0]
    packet = form_agent.packet

    def changed(*args, **kwargs):
        content = packet(*args, **kwargs)
        with manager.web.db() as db:
            email_login.write(db, "work.suspended." + workspace(manager), "1")
        return content

    monkeypatch.setattr(form_agent, "packet", changed)
    response = browsers().post(GUEST + "/receive", json=invitation(target))
    assert response.status_code == 403 and "file" not in response.json()


def test_invited_report_authority_rechecked_between_calls(manager, browsers, monkeypatch):
    staff = browsers()
    register(staff, SECOND)
    job = start(manager, names=["교육과"]).json()
    target = job["targets"][0]
    link = opened(staff, MEMBER, target)
    link.pop("attempt")
    provider, sent = object(), []
    monkeypatch.setattr(form_writer, "resolve", lambda *args: provider)

    async def draft(request, bound, payload, recheck, prompt):
        recheck()
        assert bound is provider and "invitation" not in payload
        sent.append(payload)
        with manager.web.db() as db:
            form_links.put(db, "retired." + target["id"], True)
        return dump({"fields": [{"name": "인원", "value": "12명", "lines": [1]}]})

    monkeypatch.setattr(weekly_plan, "ask", draft)
    result = staff.post(MEMBER + "/write/luna", json=dict(
        invitation=link, mode="report", consent=True, fields=["인원"], request="요약", source="인원 12명"))
    assert result.status_code == 410 and "fields" not in result.json()
    assert len(sent) == 1
