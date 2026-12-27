"""Question-specific calculations on frozen observations and scoped previews."""
import json
from types import SimpleNamespace

import httpx
import pytest

from galpi.backend.request_models import restricted_input
from galpi.connector_projection import project
from galpi.connector_statistics import summarize
from galpi.core.context import BOUNDARY
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_connector_admin import operator, post
from tests.galpi.test_connector_aggregate import YEARS, bank, batch
from tests.galpi.test_connector_use import user
from tests.galpi.test_website import LUNA, _thread, site


def example(group="series", bank=False):
    observations = {
        "IRL Ireland" if bank else "서부센터": [10, 20, 40, 30],
        "CAN Canada" if bank else "동부센터": [100, 140, 159, 160],
        "JPN Japan" if bank else "중앙센터": [1, 0, 2, None],
        "DEU Germany" if bank else "북부센터": [8, 8, 7, 8],
    }
    rows = [dict(subject=s, period=str(2010+i), value=v, page=1, unit="명", source="공공통계",
                 indicator="등록자") for s, values in observations.items() for i,v in enumerate(values)]
    rec = summarize(rows, group, pages=1, conditions="범위 A")
    if bank:
        rec["statistics"]["country_codes"] = True
    return rec


def test_recompute_from_raw_rows_for_unseen_interval_without_mutation():
    record = example()
    before = json.dumps(record)
    body = project(record,"서부센터와 동부센터의 2011~2012년 증감률을 각각 계산")
    assert "서부센터 | 2011=20 | 2012=40 | 20 | 100" in body
    assert "동부센터 | 2011=140 | 2012=159 | 19 | 13.57" in body
    assert "중앙센터" not in body and "북부센터" not in body and "2010" not in body
    assert "범위 A" in body and "공공통계" in body
    assert "서부센터 | 2010=10 | 2012=40 | 30 | 300" in project(record,"서부센터의 2010~2012년 증가율은?")
    assert json.dumps(record) == before


def test_rank_and_peak_use_full_population_and_intervening_points():
    record = example(bank=True)
    body = project(record,"2010~2013년 아일랜드의 정점과 증감률. 전체 중 증가 인원이 가장 큰 곳과 증가율이 높은 곳은?")
    assert "CAN Canada" in body and "IRL Ireland" in body and "DEU Germany" not in body
    assert "2012=40" in body and "-10" in body
    assert "증감 유효 3개" in body and "증감률(%) 유효 3개" in body
    assert "JPN Japan" not in body
    assert "JPN Japan" in project(record,"일본의 2011~2012년 증감률")
    assert "선택한 통계에 없는 대상" in project(record,"한국의 2011~2012년 증가율은?")


def test_requested_endpoint_missing_is_not_replaced_or_imputed():
    record = example()
    assert "2011=0 | 2012=2 | 2 | —" in project(record,"중앙센터 2011년과 2012년 증감률")
    assert "2013=— | — | —" in project(record,"중앙센터 2010년~2013년 증감")
    assert "자료에 없는 시점 2008" in project(record,"중앙센터 2008~2012년")


def test_yearly_population_totals_use_selected_subjects_and_all_intermediate_changes():
    record = example("period")
    body = project(record,"서부센터와 동부센터의 2010년과 2013년 합계 및 평균과 추세는?")
    assert "2010 | 2 | 0 | 110 | 55" in body and "2013 | 2 | 0 | 190 | 95" in body
    assert "합계 증감(2010→2013) 80" in body and "상승 2회, 하락 1회" in body
    assert "2011 |" not in body and "2012 |" not in body and "최저" not in body
    assert "2011 |" in project(record,"2010년에서 2013년까지 연도별 합계")


def test_single_point_excludes_other_measures_and_unknown_requests_keep_context():
    record = example()
    assert "서부센터 | 40" in project(record,"서부센터의 2012년 등록자는?")
    for q in ("","전체 집계표", "자료 해설", "서부센터를 제외한 나머지의 평균", "장문"*7000):
        assert project(record,q) == record["body"]
    record["statistics"].pop("group")
    assert project(record,"서부센터의 2012년 등록자는?") == record["body"]


@pytest.mark.parametrize("text,expected", [
    ("첨부한 기관 통계만 이용해주세요.",True), ("첨부한 실적 집계만 근거로 계산", True),
    ("첨부한 기관 통계만 이용하지 말고 지난 자료도 찾아봐", False),
    ("첨부한 실적 집계만이 아니라 지난 자료도 활용",False),
])
def test_explicit_multiword_scope_only_for_this_request(text,expected):
    assert restricted_input(SimpleNamespace(text=text,connectors=["1"*32])) is expected
    assert not restricted_input(SimpleNamespace(text=text,connectors=[]))


def test_scoped_preview_matches_model_and_citation_without_network_or_replay(operator, browsers, site):
    c = operator
    other = browsers()
    register(other, SECOND)
    item = bank(c)
    c.web.connectors.transport = lambda url: httpx.MockTransport(
        lambda req: httpx.Response(200,json=batch(int(req.url.params["page"]))))
    result, = user(c,"aggregate",item,values=YEARS)["records"]
    token = result["token"]
    c.web.connectors.transport = lambda url: pytest.fail("should use frozen observations")
    q = "첨부한 세계 통계만 이용해서 한국 2021~2022년 증가율 계산"
    params = dict(question=q,tokens=[token])
    assert "previews" not in user(c,"list",tokens=[token])
    assert not user(other,"list",**params)["previews"]
    assert not user(c,"list",model="solar",**params)["previews"]
    view = user(c,"list",**params)["previews"][token]
    assert "2021=141 | 2022=200 | 59 | 41.84" in view and "JPN" not in view
    assert "141" not in result["body"]
    model = site.models[0]
    old, menus = model.stream, []

    async def record(inputs,tools,final,cap):
        menus.append([t.get("name",t["type"]) for t in tools])
        async for event in old(inputs,tools,final,cap):
            yield event

    model.stream = record
    model.replies = ["인용 [S1]"]
    tid = say(c,_thread(c),"luna",q,connectors=[token],writing_mode="auto")
    url = LUNA+"/turns/"+tid+"/references/1"
    ref = c.get(url).json()
    assert ref["excerpt"] == view
    assert len(ref["statistics"]["rows"]) == 6 and len(ref["statistics"]["tables"][0]["rows"]) == 2
    records = [r for i in model.inputs[-1] if i.get("role")=="user"
               for part in i["content"] if part["text"].startswith(BOUNDARY)
               for r in json.loads(part["text"][len(BOUNDARY):]) if "body" in r]
    assert records[0]["body"] == view and "statistics" not in records[0] and "url" not in records[0]
    assert "writing_method" in menus[-1] and "web_search" not in menus[-1]
    say(c,_thread(c),"luna","일본 2022년 값은?",connector=token)
    assert "web_search" not in menus[-1] and "JPN" in str(model.inputs[-1])
    say(c,_thread(c),"luna","일본 통계와 인터넷 검색 결과를 함께 검토",connector=token)
    assert "web_search" in menus[-1]
    say(c,_thread(c),"luna","다른 질문")
    assert "web_search" in menus[-1]
    post(c,"pause",item)
    assert not user(c,"list",**params)["previews"] and c.get(url).status_code==404
