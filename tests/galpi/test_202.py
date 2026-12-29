"""Galpi 2.0.2. Synthetic sources, real API/session projections, recorded provider."""
import json
import pytest

from galpi.core.context import BOUNDARY, Exchange
from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.continuity import _digest
from galpi.packing import select_passages
from galpi.reading import Reading
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_linked_work import work, decide
from tests.galpi.test_website import LUNA, SOLAR, _thread, site
from galpi.writing.lookup import Lookup


def test_units_table_and_query_share():
    rows = [dict(n=n, body="상세"*50) for n in range(1, 81)]
    for i in (18, 19, 20):
        rows[i]["cell"] = {"table": 1, "row": i-18, "col": 0, "rowSpan": 2}
    rows[19]["body"] = "모의실험 특이조건"
    rows[20]["cell"]["parentCell"] = {"table": 1}
    spans = [dict(start=i, end=i+19) for i in range(1, 81, 20)]
    out = select_passages(rows, spans, 6200, ["특이조건"])
    assert [r for r in out if r.get("cell")] == rows[18:21]
    assert spans[0]["tables"] == [[19, 21]]
    assert any(r["n"] > 60 for r in out) and limits(out) + limits(spans) <= 6200


def test_gaps_require_real_visible_block_and_edition():
    record = dict(source="D1", version=3, blocks=9, ref="S1", status="extracted", passages=[{"n":1}])
    read = Reading(list(Exchange("T","q",None,[record]).items())[0], ["D1"])
    hit = dict(source="D1", edition=3, ref="S2", n=4)
    for value in (dict(hit, span=[0,100,200]), dict(hit, edition=2), dict(hit, source="D9")):
        read.record(value)
    assert read.summary()[0]["missing"] == [(2,9)]
    read.record({"results":{"documents":{"hits":[hit]}}})
    assert read.summary()[0]["missing"] == [(2,3),(5,9)]
    assert not Reading({"content":[{"text":BOUNDARY+dump([record])}]}, ["D1"]).docs


def metered(recorder):
    # The fixture normally has no usage receipts. Test the real follow-up
    # reservation branch with synthetic counts; keep the configured cap.
    original=recorder.stream
    async def stream(items, tools, final, cap):
        async for name, value in original(items,tools,final,cap):
            if name=="response":
                count=limits(items)//2
                value["usage"]={"input_tokens":count,"total_tokens":count+256}
            yield name,value
    recorder.stream=stream


def test_signed_in_unread_and_retry(browsers, site):
    c=browsers()
    register(c)
    p=site.models[1]
    metered(p)
    docs=[upload(c,SOLAR,"\n".join(f"{i} "+ ("비교자료"*52) for i in range(140)), f"{j}.txt") for j in range(2)]
    path=_thread(c,SOLAR)
    p.replies=[action("read","u",source="unread",start=1,count=30),
               action("read","u2",source="unread",start=1,count=30), "비교 완료"]
    say(c,path,"solar","두 파일 구간 비교",files=docs)
    first=p.inputs[0][-1]["content"][0]["text"]
    old={r["source"]:{b["n"] for b in r.get("passages",[])}
         for r in json.loads(first[len(BOUNDARY):]) if "blocks" in r}
    for cid in ("u","u2"):
        value=result(p,cid)
        assert "pages" in value
        for page in value["pages"]:
            for b in page["passages"]:
                assert b["n"] not in old[b["source"]]
                old[b["source"]].add(b["n"])
        assert value["remaining_blocks"]==sum(140-len(s) for s in old.values())
    assert all(len(s)==140 for s in old.values())
    assert not any(r.get("attachmentGaps") for r in c.get(path).json()["turns"][-1]["receipts"])
    # A different request without current attachments cannot enumerate the library.
    p.replies=[action("read","u3",source="unread",start=1,count=30),"완료"]
    say(c,_thread(c,SOLAR),"solar","이어서 확인해줘")
    assert result(p,"u3").get("error")


def test_duplicate_read_and_partial_coverage(browsers,site):
    c=browsers()
    register(c)
    p=site.models[0]
    metered(p)
    sid=upload(c,LUNA,"\n".join(f"{i} "+ "b"*1500 for i in range(200)))
    path=_thread(c)
    p.replies=[action("read","a",source=sid,start=6,count=2),
               action("read","b",source=sid,start=6,count=2),"초안"]
    say(c,path,"luna","첨부 확인",files=[sid])
    a,b=result(p,"a"),result(p,"b")
    assert b["already_provided"] and b["refs"] == [r["ref"] for r in a["passages"]]
    assert "passages" not in b
    gap=c.get(path).json()["turns"][-1]["receipts"][-1]["attachmentGaps"][0]
    assert gap["source"]==sid and 0<gap["provided"]<gap["total"]==200 and gap["missing"]


@pytest.mark.parametrize("home,dest,first,second",[(SOLAR,LUNA,"solar","luna"),(LUNA,SOLAR,"luna","solar")])
def test_close_topics_across_models(browsers,site,home,dest,first,second):
    c=browsers()
    register(c)
    a,b=site.models if home==LUNA else reversed(site.models)
    for name, day in (("서부","11월 4일"), ("동부","12월 8일")):
        path=_thread(c,home)
        a.replies=[name+" 수영장 정기점검 일정. "+day+" 휴장", "기존 이용권 유지"]
        t=say(c,path,first,name+" 수영장 정기점검 일정 공지문을 써줘.")
        decide(c, home,path,t,day+" 휴장",reason=name+" 보수")
        say(c,path,first,name+" 이용권은 연장해 줘")
    say(c,_thread(c,dest),second,"지난번 서부 수영장 정기점검 일정 공지문 다시 써줘")
    items=str(work(b))
    assert "11월 4일" in items and "서부 보수" in items and "서부 이용권" in items
    assert "12월 8일" not in items and "동부 이용권" not in items


def test_skill_offer_only_after_accepted_result():
    methods=Lookup(scoped=True)
    menu=[methods.offer(None,{},None),{"name":"search"}]
    guide=methods.read(dict(method="policy-report",scope="document"))
    methods.observe([dict(type="function_call_output", output=dump(guide))])
    current=methods.remaining(menu)
    assert "policy-report" not in str(current) and "press-release" in str(current)
    assert current[1] is menu[1] and "policy-report" in str(menu)


def test_corrected_middle_in_shortened_message():
    original="x"*206+"중간 정정일은 4월 5일"+"y"*660
    frame=Exchange("T1",original,"초안",correction=True)
    frame.shorten("question")
    frames=[frame,Exchange("T2","정정일은 언제?",None)]
    _digest(frames,[("T1",original,"초안",True,[])],4000,None)
    assert "4월 5일" in frame.shortened["question"]["summary_excerpt"]["quote"]


def test_small_file_and_reference_reopen(browsers,site):
    c=browsers()
    register(c)
    p=site.models[1]
    original=p.stream
    menus=[]
    async def inspect(items, tools, final, cap):
        menus.extend(t['description'] for t in tools if t.get("name")=="read")
        async for event in original(items,tools,final,cap):
            yield event
    p.stream=inspect
    sid=upload(c,SOLAR,"서고 담당자는 안내팀")
    path=_thread(c,SOLAR)
    p.replies=["안내팀 [S2]"]
    t=say(c,path,"solar","담당자는?",files=[sid])
    assert "already present" in menus[0] and "unread" not in menus[0]
    ref=SOLAR+f"/turns/{t}/references/2"
    value=c.get(ref).json()
    assert value["version"]==1 and value["excerpt"]=="서고 담당자는 안내팀"
    c.put(SOLAR+f"/files/{sid}/permission",json={"enabled":False}).raise_for_status()
    assert c.get(ref).status_code==404


def test_oversized_table_header_and_vertical_spans():
    rows=[dict(n=n,body="항목"*60,cell=dict(table=1,row=str(n-1),col="0")) for n in range(1,201)]
    rows[24]["cell"]["rowSpan"]="2"
    rows[25]["body"]="정정액"
    spans=[dict(start=i,end=i+19) for i in range(1,201,20)]
    selected=select_passages(rows, spans, 7200, ["정정액"])
    assert {1,25,26}.issubset(r["n"] for r in selected)
    assert len(selected)<len(rows) and limits(selected)+limits(spans)<=7200
    assert all(r["tables"]==[[1,200]] for r in spans)


def test_whole_request_uses_only_measured_spare_capacity(browsers, site):
    c=browsers()
    register(c)
    p=site.models[1]
    docs=[upload(c,SOLAR,"\n".join(f"{n} "+ ("현장기록"*42) for n in range(120)),f"room{j}.txt")
          for j in range(3)]
    for question,complete in (("지정한 부분 중심으로 확인",False),("첨부 원문을 빠짐없이 검토해 줘",True)):
        path=_thread(c,SOLAR)
        say(c,path,"solar",question,files=docs)
        last=p.inputs[-1][-1]["content"]
        records=json.loads(last[0]["text"][len(BOUNDARY):])
        sizes=[len(r.get("passages",[])) for r in records if "blocks" in r]
        assert len(sizes)==3 and all(s>0 for s in sizes) and (sum(sizes)==360)==complete
        assert last[-1]["text"]==question
        assert limits(p.inputs[-1])<235000
        if complete:
            assert all("ranges" not in r for r in records if "blocks" in r)


def test_long_followup_keeps_early_user_correction(browsers,site):
    c=browsers()
    register(c)
    a,b=site.models
    path=_thread(c,LUNA)
    t=say(c,path,"luna","강변 도서관 재개관 홍보물 초안")
    # Preserve the application's explicit correction marker without asking
    # a second model to infer the meaning of a date or a decision.
    later=say(c,path,"luna","정정 일정은 7월 17일로 유지해.")
    with c.web.work.state.store.db() as db:
        c.web.work.state.store.add_items(db,later,"correction",[{}])
    for i in range(14):
        say(c,path,"luna",f"안내 문단 {i}의 표현만 다듬어 줘")
    say(c,_thread(c,SOLAR),"solar","지난번 강변 도서관 재개관 홍보물에 정정한 일정을 반영해 줘")
    related=work(b)
    assert any(r.get("turn")==t for r in related)
    assert any(r.get("user_marked_correction") and "7월 17일" in r["excerpt"] for r in related)


def test_partial_map_keeps_outline_bounds_and_excludes_review_notes():
    rows=[dict(n=1,level=1,body="운영계획"),dict(n=2,body="개요"),
          dict(n=3,level=2,parts=[dict(kind="body",text="담당 부서"),dict(kind="review_comment",text="검토자 메모")]),
          dict(n=4,body="행정팀"),dict(n=5,level=2,body="지원 기간")]
    ranges=[dict(start=1,end=2),dict(start=3,end=5)]
    select_passages(rows,ranges,2000,["담당"],name="plan.docx")
    assert ranges[1]["outline"][0] == dict(start=3,end=4,title="담당 부서",level=2,basis="markup")
    assert "검토자 메모" not in str(ranges)


def test_covered_subrange_uses_only_accepted_refs(browsers, site):
    c = browsers()
    register(c)
    p = site.models[0]
    metered(p)
    sid = upload(c, LUNA, "\n".join(f"{i} 원문" for i in range(1, 11)))
    p.replies = [action("read", label, source=sid, start=start, count=count) for label, start, count in
                 [("original", 3, 4), ("inside", 4, 2), ("overlap", 6, 2), ("large", 4, 31)]] + ["확인"]
    say(c, _thread(c), "luna", "자료 확인", files=[sid])
    first = result(p, "original")["passages"]
    subset = result(p, "inside")
    assert subset["already_provided"] and subset["refs"] == [r["ref"] for r in first[1:3]]
    assert subset["next_read"] == dict(source=sid, start=6, count=2)
    assert [r["n"] for r in result(p, "overlap")["passages"]] == [6, 7]
    assert result(p, "large")["error"] == "invalid_range"


def test_solar_followup_uses_local_edit_and_single_pass(browsers, site):
    from galpi.writing.directory import published_key
    from galpi.writing.profiles import EDIT_SCOPE, REPORT_SHAPE, REVISION

    c = browsers()
    register(c)
    p = site.models[1]
    path = _thread(c, SOLAR)
    menus = []
    original = p.stream

    async def collect(items, tools, final, cap):
        menus.extend(t for t in tools if t.get("name") == "writing_method")
        async for event in original(items, tools, final, cap):
            yield event

    p.stream = collect
    key = published_key("policy-report")
    p.replies = ["## 방안\n\n○ 현장 운영",
                 action("writing_method", "rev", method=key), "○ 본부 운영"]
    say(c, path, "solar", "운영 방안 보고서", writing_mode="auto")
    say(c, path, "solar", "보고서의 현장만 본부로 바꿔줘", writing_mode="auto")
    assert len(menus) >= 2
    assert all(key in m["parameters"]["properties"]["method"]["enum"] for m in menus[:2])
    assert EDIT_SCOPE not in menus[0]["description"] and EDIT_SCOPE not in menus[1]["description"]
    assert menus[1]["parameters"]["required"] == ["method"]
    assert result(p,"rev")["guidance"] == REVISION
    assert len(p.inputs) == 3 and REPORT_SHAPE not in str(p.inputs)
    assert "현장 운영" in str(p.inputs[-1])
