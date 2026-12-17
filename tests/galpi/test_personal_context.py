"""Long conversations, source addresses, and provider caps. No external calls."""
import pytest

from galpi.core.context import Exchange, flatten
from tests.core.test_app import Recorder, send
from tests.core.test_context import store, prior
from galpi.backend.compaction import Capabilities
from galpi.backend.history import extract_range
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.continuity import fit
from tests.galpi.test_application import action, opened, result
from tests.galpi.test_decisions import mark
from tests.galpi.test_onedit import api, isolated
from tests.galpi.test_packing import make
from tests.galpi.test_workspace import chat, offline
from galpi import create_app


def test_recent_plain_conversation_uses_intact_original_roles():
    f = [Exchange("Ta","안녕","좋은 아침"),Exchange("Tb","작업 시작",None)]
    original = flatten(f)
    items, receipt = fit(f,4000,None)
    assert original == items and "summary" not in receipt


def test_summary_retains_turn_addresses_for_original_read(store):
    history = {}
    prev = None
    for n in range(25):
        question = "문안을 더 간결하게 고쳐 줘. "+str(n)
        answer = ("이전 편집 원고 "+str(n)+"\n") * 80
        if n == 1:
            question = ("정정할 내용입니다.\n"*95 + "해오름 일정을 11월에서 12월로 정정.\n" +
                        "앞서 언급한 문구는 유지.\n"*95)
        prev = prior(store, "Told"+str(n),prev,question=question,answer=answer)
        history[prev] = dict(question=question,answer=answer)
    prev = prior(store,"Trecent",prev,question="자료 배치",answer="확정 전 문안")
    run, frames = make(store,prev,question="해오름 일정 반영")
    frames[1].correction = True
    frames[1].records.append({"user_marked_correction":True})
    kept, audit = fit(frames,7200,None,as_frames=True)
    assert limits(flatten(kept)) <= 7200 and audit["omitted_turns"] > 0
    assert audit["summary"] == "extractive"
    assert kept[-2].question=="자료 배치" and kept[-2].answer=="확정 전 문안"
    assert list(kept[-1].items())[0]["content"][-1]["text"]=="해오름 일정 반영"
    assert "12월로 정정" in dump(flatten(kept))
    quotes=[]
    for f in kept:
        for field in f.shortened.values():
            if 'summary_excerpt' in field:
                quotes.append(field["summary_excerpt"])
        for record in f.records:
            for item in record.get("earlier_turn_summary",[]):
                quotes.extend(item[k] for k in ("user","assistant_draft") if k in item)
    assert quotes
    for q in quotes:
        tid,loc = q["read"].split("@")
        assert extract_range(history[tid],loc)["body"]==q["quote"]
        value = run.evidence.tool("_page",dict(source=q["read"],start=1,count=1),dense=False)
        assert value["body"] == q["quote"]


def test_unreadable_and_implicit_assistant_draft_are_not_decisions():
    frames = [Exchange("Told","x"*1600+"숨긴 문구"+"x"*1500,None,addressable=False),
              Exchange("Tprev","새 업무","원문"), Exchange("Tnow","줄여 줘",None)]
    items, audit = fit(frames,1300,None)
    assert "숨긴 문구" not in dump(items) and "Told@" not in dump(items)
    assert 'decision' not in dump(items) and "summary" not in audit


def test_active_choice_keeps_user_reason_on_unlabelled_followup(tmp_path):
    p = Recorder()
    with opened(create_app(tmp_path/"g",p)) as (c,_,_,path):
        a = send(c,path,"전면 시행은 제외",history=True)
        choice = mark(c,path,a,"전면 시행","exclude",reason="예산 부족").json()["id"]
        b = send(c,path,"대신 시범 운영을 채택",history=True)
        assert "user_choice" in dump(p.inputs[-1]) and "exclude" in dump(p.inputs[-1])
        mark(c,path,b,"시범 운영","correct",reason="수요 먼저 파악",previous=choice).raise_for_status()
        send(c,path,"계속해",history=True)
        assert "user_choice" in dump(p.inputs[-1]) and "correct" in dump(p.inputs[-1])
        assert "exclude" not in dump(p.inputs[-1])
        send(c,path,"시범 운영 사유 반영",history=True)
        assert "수요 먼저 파악" in dump(p.inputs[-1]) and "예산 부족" not in dump(p.inputs[-1])
        send(c,chat(c),"다른 얘기",history=True)
        assert "수요 먼저 파악" not in dump(p.inputs[-1])


def test_optional_profile_and_catalog_yield_to_current_task():
    f = [Exchange("T0","문단 A","선택 원문"*100),Exchange("T1","문단 B","최근 문안"*80),
         Exchange("T2","이 부분만 고쳐 줘",None,records=[
             {"selected_answer":"T0"},{"available_documents":[{"name":"x"*9500}]},
             {"memory":"z"*6000},{"scope":"active selection","original":"현재 작업본"}])]
    kept,audit = fit(f,4600,"T0",as_frames=True)
    assert audit["optional_records_omitted"] == 2
    assert kept[0].answer == "선택 원문"*100 and kept[1].answer=="최근 문안"*80
    assert "현재 작업본" in dump(flatten(kept)) and limits(flatten(kept)) <= 4600


@pytest.mark.parametrize("cap",[4096,8192,16384])
def test_automatic_writing_with_memory_reserves_full_generation(api,cap):
    calls = []
    original = api.model.stream
    async def trace(items,tools,final,n):
        calls.append((n,limits(items),[t.get("name") for t in tools]))
        async for event in original(items,tools,final,n):
            yield event
    api.model.capabilities = Capabilities(32768,cap)
    api.model.stream = trace
    for i in range(9):
        api.put("/api/memories/new",json=dict(scope="global",kind="method",confirmed=True,
                  body=f"{i} 주요 조건을 유지하고 "+("자세한 설명. "*25))).raise_for_status()
    for i in range(7):
        api.model.replies = [str(i)+" 번째 기존 초안. "+("가나다라 "*350)]
        send(api,api.chat,f"이전 요청 {i}")
    calls.clear()
    api.model.replies=[action("writing_method","choice",method="event-plan"),"최종 문안"]
    send(api,api.chat,"행사계획으로 만들어줘",writing_mode="auto")
    assert len(calls)==2 and all(n==cap and size+n<32768 for n,size,_ in calls)
    assert "writing_method" in calls[0][2] and "personal_memory" in calls[0][2]
    assert result(api.model,"choice")["writing_method"]=="event-plan"
    items = api.model.inputs[-2]
    assert items[-1]["content"][-1]["text"]=="행사계획으로 만들어줘"
    assert "주요 조건을 유지" in dump(items) and "6 번째 기존 초안" in dump(items)
    assert api.get(api.chat).json()["turns"][-1]["answer"] == "최종 문안"


def test_near_window_trims_optional_profile_before_refusing_a_valid_request(api):
    # Size the synthetic request from the actual serialization overhead.
    from galpi.backend.runtime import GUIDE
    from galpi.runtime import menu
    from galpi.skills import BUILTINS
    from galpi.writing.lookup import Lookup
    api.model.capabilities = Capabilities(32768,8192)
    received = []
    original = api.model.stream
    async def trace(items,tools,final,n):
        received.append((n,limits(items)+limits(tools)+2048+limits(GUIDE),final))
        async for event in original(items,tools,final,n):
            yield event
    api.model.stream = trace
    api.put("/api/memories/new",json=dict(scope="global",kind="preference",confirmed=True,
               body="항상 "+("길게 쓰기. "*64))).raise_for_status()
    tools = menu(False, True, {"memory":BUILTINS["memory"]})
    tools.append(Lookup().offer(None,None,None))
    n = 32768 - 8192 - limits(GUIDE) - limits(tools) - 2048 - 320
    q = "x"*n
    send(api,api.chat,q,writing_mode="auto")
    assert received[0][0]==8192 and sum(received[0][:2])<=32768 and received[0][2]
    assert api.model.inputs[0][-1]["content"][-1]["text"] == q
