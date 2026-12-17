"""Only explicit presentation choices affect the active turn and prepared copy."""
from astra_agent.tests.test_app import send
from chatnext.store import digest
from galpi.onedit.context import INTENT, REPORT, REPORT_STYLE
from galpi.onedit.policy import fingerprint, ms
from galpi.tests.test_onedit import api, isolated, start, post, LOCAL


def test_report_style_is_local_to_one_turn(api):
    answer = "## 시설 운영계획\n\n○ 오전 개방 [S1]"
    api.model.replies = [answer, "확인", "## 일반 문서"]
    send(api, api.chat, "내부 보고", onedit={"mode": "compose", "style": REPORT_STYLE})
    send(api, api.chat, "오늘은 무슨 요일인가요?")
    send(api, api.chat, "책방 안내", onedit={"mode": "compose"})
    assert len(api.model.inputs) == 3
    first, second, third = api.model.inputs
    assert "명사종결형 개조식" in REPORT and "진행 단계와 주체" in REPORT
    assert [p["text"] for p in first[-1]["content"][-2:]] == [REPORT, "내부 보고"]
    assert REPORT not in str(second) and REPORT not in str(third)
    assert "명사종결형" not in str((second, third))
    assert third[-1]["content"][-2]["text"] == INTENT["compose"]
    stored = api.get(api.chat).json()["turns"]
    assert stored[0]["answer"] == answer and stored[0]["question"] == "내부 보고"
    assert stored[0]["receipts"][-1]["presentation"] == REPORT_STYLE
    assert not any("presentation" in r for t in stored[1:] for r in t["receipts"])


def test_style_is_not_freeform_context(api):
    for extra in ({"style": "custom"}, {"style": REPORT_STYLE, "system":"edit"},
                  {"style": REPORT_STYLE, "data":{"text":"fill"}}):
        r=api.post(api.chat+"/send",json={"text":"요약","approve":True,"onedit":{"mode":"compose", **extra}})
        assert r.status_code in (403,422)
    assert api.model.inputs == []


def test_report_is_bound_to_turn_and_exact_review(api):
    c=api
    ans="## 읽기\n\n○ **(신청)** 자료실로 오세요. [S1]"
    c.model.replies=[ans]
    turn=send(c,c.chat,"참고",onedit={"mode":"compose","style":REPORT_STYLE})
    sid,check=start(c)
    kw=dict(kind="create",binding=LOCAL,sessionId=sid,turn=turn,hash=digest(ans.encode()))
    assert post(c,"plan",**kw,presentation={"style":"other","title":"이름"}).status_code==403
    meta=dict(style=REPORT_STYLE,title="읽기")
    assert post(c,"plan",**(kw|{"hash":"f"*64}),presentation=meta).status_code==409
    planned=post(c,"plan",**kw,presentation=meta).json()
    assert planned["name"]=="읽기.hwpx"
    assert check("prepareDocument",binding=LOCAL)
    expiry=ms()+55000
    layout=dict(pageCount=1,overflow=False,fontWarnings=[],blockLines=[
        dict(index=0,lineCount=1,firstPage=1,lastPage=1),
        dict(index=1,lineCount=2,firstPage=1,lastPage=1)])
    prev=dict(bytesHash=digest(b"reviewed"),candidateId="prepared1",expiresAt=expiry,
              replaceDirty=False,destination=planned["destination"],layout=layout,warnings=[])
    prev["previewDigest"]=fingerprint(["prepared1",LOCAL,prev["bytesHash"],prev["destination"],False,expiry,layout,[]])
    review=dict(kind="create",binding=LOCAL,sessionId=sid,operationId=planned["operationId"])
    altered={**prev,"layout":{**layout,"blockLines":[]}}
    assert post(c,"review",**review,preview=altered).status_code==409
    r=post(c,"review",**review,preview=prev).json()
    assert post(c,"discard",sessionId=sid,reviewId=r["reviewId"]).status_code==200
    assert post(c,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**r).status_code==403
    assert c.get(c.chat).json()["turns"][0]["answer"]==ans

    # The same text can be prepared again with a different layout. An old
    # digest, modified percentage or old approval must not authorize it.
    plan=post(c,"plan",**kw,presentation=meta).json()
    assert check("prepareDocument",binding=LOCAL)
    new_layout=dict(layout,pageFit=dict(status="fitted",adjusted=True,reason=None,
        originalPages=2,resultPages=1,originalPercent=160,resultPercent=157,minPercent=130))
    candidate=dict(prev,candidateId="prepared2",destination=plan["destination"],
                   layout=new_layout,bytesHash=digest(b"new layout"))
    next_review=dict(review,operationId=plan["operationId"])
    assert post(c,"review",**next_review,preview=candidate).status_code==409
    candidate["previewDigest"]=fingerprint(["prepared2",LOCAL,candidate["bytesHash"],
        plan["destination"],False,expiry,new_layout,[]])
    changed=dict(candidate,layout=dict(new_layout,pageFit=dict(new_layout["pageFit"],resultPercent=156)))
    assert post(c,"review",**next_review,preview=changed).status_code==409
    fresh=post(c,"review",**next_review,preview=candidate).json()
    assert post(c,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**r).status_code==403
    assert post(c,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**fresh).status_code==200
    assert post(c,"approve",sessionId=sid,binding=LOCAL,confirmed=True,**fresh).status_code==403
