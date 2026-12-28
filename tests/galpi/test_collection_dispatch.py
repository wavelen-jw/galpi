import json
import ssl

import httpx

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


def create(manager):
    contacts = {"가람시":["a@example.org"],"누리군":["b@example.org"],"다온구":["c@example.org"],
                "공동1":["d@example.org"],"공동2":["D@example.org"]}
    body = dict(names=json.dumps([*contacts,"미지정"]),contacts=json.dumps(contacts),
                title="조사",deadline="2027-01-01",requestId="one")
    return manager.post(JOBS,data=body,files={"file":("test.hwpx",FORM)}).json()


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
