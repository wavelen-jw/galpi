from hashlib import sha256
import json
from pathlib import Path

import pytest

from fastapi.testclient import TestClient
from galpi import create_app, invalidate, Scope
from galpi.records import ApprovedFolder
from tests.galpi.test_workspace import chat,read,offline,file
from tests.galpi.test_application import opened,action,result,send,Recorder


def package(folder, grants):
    folder.mkdir()
    entries=[]
    for key, version, content in (("older","2025","REFERENCE old notice 2025"),
                                  ("active","2026","REFERENCE new notice 2026"),
                                  ("blocked","2027","REFERENCE unreleased 2027")):
        name=key+".md"
        (folder/name).write_text(content)
        entries.append([key,name,"안내",version,sha256(content.encode()).hexdigest()])
    def select(scope,key):
        return key in grants and scope.personal
    return dict(folder=folder,name="shelf",description="Published notices and prior editions",owner="temporary",
                workspace="events",destination="fixture",permits=select,entries=entries,
                links=dict(older=["active","blocked"],active=["older"]))


def test_folder_lifecycle_and_existing_lookup(tmp_path):
    grants={None,"active","older"}
    folder=tmp_path/"directory"
    opts=package(folder,grants)
    p=Recorder()
    store=create_app(tmp_path/"st",p).state.store
    token=store.identity("org")
    with store.db() as db:
        o=db.execute("SELECT id FROM users").fetchone()[0]
    skill=ApprovedFolder(**(opts|dict(owner=o)))
    application=create_app(tmp_path/"st",p,skills=[skill])
    store=application.state.store
    with TestClient(application) as c:
        c.headers["Authorization"]="Bearer "+token
        path=chat(c)
        doc=file(c,"related.txt","REFERENCE existing document","events")
        p.replies=[action("search","find",query="REFERENCE"),"확인"]
        t=send(c,path,"안내 내용",workspace="events",history=True)
        data=result(p,"find")["results"]
        assert set(data)>={"shelf","documents"}
        assert doc in str(data) and "existing document" in str(data)
        assert "unreleased" not in str(data)
        records={x["version"]:x for x in data["shelf"]["hits"]}
        assert set(records)=={"2025","2026"}
        old,live=(records[y]["source"] for y in ["2025","2026"])
        r="/api/turns/"+t+"/references/"+records["2026"]["ref"][1:]
        assert "new notice" in c.get(r).json()["excerpt"]
        p.replies=[read(old),action("related","rel",source=old),read(live,"l"),"검토"]
        send(c,path,"구판과 신판",history=True)
        assert "old notice" in str(result(p,"r")) and live in str(result(p,"rel"))
        assert "new notice" in str(result(p,"l"))
        p.replies=[read(live),"다른 범위"]
        send(c,chat(c),"구판",workspace="other",history=True)
        assert "error" in result(p,"r")
        grants.remove("active")
        assert c.get(r).status_code==404
        invalidate(store,o)
        p.inputs.clear()
        p.replies=[read(live),action("search","joint",query="REFERENCE"),"다시"]
        send(c,path,"현행",history=True)
        assert "error" in result(p,"r") and "new notice" not in str(p.inputs)
        assert "existing document" in str(result(p,"joint"))
        grants.add("active")
        scope=Scope(o,"events","fixture",0,True,True)
        assert skill.read(scope,"active")
        f=folder/"active.md"
        f.rename(folder/"moved.md")
        assert not skill.read(scope,"active")
        f.write_text("REFERENCE substituted")
        assert not skill.read(scope,"active")
        f.unlink()
        f.symlink_to(folder/"moved.md")
        assert not skill.read(scope,"active")
        f.unlink()
        assert not skill.read(scope,"active")
        assert not skill.read(Scope("other","events","fixture",0,True,True),"older")
        assert not skill.read(Scope(o,"events","wrong",0,True,True),"older")
        assert not skill.read(Scope(o,"events","fixture",0,True,False),"older")
        (folder/"older.md").unlink()
        assert not skill.read(scope,"older")
        assert not skill.search(scope,"REFERENCE")
        grants.clear()
        assert not skill.enabled(scope)
        assert c.get(r).status_code==404


def test_folder_manifest_refuses_paths_and_changed_editions(tmp_path):
    opts=package(tmp_path/"shelf",{None,"older"})
    for name in ("../older.md","/tmp/name.md","file.py"):
        with pytest.raises(ValueError):
            ApprovedFolder(**(opts|dict(entries=[("k",name,"안내","V1","a"*64)])))
    with pytest.raises(PermissionError):
        ApprovedFolder(**(opts|dict(entries=[("k","active.md","안내","V1","b"*64)])))
    link=tmp_path/"linked"
    link.symlink_to(opts["folder"],target_is_directory=True)
    with pytest.raises(ValueError):
        ApprovedFolder(**(opts|dict(folder=link)))
