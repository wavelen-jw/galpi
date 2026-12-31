import json
import ssl

import httpx
import pytest

from tests.galpi.test_collection_works_login import CONNECT, CALLBACK, MAIL, works, authenticate
from tests.galpi.test_collection import FORM, JOBS, manager, browsers, site
from tests.galpi.test_accounts import register, SECOND


def authorize(manager, works):
    url = manager.post(CONNECT+"?send=true").json()["url"]
    assert url.startswith(works.base+"/") and "scope=mail&" in url
    redirect = httpx.get(url,verify=ssl.create_default_context(cafile=works.ca),trust_env=False)
    assert manager.get(redirect.headers["Location"]).status_code == 200
    assert manager.post(CALLBACK).status_code == 204
    status = manager.get(MAIL).json()["works"]
    assert status["canSend"]
    return status["generation"]


def create(manager, template=FORM):
    contacts = {"가람시":["a@example.org"],"누리군":["b@example.org"],"다온구":["c@example.org"],
                "공동1":["d@example.org"],"공동2":["D@example.org"]}
    body = dict(names=json.dumps([*contacts,"미지정"]),contacts=json.dumps(contacts),
                title="조사",deadline="2027-01-01",requestId="one")
    return manager.post(JOBS,data=body,files={"file":("test.hwpx",template)}).json()


def test_scope_ownership_replay_and_exclusions(manager, works, browsers):
    board = create(manager)
    path = JOBS+"/"+board["id"]+"/dispatch"
    other = browsers()
    register(other, SECOND)
    assert other.get(path+"?mode=request").status_code == 404
    authenticate(manager,works)
    read = manager.get(MAIL).json()["works"]
    assert not read["canSend"]
    rows = manager.get(path+"?mode=request").json()["rows"]
    assert [r["name"] for r in rows if not r["reason"]] == ["가람시","누리군","다온구"]
    data = dict(mode="request",keys=[r["key"] for r in rows],generation=read["generation"])
    assert manager.post(path,json=data).status_code == 403
    generation = authorize(manager, works)
    assert manager.post(path,json=data).status_code == 409
    data["generation"] = generation
    assert other.post(path,json=data).status_code == 404
    assert not works.sent
    works.reject.add("b@example.org")
    works.drop.add("c@example.org")
    works.expired.update(works.access)
    response = manager.post(path,json=data)
    assert response.status_code == 200
    assert list(response.json().values())[:3] == ["accepted","failed","unknown"]
    assert works.calls["refresh_token"] == 1
    assert len(works.sent) == 2
    manager.post(path,json=data)
    assert len(works.sent) == 2
    works.reject.clear()
    fresh = manager.get(path+"?mode=request").json()["rows"]
    assert [r["email"] for r in fresh if not r["reason"]] == ["b@example.org"]
    data["keys"] = [r["key"] for r in fresh]
    manager.post(path,json=data)
    assert [r["to"] for r in works.sent] == ["a@example.org","c@example.org","b@example.org"]


def test_reminder_rechecks_before_sending(manager, works):
    board = create(manager)
    path = JOBS+"/"+board["id"]+"/dispatch"
    generation = authorize(manager, works)
    items = manager.get(path+"?mode=remind").json()["rows"]
    with manager.web.db() as db:
        db.execute("UPDATE hwpx_targets SET dirty=1 WHERE id=?", (items[0]["target"],))
        db.execute("UPDATE hwpx_targets SET link_seed=NULL WHERE id=?", (items[1]["target"],))
    data=dict(mode="remind",generation=generation,keys=[r["key"] for r in items])
    assert manager.post(path,json=data).status_code==200
    assert manager.post(path,json=data).status_code==200
    assert [m["to"] for m in works.sent] == ["c@example.org"]


def test_reminder_sends_only_selected_addresses(manager, works):
    board = create(manager)
    path = JOBS + "/" + board["id"] + "/dispatch"
    generation = authorize(manager, works)
    items = manager.get(path + "?mode=remind").json()["rows"]
    chosen = items[1]["key"]
    data = dict(mode="remind", generation=generation, keys=[chosen, chosen])
    assert manager.post(path, json=data).json() == {chosen: "accepted"}
    assert [m["to"] for m in works.sent] == ["b@example.org"]


@pytest.mark.parametrize("transition", ["submitted", "dirty", "live", "unchanged"])
def test_reminder_rechecks_after_auth_refresh(manager, works, monkeypatch, transition):
    from galpi import collection, works_auth

    board = create(manager)
    path = JOBS + "/" + board["id"] + "/dispatch"
    generation = authorize(manager, works)
    row = manager.get(path + "?mode=remind").json()["rows"][0]
    works.expired.update(works.access)
    access = works_auth.Session.access
    changed = collection.changed

    def rotate(session, rejected=None):
        token = access(session, rejected=rejected)
        if rejected is not None:
            with manager.web.db() as db:
                if transition == "submitted":
                    # Submitted but still under review, so applied is not yet set.
                    db.execute("""INSERT INTO hwpx_submissions
                                  (id,target,channel,request_id,source,number,submitted)
                                  SELECT 'recent',t.id,'form','latest',d.head,1,1 FROM hwpx_targets t
                                  JOIN team_docs d ON d.id=t.doc WHERE t.id=?""", (row["target"],))
                elif transition == "dirty":
                    db.execute("UPDATE hwpx_targets SET dirty=1 WHERE id=?", (row["target"],))
        return token

    async def observe(panel, current, submitted, watch=False):
        if transition == "live" and works.calls["refresh_token"]:
            return True, ""
        return await changed(panel, current, submitted, watch)

    monkeypatch.setattr(works_auth.Session, "access", rotate)
    monkeypatch.setattr(collection, "changed", observe)
    data = dict(mode="remind", generation=generation, keys=[row["key"]])
    expected = "accepted" if transition == "unchanged" else "skipped"
    assert manager.post(path, json=data).json() == {row["key"]: expected}
    assert works.calls["refresh_token"] == 1
    assert [m["to"] for m in works.sent] == ([row["email"]] if expected == "accepted" else [])
    with manager.web.db() as db:
        assert db.execute("SELECT state FROM collection_dispatch WHERE attempt=?", (row["key"],)).fetchone()[0] == expected


def test_throttle_resume_only_outstanding_addresses(manager, works, monkeypatch):
    from galpi import works_auth

    board = create(manager)
    path = JOBS+"/"+board["id"]+"/dispatch"
    generation = authorize(manager, works)
    works.throttle.add("b@example.org")

    def send_remaining():
        rows = manager.get(path+"?mode=request").json()["rows"]
        selection = [r["key"] for r in rows if not r["reason"]]
        return manager.post(path, json=dict(mode="request",generation=generation,keys=selection)).json()

    assert list(send_remaining().values()) == ["accepted", "paused", "skipped"]
    current = works_auth.now()
    monkeypatch.setattr(works_auth,"now",lambda:current+2)
    assert list(send_remaining().values()) == ["accepted", "accepted"]
    assert [m["to"] for m in works.sent] == ["a@example.org","b@example.org","c@example.org"]


def test_sent_round_collects_replies_without_selecting_sent_message(manager, works):
    from datetime import datetime, timezone, timedelta
    from tests.galpi.test_collection_review import form

    board = create(manager, form())
    path = JOBS+"/"+board["id"]
    generation = authorize(manager,works)
    row = manager.get(path+"/dispatch?mode=request").json()["rows"][0]
    response = manager.post(path+"/dispatch",json=dict(mode="request",keys=[row["key"]],generation=generation))
    assert response.json()[row["key"]] == "accepted"
    subject = works.sent[0]["subject"]
    date = datetime.now(timezone.utc)
    sender = ("가람시","a@example.org")
    works.add(301,date,"Re: "+subject,form("교육 20명"),author=sender)
    works.add(302,date,"Re: 조사 [취합-abcdef0123456789]",form("교육 99명"),author=sender)
    works.add(303,date,"Re: "+subject,form("교육 98명"),author=("누리군","b@example.org"))
    first = manager.post(path+"/check").json()
    assert first["mail"]["dispatched"] and first["mail"]["last"],first["mail"]
    assert first["applied"] == 1 and not first["candidates"]
    assert len(first["targets"][0]["history"]) == 1
    works.add(304,date+timedelta(seconds=5),"정정 "+subject,form("교육 25명"),author=sender)
    second = manager.post(path+"/check").json()
    assert second["applied"] == 1 and len(second["targets"][0]["history"]) == 2
    assert first["targets"][0]["applied"] != second["targets"][0]["applied"]
    assert manager.post(path+"/check").json()["targets"][0]["history"] == second["targets"][0]["history"]
    authorize(manager, works)
    # A new grant alone cannot prove ownership of a sent copy.
    assert manager.post(path+"/check").json()["mail"]["error"]
    works.add(305,date+timedelta(seconds=1),subject,b"",recipients=[sender])
    assert manager.post(path+"/check").json()["mail"]["error"]  # matching subject alone is insufficient
    works.mail[works.account][305]["body"] = works.sent[0]["body"]
    assert not manager.post(path+"/check").json()["mail"]["error"]
