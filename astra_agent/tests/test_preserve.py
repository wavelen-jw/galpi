"""Use unapproved arbitrary tokens only in a local mock."""
import json
from astra_agent import context
from astra_agent.tests.test_context import prior, scene, store
from astra_agent.tests.test_execution import run, read, Wire
from chatnext.runtime import limits
from chatnext.store import dump


def test_pressure_reclaims_other_text_first_and_remains_chronological(store):
    parent = None
    marker = "자작나무 체험장 이송은 회관에서 지원한다."
    for i in range(38):
        detail = ("ᄀ"*600+marker+"구"*800) if i==12 else ("예행연습 "+str(i))*140
        parent=prior(store,"Titem"+str(i),parent,answer=detail)
    q="자작나무 체험장 설명을 그대로 찾아줘."
    frames,_=scene(store,parent,question=q)
    text=context.flatten(frames)
    nochange,info=context.fit(frames,limits(text)+1,None)
    assert nochange==text and info["reduced"]==[]
    items,info=context.fit(frames,20000,None)
    assert limits(items)<=20000 and marker in dump(items) and items[-1]["content"][-1]["text"]==q
    assert info["reduced"] and all(x["turn"]!="Titem12" for x in info["reduced"])
    order=[int(part["content"][-1]["text"].split("Titem")[-1]) for part in items[:-1] if part["role"]=="user"]
    assert order==sorted(order) and 12 in order


def test_explicit_target_kept_even_when_other_text_overlaps(store):
    a=prior(store,"Tbase",answer="대장 최초 문안"*250)
    b=prior(store,"Tother",a,answer="이름이 같은 체험센터"*1550)
    head=prior(store,"Tlast",b)
    frames,_=scene(store,head,question="체험센터 문안 확인",target=a)
    items,info=context.fit(frames,11000,a)
    assert items[1]["content"]=="대장 최초 문안"*250 and limits(items)<=11000
    assert "Tother" in dump(info)


def test_followup_reserve_uses_actual_same_turn_count_but_keeps_hard_ceiling(store):
    class Measured(Wire):
        async def stream(self,*args):
            async for k,v in super().stream(*args):
                if k=="response":
                    v["usage"]={"input_tokens":56000,"output_tokens":100,"total_tokens":56100}
                yield k,v
    wire=Measured([[read("Told")],"확인"])
    row,_=run(store,prior(store,"Told"),wire,question="초"*70000)
    assert [x[1] for x in wire.calls]==[False,False] and row["answer"]=="확인"
    receipts=json.loads(row["receipts"])
    r=next(x for x in receipts if x.get("operation")=="tool_reserve")
    assert r["observed"]==56000 and r["estimate"]<r["byte_bound"]
    assert r["estimate"]+r["byte_bound"]+2*16384<=500000-56100
