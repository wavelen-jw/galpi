"""Synthetic packet tests. Do not send fixtures to a provider."""
import asyncio
import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from galpi import form_packet
from galpi.onedit import share_form
from .fixtures import line, package
from . import local_document
from galpi import form_writer as drafting
from .test_recipient import table


def section(raw):
    with ZipFile(BytesIO(raw)) as z:
        return share_form._xml(z.read("Contents/section0.xml"))


def test_same_page_submission_and_evidence_are_separate():
    raw=package("".join(map(line,[
        "작성 방법","기준일은 9월 말","작성 예시","참여 999명","참고자료","목표 500명",
        "제출 서식","○ (사업명) 제목","○ (추진실적) 값","참고 2","자료 끝"])))
    isolated,info=form_packet.split(raw)
    assert (info["start"],info["stop"])==(6,9)
    assert info["guide"]=="작성 방법\n기준일은 9월 말"
    assert "500명" in info["reference"] and "999" not in info["reference"]
    text="".join(section(isolated).itertext())
    assert "사업명" in text and "999" not in text and "500" not in text
    changed,_=form_packet.split(raw,[7,8])
    assert len(section(changed))==1
    with pytest.raises(HTTPException):
        form_packet.split(raw,[6,12])
    assert "999명" in "".join(section(form_packet.whole_copy(raw,isolated,6,9)).itertext())


def test_unrelated_body_and_partial_field_are_not_cut():
    raw=package(line("올해 작성 방법은 추후 안내합니다.")+line("○ (사업명) 예시"))
    assert form_packet.split(raw)==(raw,None)
    raw=package(line("작성 지침",controls='<ctrl><fieldBegin id="9" type="CLICK_HERE"/></ctrl>')+
                line("제출 양식",controls='<ctrl><fieldEnd beginIDRef="9"/></ctrl>'))
    with pytest.raises(HTTPException):
        form_packet.split(raw)


def test_guide_then_grid_and_years():
    raw=package(line("작성 요령")+line("1. 전년도 자료 확정 후 작성")+
                table(("연도","예산(억원)","실적"),("2026","5","100명"),("2027","6","120명")))
    info=json.loads(local_document.open_source(raw,'{"bounds":[]}'))
    assert info["packet"]["start"]==2
    plan=local_document._run("recipient",json.dumps(dict(handle=info["handle"])))
    assert "2026년 실적" in plan["mapping"]["slots"].values()
    assert "2027년 예산(억원)" in plan["mapping"]["slots"].values()
    local_document.dispatch("release","{}")


def test_report_calls_reviewed_stages_without_sending_blank_examples(monkeypatch):
    requests=[]
    async def fake(request,provider,payload,recheck,prompt):
        requests.append(dict(instructions=prompt,input=json.dumps(payload,ensure_ascii=False)))
        return json.dumps(dict(fields=[dict(name="실적",value="91명",lines=[1]),dict(name="사업명",value="창작",lines=[5])]))
    monkeypatch.setattr(drafting.weekly_plan,"ask",fake)
    payload=dict(request="",source="참여 91명",fields=["실적","사업명"],consent=True,guide="9월 기준")
    for mode,n in [("grid",1),("report",2)]:
        requests.clear()
        result=asyncio.run(drafting.generate(drafting.validate(dict(payload,mode=mode)),None,lambda:None))
        assert len(requests)==n and len(result["fields"])==1
        assert "9월 기준" in requests[0]["input"]
    assert drafting.REPORT_DRAFT in requests[0]["instructions"]
    assert drafting.FINISH in requests[1]["instructions"]
    assert "창작" not in requests[1]["input"]
    assert "draft" in json.loads(requests[1]["input"])


@pytest.mark.parametrize("extra",[{"guide":"test@example.com"},{"mode":"unregistered"},{"guide":"가"*3001}])
def test_private_or_invalid_guide_blocked(extra):
    with pytest.raises(HTTPException):
        drafting.validate(dict(request="작성",source="",fields=["실적"],consent=True,**extra))


def test_cross_references_are_not_annex_boundaries():
    raw=package(line("사업비 신청")+line("※ 참고1 : 신청 기준")+line("□ 추진실적")+
                line("○ 사업 안내")+line("붙임 1 증빙 목록",attrs='pageBreak="1"')+
                line("※ 10줄 이내 작성"))
    isolated,info=form_packet.split(raw)
    assert (info["start"],info["stop"])==(0,4)
    assert "추진실적" in "".join(section(isolated).itertext())
    assert "10줄" not in info["guide"]


def test_bracketed_task_after_example_respects_second_heading():
    raw=package(line("작성 예시")+line("기존 답안")+line("[분야 작성] 부서별 작성 후 제출")+
                line("가. 추진배경 및 개요")+line("○ 사업 소개")+line("나. 추진내용 및 성과")+line("○ 성과"))
    isolated,info=form_packet.split(raw)
    assert info["start"]==3 and "기존 답안" not in info["guide"]
    assert "부서별" in info["guide"] and len(section(isolated))==4


def test_calendar_heading_is_visible_in_drafting_conditions_but_old_value_is_not():
    raw=package(line("1. 추진 실적 및 성과(‘25년 7월 ~ ’26년 6월)")+line("○ 500건")+
                line("2. 향후 계획(‘26년 7월 이후)")+line("○ 600건"))
    _,info=form_packet.split(raw)
    assert "6월" in info["guide"] and "이후" in info["guide"]
    assert "500건" not in info["guide"] and "600건" not in info["guide"]
