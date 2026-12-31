"""Exercise the real member and guest boundaries with disposable PostgreSQL only."""
import io
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZipFile
from uuid import uuid4
from galpi import form_links, form_trial, market_access
from galpi.backend.store import dump
from tests.galpi.test_collection import manager, invitation, start, JOBS
from tests.galpi.test_teams import API,browsers,site

base=API+"/forms/collection/"
guest="/work/guest/forms/"
sample=Path("scripts/form_lab/examples/plan.hwpx").read_bytes()

def send(c,auth,kind="submit"):
    return c.post(guest+kind,data={"link":json.dumps(auth)},files={"file":("교육.hwpx",sample)})

def test_public_issue_replace_and_revoke(manager,browsers):
    a,b=browsers(),browsers()
    job=start(manager,names=["독립"]).json()
    path=base+job["id"]
    separate=invitation(job["targets"][0])
    old=a.post(guest+"receive",json=separate).json()
    assert b.post(path+"/access",json={"action":"issue"}).status_code==401
    assert manager.post(path+"/replace",headers={"X-Edition":"1"},content=sample).json()["edition"]==2
    assert send(a,dict(separate,version=old["version"])).status_code==409
    group=manager.post(path+"/access",json=dict(action="issue",password="abcdef")).json()["group"]
    claim=dict(group=group,job=job["id"],name="가상",dept="교육과",email="sample@example.org")
    assert a.post(guest+"claim",json=claim).status_code==403
    claim["password"]="abcdef"
    links=[dict(invitation(c.post(guest+"claim",json=claim).json()),password="abcdef") for c in (a,b)]
    assert links[0]["doc"]!=links[1]["doc"]
    def read(link):
        return a.post(guest+"receive",json=link)
    packet=read(links[0]).json()
    assert packet["replaced"] and not packet["previous"]
    assert send(a,dict(links[0],version=packet["version"])).is_success
    assert not read(links[1]).json()["previous"]
    assert manager.post(path+"/access",json=dict(action="stop",previous=group)).is_success
    assert all(read(l).status_code==410 for l in links)
    assert read(separate).is_success and a.post(guest+"claim",json=claim).status_code==410
    assert len(manager.get(JOBS+"/"+job["id"]).json()["targets"][1]["history"])==1

def test_isolation_concurrency_and_download(manager,browsers):
    job=start(manager,names=["가","나"]).json()
    path=base+job["id"]
    clients=[browsers() for _ in range(3)]
    auth=invitation(job["targets"][0])
    with ThreadPoolExecutor(3) as pool:
        versions=list(pool.map(lambda c:c.post(guest+"receive",json=auth).json()["version"],clients))
        assert len(set(versions))==1
        attempts=list(pool.map(lambda c:send(c,dict(auth,version=versions[0])).status_code,clients))
    assert sorted(attempts)==[200,409,409]
    latest=manager.get(JOBS+"/"+job["id"]).json()["targets"][0]["history"]
    assert len(latest)==1
    query=dict(kind="zip",sources=[latest[0]["source"]])
    result=manager.post(path+"/download",json=query)
    assert result.status_code==200
    with ZipFile(io.BytesIO(result.content)) as z:
        assert len(z.namelist())==1 and z.read(z.namelist()[0])==sample
    assert clients[1].post(path+"/download",json=query).status_code==401
    assert manager.post(path+"/download",json=dict(query,sources=["unrelated"])).status_code==409
    assert manager.post(path+"/access",json=dict(action="mode",uploadOnly=True)).is_success
    assert clients[0].post(guest+"receive",json=auth).json()["uploadOnly"]
    assert clients[0].post("/work/guest",json=dict(auth,name="가")).status_code==403
    assert clients[0].post(guest+"save",json={}).status_code==404

def test_expiry_and_owner_cookie(manager,browsers,monkeypatch):
    a,b=browsers(),browsers()
    store=manager.web.work.state.store
    trial=guest+"trial/"
    assert a.post(trial+"list",json={}).status_code==403
    with store.db() as db:
        db.execute("INSERT OR REPLACE INTO settings(name,value) VALUES(?,?)",(market_access.POLICY,
           dump(dict(revision=1,rules={"":{"intake":dict(form_links.DEFAULTS,trial=True)}}))))
    for c in (a,b):
        assert c.post(trial+"list",json={}).json()["jobs"]==[]
    create=dict(request=str(uuid4()),names=["가","나"],title="가상 취합")
    data=send(a,create,"trial/create").json()
    job=data["jobs"][0]
    assert send(a,create,"trial/create").json()==data
    assert b.post(trial+"delete",json=dict(job=job["id"])).status_code==403
    t=job["targets"][0]
    auth=invitation(t)
    r=b.post(trial+"receive",json=auth).json()
    assert send(b,dict(auth,version=r["version"]),"trial/submit").is_success
    assert a.post(trial+"list",json={}).json()["jobs"][0]["targets"][0]["number"]==1
    assert b.post(trial+"list",json={}).json()["jobs"]==[]
    assert a.post(trial+"revoke",json=dict(job=job["id"],target=t["doc"])).is_success
    assert b.post(trial+"receive",json=auth).status_code==410
    monkeypatch.setattr(form_trial,"now",lambda:job["expires"])
    assert a.post(trial+"list",json={}).json()["jobs"]==[]
    assert b.post(trial+"receive",json=invitation(job["targets"][1])).status_code==410
    form_trial.clean(store)
    with store.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_form_packets WHERE parent=?",(job["id"],)).fetchone()
