"""Synthetic information only. The audit view must not expose documents or invitations."""
import json
from galpi import form_ops
from galpi.backend.store import dump, now
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_collection import manager, invitation, start
from tests.galpi.test_teams import browsers, site
from tests.galpi.test_tool_market import market, account
from tests.galpi.test_form_intake import base, guest, send


def test_form_activity_is_scoped_and_content_free(manager, browsers, monkeypatch):
    operator = browsers()
    register(operator, SECOND)
    operator.web.connectors.organizations.update({account(operator): "교육부", account(manager): "교육부"})
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(operator))
    job = start(manager, names=["개인정보공개금지"]).json()
    code = job["id"]
    path = base + code
    submitted = invitation(job["targets"][0])
    client = browsers()
    version = client.post(guest+"receive", json=submitted).json()["version"]
    auth = dict(submitted, version=version)
    assert send(client, auth).is_success
    conflict = send(client, auth)
    assert conflict.status_code == 409
    group = manager.post(path+"/access", json={"action": "issue"}).json()["group"]
    assert manager.post(path+"/access", json=dict(action="stop", previous=group)).is_success

    def stats(**kw):
        return market(operator, "formActivity", ops=True, **kw)
    report = stats(job=code)
    labels = {e["label"] for e in report["events"]}
    assert {"개인 링크 발급", "배포 서식 열기", "제출", "공용 링크 발급", "공용 링크 회수"} <= labels
    assert report["items"][0]["bytes"] > 0
    assert report["items"][0]["errors"] == 1
    failure = next(e for e in report["events"] if e["status"] == 409)
    assert len(failure["trace"]) == 24 and failure["reason"] == "판본 또는 제출 상태 변경"
    assert stats(trace=failure["trace"])["items"][0]["id"] == code
    assert stats(trace=failure["trace"], job=code)["events"] == [failure]
    if "x-galpi-trace" in conflict.headers:
        assert failure["trace"] == conflict.headers["x-galpi-trace"]
    assert all(v not in str(report) for v in (submitted["token"], group, "개인정보공개금지", "상반기"))
    with manager.web.db() as db:
        db.execute("INSERT INTO galpi_market_delegates VALUES(?,?,?)", (account(operator), "교육부", "manager"))
    monkeypatch.setenv("GALPI_OPS_ADMINS", "")
    assert stats()["items"][0]["id"] == code
    operator.web.connectors.organizations[account(manager)] = "환경부"
    assert stats()["items"] == []
    assert stats(trace=failure["trace"])["items"] == []
    stats(job=code, status=404)
    with manager.web.db() as db:
        db.execute("UPDATE galpi_market_delegates SET duty='reviewer' WHERE account=?", (account(operator),))
    stats(status=403)


def test_form_activity_expiry_budget_and_flags(manager, monkeypatch):
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(manager))
    job = start(manager, names=["한곳"]).json()["id"]
    with manager.web.db() as db:
        db.execute("UPDATE hwpx_collections SET deadline='2026-12-29' WHERE id=?", (job,))
        db.execute("UPDATE sources SET created=? WHERE id=(SELECT template FROM hwpx_collections WHERE id=?)",
                   (now()-9*86400, job))
        db.execute("INSERT INTO galpi_form_packets(id,parent,kind,expires,metadata) VALUES(?,?,'budget',?,?)",
                   ("B", job, now()+60, dump(dict(cents=13, owner="private-secret"))))
        form_ops.record(db, job, "member_ai")
    def stats(**kw):
        return market(manager, "formActivity", ops=True, **kw)
    result = stats(state="old")
    row = result["items"][0]
    assert "soon" in row["flags"] and row["members"] == row["guest"] == 1 and row["cents"] == 13
    assert stats(state="late")["items"] == []
    assert "private-secret" not in json.dumps(result)
    stats(state="all", offset=-1, status=422)
    with manager.web.db() as db:
        db.execute("UPDATE galpi_form_packets SET expires=? WHERE parent=?", (now()-1, job))
    item = stats(job=job)
    assert not item["events"] and item["items"][0]["guest"] == 0


def test_member_ai_invitation_scope_and_revocation(manager, browsers, monkeypatch):
    from galpi import form_writer
    from tests.galpi.test_teams import API
    staff = browsers()
    register(staff, SECOND)
    job = start(manager, names=["가상기관"]).json()
    auth = invitation(job["targets"][0])
    path = API + "/forms"
    version = staff.post(path + "/receive", json=auth).json()["version"]
    sent = []
    provider = object()
    monkeypatch.setattr(form_writer, "resolve", lambda *args: provider)
    async def generate(packet, supplied, verify, req):
        verify()
        assert supplied is provider and auth["token"] not in str(packet)
        sent.append(packet)
        return {"fields": []}
    monkeypatch.setattr(form_writer, "generate", generate)
    data = dict(fields=["신청자"], source="신청자는 1명", request="요약", consent=True,
                invitation=dict(auth, version=version))
    url = path + "/write/luna"
    assert staff.post(url, json=data).is_success
    assert staff.post(url, json=dict(data, consent=False)).status_code == 400
    monkeypatch.setenv("GALPI_OPS_ADMINS", account(manager))
    value = market(manager, "formActivity", ops=True, job=job["id"])
    assert value["items"][0]["members"] == 1
    assert manager.post(base+job["id"]+"/access", json=dict(action="mode", uploadOnly=True)).is_success
    assert staff.post(url, json=data).status_code == 409
    assert len(sent) == 1
