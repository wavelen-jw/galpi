"""Clock-driven account integration tests. Only simulated models and isolated DBs."""
import asyncio
from datetime import datetime
import json

import pytest

from galpi.backend.store import dump, now
from galpi import daily, daily_review as review
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register, login, SECOND
from tests.galpi.test_website import site, _thread, LUNA, SOLAR

FIRST = "간부용 브리핑 맨 앞에 결정할 사안을 한 줄로 뽑아 줘"
SECONDARY = "간부 브리핑은 결재가 필요한 쟁점을 첫머리에 한 문장으로 적어 줘"
STYLE = "간부 브리핑의 첫머리에 결정할 사항을 한 문장으로 제시한다."
DAY = 86400


def enable(c, model=SOLAR, enabled=True):
    r = c.put(model+"/account/auto-memory",json={"enabled":enabled})
    assert r.is_success, r.text
    return r.json()["dailyMemory"]


def last(c):
    return c.get(LUNA+"/me").json()["dailyMemory"]


def run(c, n=1):
    return asyncio.run(c.web.daily.run_due(daily.slot(now())+n*DAY))


def proposal(*quotes, kind="method", body=STYLE, merge=()):
    evidence=[dict(id="U"+str(i),quote=q) for i,q in enumerate(quotes or (FIRST,SECONDARY),1)]
    return dict(kind=kind,body=body,evidence=evidence,merge=list(merge))


def test_daily_boundary_and_model(browsers, site):
    pc,phone=browsers(),browsers()
    login(phone,register(pc))
    assert last(pc) is None
    assert pc.get(LUNA+"/me").json()["autoMemory"]
    assert enable(pc,enabled=False) is None
    say(pc,_thread(pc),"luna","이전 대화의 특별한 내용")
    assert enable(pc)["model"]=="solar"
    first=say(pc,_thread(pc),"luna",FIRST)
    second=say(phone,_thread(phone),"luna",SECONDARY)
    assert not site.models[1].inputs
    assert run(pc,0)==0
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    assert run(phone)==1
    assert last(pc)["state"]=="done", last(pc)
    assert last(pc)["added"]==1, last(pc)
    assert run(pc)==0
    assert len(site.models[1].inputs)==1
    packet=json.loads(site.models[1].inputs[0][0]["content"].splitlines()[-1])
    assert [s["text"] for s in packet["user"]]==[FIRST,SECONDARY]
    assert "기본 응답" not in str(packet) and first not in str(packet)
    m,=pc.get(LUNA+"/memories").json()
    assert (m["body"],m["dailyModel"],m["source"],m["basis"])==(STYLE,"solar",second,[first])
    say(phone,_thread(phone),"luna","간부 브리핑 자료를 만들어 줘")
    assert STYLE in str(site.models[0].inputs[-1])
    assert "daily_user_pattern" in str(site.models[0].inputs[-1])
    say(pc,_thread(pc),"luna","오늘 날씨는 어떤가요?")
    assert STYLE not in str(site.models[0].inputs[-1])


def saved(c):
    return c.get(LUNA+"/memories").json()


def pair(c, **kw):
    paths=[_thread(c),_thread(c)]
    turns=[say(c,p,"luna",q,**kw) for p,q in zip(paths,(FIRST,SECONDARY))]
    return paths,turns


def test_korean_time_slot_crosses_date_and_year():
    boundary=datetime(2027,1,1,3,0,tzinfo=daily.ZONE).timestamp()
    assert daily.slot(boundary-1)==boundary-DAY
    assert daily.slot(boundary)==boundary==daily.slot(boundary+DAY-1)


def test_two_days_merge_provenance_and_revoke(browsers,site):
    c=browsers()
    register(c);enable(c)
    first=say(c,_thread(c),"luna",FIRST)
    assert run(c)==1 and last(c)["calls"]==0 and not site.models[1].inputs
    second=say(c,_thread(c),"luna",SECONDARY)
    assert run(c)==0
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    assert run(c,2)==1
    m,=saved(c)
    assert m["source"]==second and m["basis"]==[first]
    packet=json.loads(site.models[1].inputs[-1][0]["content"].splitlines()[-1])
    assert [u["new"] for u in packet["user"]]==[False,True]
    third="간부 브리핑 맨 위에는 승인받을 쟁점을 한 문장으로 밝혀 줘"
    t=say(c,_thread(c),"luna",third)
    site.models[1].replies=[dump(dict(items=[proposal(third,merge=["M1"])]))]
    assert run(c,3)==1 and last(c)["merged"]==1
    newer,=saved(c)
    assert newer["id"]!=m["id"] and newer["source"]==t and set(newer["basis"])=={first,second}
    assert c.delete(SOLAR+"/memories/"+m["id"]).status_code==404
    assert enable(c,enabled=False) is None and saved(c)==[newer]
    assert c.delete(SOLAR+"/memories/"+newer["id"]).is_success
    enable(c)
    say(c,_thread(c),"luna",FIRST)
    assert run(c,4)==1 and last(c)["calls"]==0 and not saved(c)
    with c.web.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_memory_basis").fetchall()
        assert not db.execute("SELECT 1 FROM galpi_daily_memory").fetchall()
        assert {t,first,second}<={r[0] for r in db.execute("SELECT turn FROM withheld")}


@pytest.mark.parametrize("switch",["/account/auto-memory","/personalize"])
def test_suspend_has_no_backfill(browsers,site,switch):
    c=browsers()
    register(c);enable(c)
    say(c,_thread(c),"luna",FIRST)
    assert c.put(LUNA+switch,json={"enabled":False}).is_success
    assert not last(c)
    say(c,_thread(c),"luna",SECONDARY)
    assert c.put(LUNA+switch,json={"enabled":True}).is_success
    if switch.endswith("auto-memory"):
        assert last(c)["model"]=="luna" and last(c)["slot"]==0
    assert run(c)==0
    say(c,_thread(c),"luna",FIRST)
    assert run(c)==1 and last(c)["calls"]==0
    assert not saved(c) and not site.models[1].inputs and len(site.models[0].inputs)==3


def test_isolation_no_assistant_attachment_or_other_scope(browsers,site):
    c,d=browsers(),browsers()
    register(c);register(d,SECOND)
    enable(c);enable(d)
    say(d,_thread(d),"luna",FIRST)
    say(c,_thread(c),"luna",SECONDARY,workspace="해양")
    say(c,_thread(c),"luna","이번 전시회에서만 이 표식을 사용해 줘")
    say(c,_thread(c),"luna","이번만 승인 코드를 비워 둬")
    say(c,_thread(c),"luna","사양은 그냥 저장하지 마")
    assert run(c)==2
    assert not site.models[1].inputs
    doc=upload(c,LUNA,"내부 첨부 내용 숨김")
    site.models[0].replies=["모델의 제안은 보내면 안 됨"]
    one=say(c,_thread(c),"luna",FIRST,workspace="내륙")
    two=say(c,_thread(c),"luna",SECONDARY,workspace="내륙")
    say(c,_thread(c),"luna","파일의 첫 문장을 찾아 줘",files=[doc])
    site.models[1].replies=[dump(dict(items=[proposal(kind="preference")]))]
    assert run(c,2)==1
    m,=saved(c)
    assert not saved(d) and m["scope"]=="내륙" and m["kind"]=="method"
    assert d.delete(LUNA+"/memories/"+m["id"]).status_code==404
    for tid in (one,two):
        assert d.get(SOLAR+"/turns/"+tid+"/origin").status_code==404
    assert len(site.models[1].inputs)==1
    trace=str(site.models[1].inputs)
    assert all(val not in trace for val in ("내부 첨부","모델의 제안","해양","내륙",doc,"전시회","저장하지 마","비워 둬"))
    say(c,_thread(c),"luna","간부 브리핑 자료를 준비해 줘",workspace="해양")
    assert STYLE not in str(site.models[0].inputs[-1])


def test_sibling_and_same_thread_are_not_independent(browsers,site):
    c=browsers()
    register(c);enable(c)
    p=_thread(c)
    say(c,p,"luna",FIRST)
    t=say(c,p,"luna",SECONDARY)
    fork=c.post(p+"/branch",json={"before":t,"explicit":True}).json()["id"]
    say(c,LUNA+"/chats/"+fork,"luna",SECONDARY)
    assert run(c)==1 and last(c)["calls"]==0
    assert not saved(c) and not site.models[1].inputs


def test_out_of_scope_provider_unavailable_no_reroute(browsers,site):
    c=browsers()
    register(c);enable(c)
    assert not any(r.path.endswith('/account/daily-memory') for r in c.web.work.routes if hasattr(r,"path"))
    assert c.put(LUNA+"/account/daily-memory",json={"enabled":True}).status_code in (404,405)
    assert enable(c,LUNA)["model"]=="solar"
    assert c.put(SOLAR+"/account/auto-memory",json={"enabled":True,"model":"other"}).status_code==422
    pair(c)
    site.models[1].key="changed/destination"
    assert run(c)==1
    assert not saved(c) and not site.models[1].inputs and len(site.models[0].inputs)==2
    assert not run(c)


def test_foreground_memory_survives_daily(browsers,site):
    c=browsers()
    register(c);enable(c)
    for i in range(2):
        say(c,_thread(c),"luna","문장 끝은 명사형으로 작성해 주세요.")
    prior,=saved(c)
    assert prior["basis"] and not prior.get("dailyModel")
    assert run(c)==1 and not site.models[1].inputs and saved(c)==[prior]


def test_protected_memory_unmergeable(browsers,site):
    c=browsers()
    register(c);enable(c)
    assert c.put(SOLAR+"/memories/new",json=dict(scope="global",body="간부 브리핑은 일정 먼저",kind="method",confirmed=True)).is_success
    assert c.put(SOLAR+"/memories/new",json=dict(scope="global",body="산책할 장소는 해변을 선호",confirmed=True)).is_success
    prior=saved(c)
    pair(c)
    site.models[1].replies=[dump(dict(items=[proposal(merge=["M1"])]))]
    assert run(c)==1 and last(c)["skipped"]==1
    packet=json.loads(site.models[1].inputs[-1][0]["content"].splitlines()[-1])
    assert len(packet['memories'])==1 and packet['memories'][0]["mode"]=="protected"
    assert "산책" not in str(packet)
    assert saved(c)==prior


def test_single_switch_default_pin_and_catchup(browsers,site,monkeypatch):
    c=browsers()
    register(c)
    assert c.get(SOLAR+"/me").json()["autoMemory"] and last(c) is None
    # Merely opening a model or an empty chat doesn't bind the job.
    _thread(c,SOLAR)
    assert last(c) is None and not run(c,0)
    say(c,_thread(c),"luna",FIRST)
    say(c,_thread(c,SOLAR),"solar",SECONDARY)
    assert last(c)["model"]=="luna"
    site.models[0].replies=[dump(dict(items=[proposal()]))]
    monkeypatch.setattr(daily,"now",lambda:daily.slot(now())+DAY)
    async def startup():
        # The site fixture already owns the index lifespan. Restart only this
        # account worker here. The browser run covers the full site lifespan.
        async with c.web.daily.attached():
            for _ in range(200):
                if last(c)["state"]=="done":
                    break
                await asyncio.sleep(.01)
            assert last(c)["added"]==1
        assert not await daily.Daily(c.web.work).run_due()
    asyncio.run(startup())
    assert len(site.models[0].inputs)==2 and len(site.models[1].inputs)==1
    assert saved(c)[0]["dailyModel"]=="luna"
    enable(c,enabled=False)
    assert not last(c) and saved(c)[0]["body"]==STYLE


def test_boundaries_and_parallel_workers(browsers,site,monkeypatch):
    c=browsers()
    register(c);enable(c)
    at=daily.slot(now())+DAY
    monkeypatch.setattr(daily,"now",lambda:at-1)
    say(c,_thread(c),"luna",FIRST)
    monkeypatch.setattr(daily,"now",lambda:at)
    say(c,_thread(c),"luna",SECONDARY)
    assert run(c)==1 and last(c)["calls"]==0
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    async def both():
        return await asyncio.gather(c.web.daily.run_due(at+DAY),daily.Daily(c.web.work).run_due(at+DAY))
    assert sorted(asyncio.run(both()))==[0,1]
    assert len(site.models[1].inputs)==len(saved(c))==1


@pytest.mark.parametrize("event",["off","personal","withdraw","delete","turn"])
def test_changes_during_model_request_discard_result(browsers,site,event,monkeypatch):
    c=browsers()
    register(c);enable(c)
    paths,tids=pair(c)
    provider=site.models[1]
    called=[]
    original=provider.stream
    previous=None
    async def intercept(*args):
        nonlocal previous
        called.append(event)
        with c.web.db() as db:
            owner=db.execute("SELECT owner FROM turns WHERE id=?",(tids[0],)).fetchone()[0]
            if event=="off":
                assert enable(c,enabled=False) is None
                enable(c)
            elif event=="personal":
                assert c.put(SOLAR+"/personalize",json={"enabled":False}).is_success
            elif event=="withdraw":
                db.execute("INSERT INTO withheld VALUES(?,?)",(owner,tids[0]))
            elif event=="delete":
                assert c.delete(paths[1]).is_success
            else:
                previous = db.execute("SELECT status FROM turns WHERE id=?", (tids[1],)).fetchone()[0]
                db.execute("UPDATE turns SET status='running' WHERE id=?",(tids[1],))
        async for item in original(*args):
            yield item
    provider.replies=[dump(dict(items=[proposal()]))]
    monkeypatch.setattr(provider,"stream",intercept)
    assert run(c)==1 and called==[event]
    assert not saved(c)
    assert not last(c) or last(c)["state"] in {"changed","ready"}
    if event=="turn":
        assert last(c)["state"]=="changed"
        monkeypatch.setattr(provider,"stream",original)
        with c.web.db() as db:
            db.execute("UPDATE turns SET status=? WHERE id=?", (previous,tids[1]))
        provider.replies=[dump(dict(items=[proposal()]))]
        assert run(c,2)==1 and last(c)["state"]=="done"
        assert last(c)["lastSuccess"] and len(saved(c))==1
        assert run(c,3)==0


def test_no_model_on_noop_and_retry_once_next_day(browsers,site):
    c=browsers()
    register(c);enable(c)
    assert run(c)==0
    pair(c)
    site.models[1].replies=['{"items":[],"items":[]}',dump(dict(items=[proposal()]))]
    assert run(c)==1 and last(c)["state"]=="failed" and not saved(c)
    assert last(c)["calls"]==1
    assert not run(c) and len(site.models[1].inputs)==1
    assert run(c,2)==1 and last(c)["state"]=="done"
    assert len(saved(c))==1 and run(c,3)==0


def test_separate_pages_no_replay_of_completed_work(browsers,site,monkeypatch):
    monkeypatch.setattr(daily,"PAGE",2)
    c=browsers()
    register(c);enable(c)
    _,old=pair(c)
    for q in ("모임 안내에는 장소를 강조해 줘","모임 소식의 위치는 굵게 부탁해"):
        say(c,_thread(c),"luna",q)
    site.models[1].replies=[dump(dict(items=[proposal()])),"",dump(dict(items=[]))]
    assert run(c)==1 and last(c)["state"]=="failed"
    assert last(c)["calls"]==2
    assert last(c)["added"]==1 and len(saved(c))==1 and not run(c)
    assert run(c,2)==1 and last(c)["state"]=="done" and len(saved(c))==1
    assert len(site.models[1].inputs)==3
    assert FIRST not in str(site.models[1].inputs[-1])
    with c.web.db() as db:
        assert db.execute("SELECT count(*) FROM galpi_daily_input WHERE done=1").fetchone()[0]==4


@pytest.mark.parametrize("idx",[0,1])
def test_delete_either_source_drops_summary_and_vector(browsers,site,idx):
    c=browsers()
    register(c);enable(c)
    paths,_=pair(c)
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    assert run(c)==1
    m,=saved(c)
    with c.web.db() as db:
        db.execute("INSERT INTO record_vectors(owner,record) SELECT owner,id FROM memories WHERE id=?",(m["id"],))
    assert c.delete(paths[idx]).is_success
    assert not saved(c) and c.get(paths[1-idx]).json()["turns"]
    with c.web.db() as db:
        assert db.execute("SELECT 1 FROM galpi_daily_memory WHERE memory=?",(m["id"],)).fetchone()
    assert c.post(paths[idx]+"/restore").is_success
    assert [r["id"] for r in saved(c)]==[m["id"]]
    assert c.delete(paths[idx]).is_success
    with c.web.db() as db:
        deleted=db.execute("SELECT deleted FROM chat_trash WHERE chat=?",(paths[idx].rsplit('/',1)[-1],)).fetchone()[0]
    c.web.work.state.store.purge_trash(deleted+604800)
    with c.web.db() as db:
        for table in ("galpi_daily_memory","galpi_memory_basis","record_vectors"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchall()


def test_retire_exact_quotes_not_unrelated_work(browsers,site):
    c=browsers()
    register(c);enable(c)
    p=_thread(c)
    say(c,_thread(c),"luna","시작은 30일. "+FIRST)
    say(c,p,"luna","장소는 신관 1층. "+SECONDARY)
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    assert run(c)==1
    m,=saved(c)
    assert c.delete(LUNA+"/memories/"+m['id']).is_success
    say(c,p,'luna','방금 말한 장소가 어디였지?')
    assert "신관 1층" in str(site.models[0].inputs[-1])
    assert SECONDARY not in str(site.models[0].inputs[-1])
    assert c.get(p).json()['turns'][0]['question'].endswith(SECONDARY)
    assert run(c,2)==1 and not saved(c)


@pytest.mark.parametrize("kind",["correct","withdraw","forget_lesson"])
def test_decision_independent_of_lesson(browsers,site,kind):
    from tests.galpi.test_personal import change
    c=browsers()
    register(c);enable(c)
    qs=["안전 때문에 야간 관찰회는 제외","안전 사고 우려로 야간 견학은 제외"]
    for q in qs:
        site.models[0].replies=[change(q,kind="exclude"),"알겠습니다"]
        say(c,_thread(c),"luna","예산안 검토. "+q)
    assert len(saved(c))==2
    current=saved(c)[0]['id']
    lesson=proposal(*qs,kind="experience",body="야간 현장 행사는 안전 우려로 제외해 왔다.")
    site.models[1].replies=[dump(dict(items=[lesson]))]
    assert run(c)==1 and last(c)["added"]==1
    assert "예산안" not in str(site.models[1].inputs[-1])
    m=next(m for m in saved(c) if m["kind"]=="experience")
    if kind=="correct":
        update="야간 견학은 안전요원 동행 조건으로 다시 채택"
        site.models[0].replies=[change(update,"update",current,"adopt"),"정정됨"]
        say(c,_thread(c),"luna",update)
        assert saved(c)[0]["quote"]==update
    elif kind=="withdraw":
        assert c.post(LUNA+"/decisions/"+current+"/withdraw").is_success
    else:
        assert c.delete(LUNA+"/memories/"+m['id']).is_success
        assert len(saved(c))==2 and all(x["active"] and not x["unavailable"] for x in saved(c))
    assert not any(x["kind"]=="experience" for x in saved(c))


def test_reject_fabricated_scope_quotes_extra_numbers_reused_turns():
    packet=review.Packet({"U1":review.Statement("T1","a",FIRST,False,"d1"),
                          "U2":review.Statement("T2","b",SECONDARY,True,"d2")},{})
    for bad in [proposal(FIRST),proposal(FIRST,"사용자가 하지 않은 말"),proposal(kind="experience"),
                proposal(body="언제나 간부 브리핑을 3줄로 쓴다"),proposal(merge=["M1"]),
                proposal(body="간부 브리핑은 [오늘의 일정]으로 시작한다"),
                proposal(body="이번만 간부 브리핑은 한 줄로 한다")]:
        assert not review.validated(packet, review.Proposal(**bad))
    assert review.validated(packet,review.Proposal(**proposal()))
    from pydantic import ValidationError
    for key in ("scope","source","active","recipient","owner","instruction"):
        with pytest.raises(ValidationError):
            review.Proposal(**proposal(),**{key:"other"})


def test_only_learned_methods_match_by_topic_even_after_direct_edit(browsers,site):
    c=browsers()
    register(c)
    common="직접 입력한 공통 작성 방식"
    assert c.put(LUNA+"/memories/new",json=dict(body=common,scope="global",kind="method",confirmed=True)).is_success
    pair(c)
    site.models[0].replies=[dump(dict(items=[proposal()]))]
    assert run(c)==1
    m=next(m for m in saved(c) if m.get("dailyModel"))
    edited="간부 브리핑에는 결재할 사항과 금액을 앞에 둔다."
    assert m["matchingWork"] and c.put(SOLAR+"/memories/"+m["id"],json=dict(
        body=edited,scope="global",kind="method",confirmed=True)).is_success
    new=next(m for m in saved(c) if m["body"]==edited)
    assert new["matchingWork"] and not new.get("dailyModel") and not new["basis"]
    say(c,_thread(c),"luna","가을에 볼 수 있는 꽃은?")
    assert common in str(site.models[0].inputs[-1]) and edited not in str(site.models[0].inputs[-1])
    say(c,_thread(c),"luna","간부 브리핑 초안을 작성해 줘")
    assert edited in str(site.models[0].inputs[-1]) and "matching_work_only" in str(site.models[0].inputs[-1])
    assert c.delete(LUNA+"/memories/"+new['id']).is_success
    assert saved(c)[0]["body"]==common


def test_restricted_old_inputs_only_eligible_for_original_provider(browsers,site):
    from galpi import web_access
    from tests.galpi.test_website import login as previous
    previous(site)
    sid=upload(site,LUNA,"예전 전용 원본","legacy.txt")
    c=browsers()
    c.cookies.set(web_access.COOKIE,site.cookies.get(web_access.COOKIE),domain="galpi.test")
    register(c,link=True);enable(c)
    say(c,_thread(c),"luna",FIRST,files=[sid])
    say(c,_thread(c),"luna",SECONDARY)
    assert run(c)==1 and last(c)["calls"]==0 and not site.models[1].inputs
    assert not saved(c)


def test_personal_defaults_keep_user_priority(browsers,site):
    c=browsers()
    register(c)
    manual="답변은 우리말로 작성해 줘"
    assert c.put(SOLAR+"/memories/new",json=dict(scope="global",body=manual,confirmed=True)).is_success
    q1="응답에서 영어 약어를 쓰면 원래 단어도 같이 보여 줘"
    q2="낯선 줄임말에는 전체 명칭을 함께 적어 줘"
    inferred="영어 약어에는 전체 명칭을 병기한다."
    for text in (q1,q2):
        say(c,_thread(c),"luna",text)
    site.models[0].replies=[dump(dict(items=[proposal(q1,q2,kind="preference",body=inferred)]))]
    assert run(c)==1 and last(c)["added"]==1
    say(c,_thread(c,SOLAR),"solar","설명할 수 있니?")
    prompt=dump(site.models[1].inputs[-1])
    assert prompt.index(manual)<prompt.index(inferred)
    assert "daily_user_pattern" in prompt


@pytest.mark.parametrize("text", [
    "이번만 신규 안내를 강조해 줘", "비밀번호: TEST_ONLY", "예문: 제목 앞에 괄호를 표기해 줘",
    "이메일 test@example.org 로 확인", "앞서 말한 취향을 잊어 줘", "앞으로 이렇게 작성해 줘. 기억하지 마.",
    "# 사용자 업무 작성", "> 인용한 이전 이야기", "사"*1601,
])
def test_excluded_input(text):
    assert not review.eligible(text)


def test_daily_method_does_not_wake_cold_encoder_on_unrelated_question(browsers,site,monkeypatch):
    from galpi.core.indexing import HistoryIndex
    from galpi import personal
    c=browsers()
    register(c)
    pair(c)
    site.models[0].replies=[dump(dict(items=[proposal()]))]
    assert run(c)==1 and last(c)["added"]==1
    seen=[]
    real=personal.record_order

    def rank(*args,**kwargs):
        seen.append(kwargs.get("dense",True))
        return real(*args,**kwargs)

    monkeypatch.setattr(personal,"record_order",rank)
    monkeypatch.setattr(HistoryIndex,"cold_encoder",property(lambda self: True))
    say(c,_thread(c,SOLAR),"solar","지구 공전 주기는?")
    assert seen==[False] and STYLE not in dump(site.models[1].inputs[-1])
    seen.clear()
    say(c,_thread(c,SOLAR),"solar","간부 브리핑 자료를 작성해")
    assert seen==[False] and STYLE in dump(site.models[1].inputs[-1])
    seen.clear()
    monkeypatch.setattr(HistoryIndex,"cold_encoder",property(lambda self: False))
    say(c,_thread(c,SOLAR),"solar","간부 브리핑 자료를 작성해")
    assert seen==[True] and STYLE in dump(site.models[1].inputs[-1])


def test_changed_connection_requires_exact_confirmation_then_recovers(browsers,site):
    c=browsers()
    register(c)
    enable(c)
    pair(c)
    with c.web.db() as db:
        db.execute("UPDATE galpi_daily SET destination=?",("0"*64,))
    assert run(c)==1
    paused=last(c)
    assert paused["pause"]=="connection" and paused["state"]=="changed"
    assert not site.models[1].inputs
    path="/account/auto-memory/reconnect"
    payload={"confirmation":paused["confirmation"]}
    assert c.put(LUNA+path,json=payload).status_code==409
    assert c.put(SOLAR+path,json={"confirmation":"1"*64}).status_code==409
    assert c.put(SOLAR+path,json=payload).is_success
    assert c.put(SOLAR+path,json=payload).status_code==409
    assert not site.models[1].inputs
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    assert run(c)==1 and run(c)==0
    assert last(c)["state"]=="done" and last(c)["lastSuccess"] and not last(c).get("pause")
    assert len(saved(c))==1


def test_changed_guard_no_remaining_turns_is_not_a_permanent_warning(browsers,site):
    c=browsers()
    register(c)
    enable(c)
    with c.web.db() as db:
        db.execute("UPDATE galpi_daily SET state='changed',slot=?", (daily.slot(now()),))
    assert last(c)["state"]=="idle"


def test_connection_restored_resumes_same_slot_once(browsers,site):
    c=browsers()
    register(c)
    enable(c)
    pair(c)
    model=site.models[1]
    original=model.key
    model.key="changed/destination"
    assert run(c)==1 and run(c)==0
    assert last(c)["pause"]=="connection" and not model.inputs
    model.key=original
    model.replies=[dump(dict(items=[proposal()]))]
    assert last(c)["state"]=="ready" and not last(c).get("confirmation")
    assert run(c)==1 and run(c)==0
    assert last(c)["state"]=="done" and last(c)["lastSuccess"]
    assert not last(c).get("pause") and len(model.inputs)==1
    model.key="changed/destination"
    assert last(c)["state"]=="done" and not last(c).get("pause")


def test_idle_connection_change_does_not_request_consent_until_needed(browsers,site):
    c=browsers()
    register(c)
    enable(c)
    site.models[1].key="changed/destination"
    assert not last(c).get("pause") and not last(c).get("confirmation")
    assert not run(c)


def test_waiting_account_does_not_block_other_reconnections(browsers,site):
    first,second=browsers(),browsers()
    register(first)
    register(second,SECOND)
    for c in (first,second):
        enable(c)
        pair(c)
    with first.web.db() as db:
        db.execute("UPDATE galpi_daily SET destination=?",("0"*64,))
    assert run(first)==2 and run(first)==0
    path=SOLAR+"/account/auto-memory/reconnect"
    token={"confirmation":last(second)["confirmation"]}
    assert first.put(path,json=token).status_code==409
    assert second.put(path,json=token).is_success
    site.models[1].replies=[dump(dict(items=[proposal()]))]
    assert run(first)==1 and run(first)==0
    assert last(first)["pause"]=="connection" and not saved(first)
    assert last(second)["state"]=="done" and len(saved(second))==1
