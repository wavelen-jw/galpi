"""Exercise the real host authorization and storage transactions using a simulated editor."""
from tests.galpi.test_onedit import api,isolated,fake_export,create
from tests.galpi.test_workspace import read,send,chat,result
from tests.galpi.test_decisions import mark


def test_pending_saved_edition_is_not_a_transmission_grant(api):
    c=api
    q=send(c,c.chat,"기록",workspace="context",history=True)
    sid,gate,b=create(c)
    data,raw,save=fake_export(c,sid,b)
    assert gate("exportDocument",binding=b)
    s=save().json()["hostVersion"]
    d=c.get("/api/files").json()[0]
    assert d["id"]==s and d["pending"] and d["workspace"]=="context"
    another=chat(c)
    t=send(c,another,"선택",workspace="context",history=True)
    assert mark(c,another,t,"선택",applied=s).status_code==409
    m=mark(c,c.chat,q,"기록",applied=s,reason="REALBOOK").json()["id"]
    def ask():
        c.model.inputs.clear()
        c.model.replies=[read(m),"확인 [S1]"]
        return send(c,chat(c),"이전 결정 확인",history=True,workspace="context")
    ask()
    assert "error" in result(c.model,"r") and "REALBOOK" not in str(c.model.inputs)
    assert c.get("/api/files/"+s+"/download").content==raw
    c.put("/api/files/"+s+"/permission",json={"enabled":True}).raise_for_status()
    turn=ask()
    hit=result(c.model,"r")
    assert hit["decision"]["user_reported_application"]==dict(source=s,version=1)
    ref="/api/turns/"+turn+"/references/"+hit['ref'][1:]
    assert c.get(ref).is_success
    c.put("/api/files/"+s+"/permission",json={"enabled":False}).raise_for_status()
    assert c.get(ref).status_code==404
    ask()
    assert "error" in result(c.model,"r") and "REALBOOK" not in str(c.model.inputs)
    c.delete("/api/files/"+s).raise_for_status()
    ask()
    assert "error" in result(c.model,"r")
