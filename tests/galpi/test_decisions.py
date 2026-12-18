"""No generation or real conversations. The user must explicitly record a choice."""
from tests.galpi.test_workspace import chat,offline,read,allow,file
from tests.galpi.test_application import opened,action,result,send,Recorder
from galpi import create_app


def mark(c,path,t,quote,action="adopt",**opts):
    return c.post("/api/decisions", json=dict(dict(chat=path.split("/")[-1], turn=t,
                  side="question", quote=quote, action=action, confirmed=True),**opts))


def test_decision_is_explicit_scoped_and_chained(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,store,owner,path):
        p.replies=["NO_SUGGESTION_ACCEPTED", "대기"]
        t=send(c,path,"옵션을 제안해 줘",workspace="media",history=True)
        a=send(c,path,"OUTDOOR는 빼자",history=True)
        assert not c.get("/api/memories").json()
        assert mark(c,path,a,"OUTDOOR",confirmed=False).status_code==422
        assert mark(c,path,a,"OUTDOOR",confirmed="yes").status_code==422
        assert mark(c,path,t,"NO_SUGGESTION_ACCEPTED").status_code==409
        assert mark(c,path,t,"옵션",proposal=a).status_code==409
        assert mark(c,path,a,"OUTDOOR",applied="Dmissing").status_code==409
        # Same file title, but no linked working copy for this edition.
        unlinked=file(c,"new.txt","OUTDOOR","media")
        assert mark(c,path,a,"OUTDOOR",applied=unlinked).status_code==409
        m=mark(c,path,a,"OUTDOOR","exclude",proposal=t,reason="NOISE").json()["id"]
        assert mark(c,path,a,"OUTDOOR","exclude").status_code==409
        p.replies=[read(m),action("related","rel",source=t),"제외 [S1]"]
        r=send(c,chat(c),"사유는?",workspace="media",history=True)
        hit=result(p,"r")
        assert "NOISE" in hit["body"] and hit["decision"]["action"]=="exclude"
        assert hit["decision"]["proposal_turn"]==t
        assert any(x.get("relation")=="user_response" for x in result(p,"rel")["links"])
        assert c.get(f"/api/turns/{r}/references/1").is_success
        q=send(c,path,"INDOOR로 변경해",history=True)
        m2=mark(c,path,q,"INDOOR","correct",reason="SAFETY",previous=m).json()["id"]
        assert mark(c,path,q,"INDOOR","correct",previous=m).status_code==409
        assert c.post("/api/decisions/"+m+"/withdraw").status_code==409
        assert c.get(f"/api/turns/{r}/references/1").status_code==404
        assert c.put("/api/memories/"+m,json=dict(body="old",scope="global",confirmed=True)).status_code==409
        assert c.delete("/api/memories/"+m).status_code==409
        p.inputs.clear()
        p.replies=[read(m),read(m2,"n"),action("search_in","hit",query="SAFETY",source=None,collection="memory"),"검토"]
        send(c,chat(c),"변경된 내용은?",workspace="media",history=True)
        assert "error" in result(p,"r")
        assert "SAFETY" in result(p,"n")["body"]
        assert result(p,"n")["decision"]["supersedes"]==m
        assert result(p,"n")["decision"]["proposal_turn"]==t
        assert "INDOOR" in str(result(p,"hit")) and "NOISE" not in str(p.inputs)
        assert "SAFETY" not in str(p.inputs[0])
        p.inputs.clear()
        p.replies=[read(m2),"점검"]
        send(c,chat(c),"비슷한 제목",workspace="tour",history=True)
        assert "SAFETY" not in str(p.inputs) and "error" in result(p,"r")
        assert allow(c,"media",True).is_success
        p.replies=[read(m2),"점검"]
        send(c,chat(c),"이전 업무",history=True)
        assert "SAFETY" in str(result(p,"r"))
        p.inputs.clear()
        assert c.post(f"/api/decisions/{m2}/withdraw").is_success
        assert all(not v["active"] for v in c.get("/api/memories").json())
        p.replies=[read(m2),read(t,"proposal"),read(q,"latest"),
                   action("search","old",query="OUTDOOR"),"보류"]
        send(c,path,"이번 지시",history=True)
        assert all("error" in result(p,k) for k in ("r","latest","proposal"))
        assert not any(x in str(p.inputs[0]) for x in ("SAFETY","OUTDOOR","NOISE","INDOOR","NO_SUGGESTION"))
        assert not result(p,"old").get("results",{}).get("conversations",{}).get("hits")
        assert c.delete("/api/decisions/"+m2).is_success
        assert c.get("/api/memories").json()==[]
        assert c.get("/api/turns/"+q).json()["question"]=="INDOOR로 변경해"
        with store.db() as db:
            assert not db.execute("SELECT 1 FROM galpi_decisions").fetchone()


def test_no_globalization_and_no_proposal_injection(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,st,_,path):
        p.replies=["초안 B"]
        src=send(c,path,"ONE_OFF",history=True)
        mid=mark(c,path,src,"초안 B",side="answer",reason="MY_SCOPE").json()["id"]
        p.replies=[read(mid),"확인"]
        send(c,path,"이 기록",history=True)
        assert result(p,"r")["decision"]["scope"]=="current_branch"
        p.inputs.clear()
        p.replies=[read(mid),"일반 답변"]
        send(c,chat(c),"다른 업무",history=True)
        assert "MY_SCOPE" not in str(p.inputs) and "error" in result(p,"r")
        newer=send(c,path,"REUSE",history=True)
        m=mark(c,path,newer,"REUSE","restore",previous=mid,reusable=True,reason="REASON").json()["id"]
        p.replies=[read(m),"확인"]
        send(c,chat(c),"다른 기본 업무",history=True)
        assert result(p,"r")["decision"]["scope"]=="unscoped"
        c.headers["Authorization"]="Bearer "+st.identity("other")
        assert c.get("/api/memories").json()==[]
        assert mark(c,path,src,"ONE_OFF").status_code==403
        assert c.post("/api/decisions/"+m+"/withdraw").status_code==404
        assert c.delete("/api/decisions/"+m).status_code==404
        p.replies=[read(m),"접근 불가"]
        send(c,chat(c),"다른 사용자",history=True)
        assert "error" in result(p,"r")


def test_erasure_and_optout(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,st,_,path):
        t=send(c,path,"APPROVED LINE",history=True,workspace="scope")
        m=mark(c,path,t,"APPROVED",reason="NOT_REPLAY").json()["id"]
        assert c.put("/api/personalize",json=dict(enabled=False)).is_success
        assert mark(c,path,t,"LINE").status_code==403
        for mode in [False,True]:
            if mode:
                assert c.put("/api/personalize",json=dict(enabled=True)).is_success
            p.inputs.clear()
            p.replies=[read(m),read(t,"other"),"대기"]
            send(c,chat(c),"확인",workspace="scope",history=True)
            assert "NOT_REPLAY" not in str(p.inputs)
            assert "error" in result(p,"r")
        assert c.delete(path).is_success
        assert not c.get("/api/memories").json()
        with st.db() as db:
            assert db.execute("SELECT 1 FROM galpi_decisions WHERE memory=?",(m,)).fetchone()
            deleted=db.execute("SELECT deleted FROM chat_trash WHERE chat=?",(path.rsplit('/',1)[-1],)).fetchone()[0]
        st.purge_trash(deleted+604800)
        with st.db() as db:
            assert not db.execute("SELECT 1 FROM galpi_decisions").fetchone()


def test_new_correction_does_not_erase_other_work_or_proposal(tmp_path):
    p=Recorder()
    with opened(create_app(tmp_path/"a",p)) as (c,st,o,path):
        unrelated=chat(c)
        p.replies=["other-answer-SECURE","CLOSED-PROPOSAL","prior","today"]
        t=send(c,unrelated,"OTHER",workspace="stacks",history=True)
        a=send(c,path,"목표",workspace="streams",history=True)
        b=send(c,path,"draft",history=True)
        m=mark(c,path,b,"draft",proposal=a).json()["id"]
        d=send(c,path,"FINAL",history=True)
        before=st.db
        with before() as db:epoch=db.execute("select epoch from users where id=?",(o,)).fetchone()[0]
        n=mark(c,path,d,"FINAL","correct",previous=m,reason="CHECKED").json()["id"]
        with before() as db:
            assert epoch==db.execute("select epoch from users where id=?",(o,)).fetchone()[0]
            assert db.execute("select count(*) from items where turn=?",(t,)).fetchone()[0]>0
        p.inputs.clear()
        send(c,unrelated,"continued",history=True)
        assert "other-answer-SECURE" in str(p.inputs[0]) and "CHECKED" not in str(p.inputs)
        p.inputs.clear()
        p.replies=[read(n),read(a,"origin"),read(m,"obsolete"),"확인"]
        send(c,chat(c),"새 결정",workspace="streams",history=True)
        assert result(p,"r")["decision"]["proposal_turn"]==a
        assert "CLOSED-PROPOSAL" in str(result(p,"origin"))
        assert "error" in result(p,"obsolete")
        assert c.put(path+"/workspace",json=dict(previous="streams",workspace="",head=d)).status_code==409


def test_supersession_while_looking_up_does_not_send_old_reason(tmp_path):
    from galpi.decisions import Decision,mark as store_mark
    class Inspect(Recorder):
        pending=None
        async def stream(self,*a):
            async for event in super().stream(*a):
                if self.pending and event[0]=="response":
                    with st.db()as db:store_mark(db,st,o,p.key,self.pending)
                    self.pending=None
                yield event
    p=Inspect()
    with opened(create_app(tmp_path/"a",p)) as (c,st,o,path):
        u=send(c,path,"OLD",workspace="visit",history=True)
        m=mark(c,path,u,"OLD",reason="superseded").json()["id"]
        t=send(c,path,"NEW",history=True)
        p.pending=Decision(chat=path.split("/")[-1],turn=t,side="question",quote="NEW",action="correct",
                           confirmed=True,previous=m,reason="confirmed")
        p.inputs.clear()
        p.replies=[read(m),"should not run"]
        response=c.post(path+"/send",json=dict(approve=True,history=True,parent=t,text="현재"))
        assert 'permissions_changed' in response.text and len(p.inputs)==1
        assert c.get(path).json()["turns"][-1]["status"]=="cancelled"


def test_then_and_now_require_explicit_link_access(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path / "history", p)) as (c, _, _, path):
        t = send(c, path, "지난번 제출은 생략", workspace="review", history=True)
        old = mark(c, path, t, "제출은 생략", "exclude", reason="PAST_REASON").json()["id"]
        u = send(c, path, "이번에는 제출", history=True)
        current = mark(c, path, u, "이번에는 제출", "restore",
                       previous=old, reason="NOW_REASON").json()["id"]

        def probe(scope):
            p.inputs.clear()
            p.replies = [read(current), action("related", "previous", source=current), "확인"]
            send(c, chat(c), "그때와 지금", history=True, workspace=scope)
            assert "PAST_REASON" not in str(p.inputs[:2])
            return result(p, "previous")

        data = probe("review")
        assert "NOW_REASON" in str(result(p, "r"))
        history = [v for v in data["links"] if v["relation"] == "superseded_decision"]
        assert len(history) == 1 and history[0]["reason"] == "PAST_REASON"
        assert history[0]["source"] == t and history[0]["ended"] >= history[0]["confirmed_at"]
        assert "error" in probe("outside")
        assert c.post(f"/api/decisions/{current}/withdraw").is_success
        assert "error" in probe("review")
        assert "PAST_REASON" not in str(p.inputs) and "NOW_REASON" not in str(p.inputs)


def test_local_earlier_decision_not_revealed_by_reusable_correction(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path / "local", p)) as (c, _, _, path):
        t = send(c, path, "현재 대화", history=True)
        before = mark(c, path, t, "현재 대화", reason="THIS_BRANCH_ONLY").json()["id"]
        u = send(c, path, "새 기준", history=True)
        now = mark(c, path, u, "새 기준", "correct", previous=before, reusable=True).json()["id"]
        p.replies = [action("related", "rel", source=now), "확인"]
        send(c, chat(c), "기준은?", history=True)
        assert "THIS_BRANCH_ONLY" not in str(p.inputs) and before not in str(p.inputs)
        assert all(card["relation"] != "superseded_decision" for card in result(p, "rel")["links"])
