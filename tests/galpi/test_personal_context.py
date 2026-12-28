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
    from galpi.backend.runtime import GUIDE
    calls = []
    original = api.model.stream
    async def trace(items,tools,final,n):
        size = limits(items) + limits(tools) + limits(GUIDE) + 2048
        calls.append((n, size, [t.get("name") for t in tools]))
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
    api.model.replies=[action("writing_method","choice",method="press-release"),"최종 문안"]
    send(api,api.chat,"보도자료로 만들어줘",writing_mode="auto")
    assert len(calls)==2 and all(n==cap and size+n<32768 for n,size,_ in calls)
    assert "writing_method" in calls[0][2] and "personal_memory" in calls[0][2]
    assert result(api.model,"choice")["writing_method"]=="press-release"
    items = api.model.inputs[-2]
    assert items[-1]["content"][-1]["text"]=="보도자료로 만들어줘"
    assert "주요 조건을 유지" in dump(items) and "6 번째 기존 초안" in dump(items)
    assert api.get(api.chat).json()["turns"][-1]["answer"] == "최종 문안"


@pytest.mark.parametrize("scoped,exact", [(False, False), (True, False), (True, True)])
def test_writing_menu_space_only_released_for_one_complete_issued_result(store, scoped, exact):
    from types import SimpleNamespace

    from galpi.backend.runtime import GUIDE, Luna
    from galpi.runtime import Run
    from tests.core.test_execution import Wire

    turn = prior(store, "Trequest", status="running", answer="")
    params = SimpleNamespace(target=None, web=False, history=False, correction=False, writing_mode="auto")
    wire = Wire([])
    wire.capabilities = Capabilities(32768, 16384, exact_count=exact)
    if scoped:
        wire.key = Luna.key
    run = Run(store, "self", turn, params, wire, None)
    lookup = run.writing
    assert lookup.scoped == scoped
    method = dict(method="policy-report")
    if scoped:
        lookup.local_edit = True
    call = dict(name="writing_method")
    value = dict(type="function_call_output", call_id="issued", output=dump(lookup.read(method)))
    overhead = run.overhead
    saving = run.menu_saving
    assert run.tool_reserve == lookup.reserve - saving
    if exact:
        assert saving == 0 and run.release_tool_space(call, value, limits(value) + 1) == 0
        return
    assert saving > 0
    needed = limits(value) + 1 - saving
    assert run.release_tool_space(dict(name="read"), value, needed) == 0
    assert run.release_tool_space(call, dict(value, output=value["output"][:-1]), needed) == 0
    assert run.release_tool_space(call, value, needed - 1) == 0
    assert run.overhead == overhead and run.menu_saving == saving
    assert run.release_tool_space(call, value, needed) == saving
    assert run.release_tool_space(call, value, limits(value) + 1) == 0
    lookup.observe([value])
    assert run.overhead == overhead - saving
    assert run.overhead >= limits(run.request_tools([value])) + limits(GUIDE) + 2048


@pytest.mark.parametrize("extra", [0, 1])
def test_last_result_in_batch_accounts_for_json_separator(api, monkeypatch, extra):
    from galpi.runtime import Run

    model = api.model
    model.capabilities = Capabilities(32768, 8192)
    release = Run.release_tool_space
    savings = []

    def sized_result(self, call, value, available):
        if call["name"] == "read":
            # Fill the last slot exactly or exceed it by a single separator.
            value["output"] = dump({"body": ""})
            padding = available - 1 - limits(value) + extra
            value["output"] = dump({"body": "x" * padding})
        freed = release(self, call, value, available)
        savings.append(freed)
        return freed

    async def reply(items, tools, final, cap):
        if not model.inputs:
            model.inputs.append([])
            yield "response", dict(status="completed", output=[
                action("writing_method", "guide", method="press-release"),
                action("read", "end", source="unused", start=1, count=1)])
        else:
            model.inputs.append(items)
            yield "delta", "보도자료"
            yield "response", dict(status="completed", output=[])

    monkeypatch.setattr(Run, "release_tool_space", sized_result)
    model.stream = reply
    send(api, api.chat, "보도자료 초안을 써 줘.", writing_mode="auto")
    assert len(savings) == 2 and savings[0] > 0 and savings[1] == 0
    assert result(model, "guide")["writing_method"] == "press-release"
    if extra:
        assert result(model, "end")["error"] == "range_too_large"
    else:
        assert result(model, "end")["body"]


def test_invalid_compaction_still_finishes_automatic_writing(api):
    api.model.compaction_mode = "native"
    api.model.capabilities = Capabilities(32768, 8192, native=False)
    response = api.post(api.chat + "/send", json=dict(
        text="보도자료를 작성해 줘.", approve=True, writing_mode="auto"))
    response.raise_for_status()
    assert api.get(api.chat).json()["turns"][-1]["status"] == "failed"
    assert not api.model.inputs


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
