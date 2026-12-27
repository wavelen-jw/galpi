"""Personal continuity on a real isolated Galpi store, with recorded, synthetic calls."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from galpi.core.context import Exchange, flatten
from tests.core.test_app import Recorder, send
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi import create_app
from galpi.continuity import fit
from tests.galpi.test_application import opened, action, result
from tests.galpi.test_personal import change, memories, local
from tests.galpi.test_decisions import mark
from tests.galpi.test_workspace import chat, file, offline


def save(c, text, mid="new", kind="preference", scope="global", active=True):
    r = c.put("/api/memories/"+mid, json=dict(body=text, kind=kind, scope=scope,
                                            active=active, confirmed=True))
    r.raise_for_status()
    return r.json()["id"]


def epoch(st, owner):
    with st.db() as db:
        return db.execute("SELECT epoch FROM users WHERE id=?", (owner,)).fetchone()[0]


def test_correct_and_delete_preserve_unrelated_history_and_download(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work", local(p))) as (c, st, owner, path):
        doc = "행사장은 서관 501호"
        sid = file(c, "notice.txt", doc, approve=False)
        p.replies = ["초안 한 부 [S2]"]
        original = send(c, path, "명칭은 나무잔치", files=[sid])
        ref = f"/api/turns/{original}/references/2"
        assert c.get(ref).json()["source"] == sid
        saved_epoch = epoch(st, owner)
        mid = save(c, "표는 맨 아래")
        p.replies = ["두 번째 초안"]
        t = send(c, path, "다음 초안")
        items = c.get(path).json()["turns"][-1]["refs"]
        n = next(i for i,r in enumerate(items, 1) if r["source"] == mid)
        old = f"/api/turns/{t}/references/{n}"
        assert c.get(old).is_success
        edited = save(c, "표는 앞쪽에", mid)
        assert mid != edited and c.get(old).status_code == 404
        send(c, path, "계속", target=original)
        assert "표는 앞쪽에" in dump(p.inputs[-1]) and "표는 맨 아래" not in dump(p.inputs[-1])
        c.delete("/api/memories/"+edited).raise_for_status()
        send(c, path, "이어서", target=original)
        view = dump(p.inputs[-1])
        assert all(t in view for t in (original, doc, "나무잔치", "초안 한 부", "두 번째 초안"))
        assert "표는 앞쪽에" not in view and "표는 맨 아래" not in view
        assert c.get("/api/files/"+sid+"/download").content == doc.encode()
        assert c.get(ref).json()["source"] == sid and epoch(st, owner) == saved_epoch


def test_mixed_turn_keeps_only_the_other_work_and_files_on_same_branch(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work", local(p))) as (c, _, _, path):
        doc, rule, work = "배너 12장", "늘 표로 정리해 줘", "전시 문안 작성"
        sid = file(c, "show.txt", doc, approve=False)
        p.replies = [change(rule), "전시회 초안. "+rule]
        t = send(c, path, work+"\n"+rule, files=[sid])
        mid = memories(c)[0]["id"]
        c.delete("/api/memories/"+mid).raise_for_status()
        send(c, path, "남은 문안 다듬어 줘")
        visible = dump(p.inputs[-1])
        assert all(phrase in visible for phrase in (work, doc, "전시회 초안", "retired_memory_omitted"))
        assert rule not in visible
        p.replies = [action("read","n",source=t,start=1,count=1), "완료"]
        send(c, chat(c), "다시 조회")
        assert "error" in result(p,"n") and rule not in dump(p.inputs[-1])
        assert rule in c.get(path).json()["turns"][0]["question"]


def test_conversational_correction_then_forget_and_manual_reactivation(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work", local(p))) as (c,_,_,path):
        old, new = "첫머리는 개요", "첫머리는 사유"
        p.replies = ["지속되는 작업 초안", change(old), "확인"]
        send(c,path,"활동 소개")
        send(c,path,old)
        p.replies = [change(new, "update", memories(c)[0]["id"]), "변경"]
        send(c,path,new)
        mid = memories(c)[0]["id"]
        inactive = save(c,new,mid,active=False)
        send(c,path,"줄이기")
        assert new not in dump(p.inputs[-1]) and old not in dump(p.inputs[-1])
        restored = save(c,new,inactive)
        p.replies = [change("그 선호를 잊어줘","forget",restored),"확인"]
        send(c,path,"그 선호를 잊어줘")
        assert new in dump(p.inputs[-1])
        send(c,path,"이어서")
        assert "지속되는 작업 초안" in dump(p.inputs[-1]) and not memories(c)
        assert new not in dump(p.inputs[-1]) and old not in dump(p.inputs[-1])


def test_named_work_and_personal_default_are_different(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work", local(p))) as (c,_,_,path):
        common, task = "요지 먼저", "마지막에는 안전 수칙"
        p.replies = [change(common,kind="preference_all_work"), "저장", change(task,kind="method"),"저장"]
        send(c,path,common,workspace=" Garden ")
        send(c,path,task)
        assert {(m["scope"],m["kind"]) for m in memories(c)} == {("global","preference"),("garden","method")}
        send(c,chat(c),"다음 안내",workspace="Garden")
        text = dump(p.inputs[-1])
        assert common in text and task in text and "current_workspace" in text and "this_work_only" in text
        for scope in ("", "garden2"):
            p.replies=[action("search_in","n",query="안전",collection="memory",source=None),"작성"]
            send(c,chat(c),"새 안내문",workspace=scope or None)
            assert common in dump(p.inputs[-1]) and task not in dump(p.inputs[-1])
        p.replies = [change("예전 클라이언트의 요청"), "완료"]
        send(c,path,"예전 클라이언트의 요청")
        assert memories(c)[0]["scope"] == "garden"


def test_unnamed_methods_are_bound_to_the_origin_branch_including_duplicate_text(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work", local(p))) as (c,_,_,path):
        msg = "특별 제목 하나만"
        for branch in (path,chat(c)):
            p.replies = [change(msg,kind="method"),"기억"]
            send(c,branch,msg)
            assert msg not in dump(p.inputs[-2][:-1])
            send(c,branch,"이어서")
            assert "current_branch" in dump(p.inputs[-1])
            assert c.get(branch).json()["turns"][-1]["refs"][0]["source"] == memories(c)[0]["id"]
        assert len(memories(c)) == 2 and all(m["scope"] == "" for m in memories(c))
        send(c,chat(c),"시작")
        assert msg not in dump(p.inputs[-1])


def test_withdrawal_retires_one_decision_not_the_entire_workspace(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work",local(p))) as (c, st, owner,path):
        original_epoch = epoch(st,owner)
        p.replies=["유지할 초안","제외할 초안"]
        a=send(c,path,"문안 작성")
        b=send(c,path,"다른 문안")
        mark(c,path,a,"유지할 초안",side="answer").raise_for_status()
        mid=mark(c,path,b,"제외할 초안",side="answer").json()["id"]
        c.post("/api/decisions/"+mid+"/withdraw").raise_for_status()
        send(c,path,"편집 계속")
        assert epoch(st,owner)==original_epoch
        text=dump(p.inputs[-1])
        assert "유지할 초안" in text and "adopt" in text and "제외할 초안" not in text


@pytest.mark.parametrize("related", [True, False])
def test_concurrent_deletion_only_cancels_stale_snapshot(tmp_path, related):
    started, resume = Event(), Event()

    class Paused(Recorder):
        async def stream(self, *args):
            started.set()
            while not resume.is_set():
                await asyncio.sleep(.01)
            async for item in super().stream(*args):
                yield item
    p=Paused()
    with opened(create_app(tmp_path/"work",local(p))) as (c,_,_,path):
        m=save(c,"간결한 설명") if related else save(c,"다른 업무",kind="method",scope="garden")
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(c.post,path+"/send",json=dict(text="지금 알려줘",approve=True))
            try:
                assert started.wait(6)
                c.delete("/api/memories/"+m).raise_for_status()
            finally:
                resume.set()
            response=future.result(timeout=6).text
            if not related:
                assert c.get(path).json()["turns"][-1]["status"]=="completed", response
                return
            assert "cancelled" in response
        t=c.get(path).json()["turns"][-1]
        assert not t["answer"] and not t["refs"] and t["status"]=="cancelled"
        send(c,path,"다시")
        assert "간결한 설명" not in dump(p.inputs[-1])


def long_dialog(block):
    return [block, *(Exchange(f"T{n}", f"시안 {n}", "회의 진행 보조 문안"*58) for n in range(32)),
            Exchange("Tprev", "직전 조건", "직전 작성 문안"),
            Exchange("Tnow", "선택한 문장만 다듬어 줘", None,
                     records=[{"working_copy":"수동 편집한 현재 원문"}])]


def test_old_approved_draft_survives_and_preserves_chronology():
    text = "시범 운영은 동부에서 시작."*69
    choice = Exchange("Tchosen","보고 자료",text,records=[
        dict(user_choice="adopt",side="answer",related="Tchosen",span=[0,len(text)])])
    frames = long_dialog(choice)
    kept, audit = fit(frames, 7600, None, as_frames=True)
    assert audit["work_turns_preserved"]==["Tchosen"]
    assert kept[0].answer==text and kept[-2].answer=="직전 작성 문안"
    content = flatten(kept)
    assert limits(content)<=7600 and content[-1]["content"][-1]["text"]=="선택한 문장만 다듬어 줘"
    assert "수동 편집한 현재 원문" in dump(content)


@pytest.mark.parametrize("budget", [4300,7400,14800])
def test_overlong_approved_draft_recovers_exact_middle_quote(budget):
    quote="기획팀은 12월 4일 동관에서 설명회를 개최한다. "*6
    left="배경 자료"*1600
    text=left+quote+"일반 내용"*1500
    marker=dict(user_choice="adopt",side="answer",related="Tchosen",span=[len(left),len(left)+len(quote)])
    frames=long_dialog(Exchange("Tchosen","시안을 작성",text,records=[marker]))
    items,audit=fit(frames,budget,None)
    assert limits(items)<=budget and "user_choice" in dump(items) and quote in dump(items)
    assert f"Tchosen@answer:{len(left)}-{len(left)+len(quote)}" in dump(items)


def test_solar_personal_memory_search_null_is_only_for_unscoped_discovery(tmp_path, solar_store):
    from galpi.core import solar
    p = Recorder()
    provider = solar.provider(tmp_path/"meter", api_key="synthetic-only", limit_usd=.1)
    provider.stream = p.stream
    with opened(create_app(tmp_path/"work",provider)) as (c,_,_,path):
        mid=save(c,"초록 연필",kind="method",scope="garden")
        hidden=save(c,"초록 책상",kind="method",scope="desert")
        def ask(src, question="절차를 정리해", **kw):
            p.replies=[action("search_in","call",collection="memory",source=src,query="초록"),"끝"]
            tid=send(c,path,question,workspace="garden",**kw)
            ret=result(p,"call")
            assert hidden not in dump(ret) and "초록 책상" not in dump(ret)
            return tid,ret
        t,actual=ask("null")
        assert mid in dump(actual) and actual==ask(None)[1]
        for src, msg, opts in (("NULL","일반 질문",{}),("null","선택",{"target":t}),
                               (mid,"구체적 근거",{}),("null",mid,{}),("null","[S1] 확인",{})):
            assert ask(src,msg,**opts)[1]["error"]=="invalid_search_source_scope"


def test_previous_turn_too_long_still_preserves_approved_work():
    quote="초기부터 유지할 채택 문안"*32
    choice=Exchange("Tapproved","작성",quote,
        records=[dict(user_choice="adopt",side="answer",related="Tapproved",span=[0,len(quote)])])
    f=long_dialog(choice)
    f[-2].answer="긴 참고 초안. "*1500
    kept, info=fit(f,9500,None,as_frames=True)
    assert limits(flatten(kept))<=9500
    assert quote in dump(flatten(kept))
    assert "Tapproved" in info["work_turns_preserved"]


def test_explicit_linked_work_precedes_unrelated_later_records():
    initial="활동 장소는 남쪽 전시관. "*39
    first=Exchange("Tbase","원문",initial)
    f=long_dialog(first)
    f[1].selected=first.source
    f[1].records=[dict(user_choice="correct",side="question",related=f[1].source,quote=f[1].question)]
    f[2].records=[dict(current_work_record="user_statement",side="question",related=f[2].source)]
    f[3].records=[dict(current_work_record="user_statement",side="question",related=f[3].source)]
    f[4].records=[dict(current_work_record="user_statement",side="question",related=f[4].source)]
    kept, _=fit(f,6150,None,as_frames=True)
    assert limits(flatten(kept))<=6150
    assert kept[0].source=="Tbase" and kept[0].answer==initial
    assert kept[1].source==f[1].source and kept[1].answer==f[1].answer


def test_forgetting_a_correction_does_not_replay_acknowledgement_or_old_value(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work",local(p))) as (c,_,_,path):
        old, new = "말미에 ‘다음’ 사용", "끝을 ‘이후’로 적어 줘"
        p.replies = [change(old),"확인"]
        send(c,path,old)
        p.replies = [change(new,"update",memories(c)[0]["id"]), "이제 ‘이후’로 바꿨습니다."]
        t=send(c,path,"다른 준비물은 입장권\n"+new+". 저장했던 ‘다음’ 선호를 바꿔 줘.")
        c.delete("/api/memories/"+memories(c)[0]["id"]).raise_for_status()
        send(c,path,"이어서")
        text=dump(p.inputs[-1])
        assert "‘다음’" not in text and "‘이후’" not in text and "입장권" in text
        assert any(r["id"]==t and "‘이후’" in r["answer"] for r in c.get(path).json()["turns"])


def test_named_work_does_not_preload_another_projects_unlabelled_fact(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"work",local(p))) as (c,_,_,path):
        a="아침 회의 출입구는 후문"
        p.replies=[change(a,kind="fact"),"확인"]
        send(c,path,a)
        p.replies=[action("search_in","m2",query="출입구",collection="memory",source=None),"끝"]
        send(c,chat(c),"오후 회의 출입구",workspace="지역협의")
        assert a not in dump(p.inputs[-2]) and a in dump(result(p,"m2"))


@pytest.mark.parametrize("quoted", [True, False])
def test_prior_unused_reference_does_not_invalidate_all_runs(tmp_path, quoted):
    from galpi.personal import revision, manual_revision
    p = Recorder()
    with opened(create_app(tmp_path/"work", local(p))) as (c, st, owner, path):
        mid = save(c, "표는 맨 아래")
        p.replies = ["표는 맨 아래" if quoted else "안녕하세요"]
        send(c, path, "설명해 줘")
        assert any(r["source"] == mid for r in c.get(path).json()["turns"][-1]["refs"])
        with st.db() as db:
            before = revision(db, owner), manual_revision(db, owner)
        c.delete("/api/memories/"+mid).raise_for_status()
        with st.db() as db:
            assert (revision(db, owner) != before[0]) == quoted
            assert (manual_revision(db, owner) != before[1]) != quoted
