"""Exercise the same frozen, question-specific projection on agency APIs and MCP."""
import json

import httpx
import pytest

from galpi.core.context import BOUNDARY
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import browsers
from tests.galpi.test_connector_admin import FIRST, operator, post
from tests.galpi.test_connector_aggregate import enable
from tests.galpi.test_connector_statistics_config import config
from tests.galpi.test_connector_use import user
from tests.galpi.test_website import LUNA, _thread, site


@pytest.mark.parametrize("mcp", [False, True], ids=["openapi", "mcp"])
def test_monthly_agency_measures_across_pages_and_questions(operator, site, mcp):
    c = operator
    data = config(mcp)
    data.update(name="월간 민원 통계", auth="bearer")
    op = data["operations"]["search"]
    op["inputs"][1]["default"] = 8
    op["inputs"].append({"name":"area", "label":"권역", "type":"string", "required":False,
                         "in":"argument" if mcp else "query"})
    op["fields"].update(list="report.entries", body="measure.count", version="@.meta.edition")
    op["statistics"].update(period="month", value="measure.count", indicator="measure.name", pages="meta.pages")
    observations = [
        dict(office=dict(name=office), month=f"2025-{i:02}", measure=dict(name=metric, count=number),
             note="unmapped-raw-column")
        for office, metric, values in (
            ("가람시청", "민원접수", [100, 120, 150, 180]),
            ("나래시청", "민원접수", [821, 836, 855, 871]),
            ("가람시청", "민원처리", [20, 30, 40, 80]),
            ("나래시청", "민원처리", [60, 80, 90, 120]),
        )
        for i,number in enumerate(values, 1)
    ]
    # Separate the middle months across pages for every agency and measure.
    observations.sort(key=lambda row: row["month"])
    calls = []

    def remote(request):
        assert request.headers["Authorization"] == "Bearer " + FIRST
        if mcp:
            rpc = json.loads(request.content)
            if rpc["method"] == "initialize":
                return httpx.Response(200, json=dict(id=1, result=dict(protocolVersion="2025-03-26")))
            if rpc["method"] == "notifications/initialized":
                return httpx.Response(202)
            assert rpc["method"] == "tools/call" and rpc["params"]["name"] == "lookup"
            args = rpc["params"]["arguments"]
        else:
            assert request.method == "GET"
            args = dict(request.url.params)
        page = int(args.get("pageNo", 1))
        calls.append((page, args.get("area"), int(args["limit"])))
        result = dict(meta=dict(total=16, pages=2, agency="시험도청", edition="2025-05"),
                      report=dict(entries=observations[8*(page-1):8*page]))
        if mcp:
            result = dict(id=2, result=dict(structuredContent=result))
        return httpx.Response(200, json=result)

    c.web.connectors.transport = lambda url: httpx.MockTransport(remote)
    item = enable(c, data, FIRST)
    calls.clear()
    record, = user(c, "aggregate", item, group="series", values={"area":"서부"})["records"]
    assert calls == [(1,"서부",8), (2,"서부",8)]
    assert record["statistics"]["count"] == 16 and "rows" not in record["statistics"]
    assert "2025-02=120" not in record["body"]
    c.web.connectors.transport = lambda url: pytest.fail("frozen data should not be fetched again")
    token = record["token"]

    def ask(question):
        params = dict(tokens=[token], question=question)
        assert not user(c, "list", model="solar", **params)["previews"]
        preview = user(c, "list", **params)["previews"][token]
        assert "권역=서부" in preview and "시험도청" in preview and "단위 건" in preview
        model = site.models[0]
        model.replies = ["민원 통계 비교 [S1]"]
        tid = say(c, _thread(c), "luna", question, connectors=[token])
        contents = [r for i in model.inputs[-1] if i.get("role") == "user"
                    for p in i["content"] if p["text"].startswith(BOUNDARY)
                    for r in json.loads(p["text"][len(BOUNDARY):]) if "body" in r and r.get("ref")]
        sent, = contents
        assert "statistics" not in sent
        url = LUNA+"/turns/"+tid+"/references/"+sent["ref"][1:]
        ref = c.get(url).json()
        assert preview == sent["body"] == ref["excerpt"]
        assert "unmapped-raw-column" not in str(ref) and FIRST not in str(ref)
        rows = ref["statistics"]["rows"]
        assert len(rows) == 16
        assert ["시험도청","민원접수","가람시청","2025-02","120","건","1"] in rows
        assert ["시험도청","민원접수","가람시청","2025-03","150","건","2"] in rows
        assert ["시험도청","민원처리","나래시청","2025-04","120","건","2"] in rows
        return preview, url

    first, url = ask("가람시청의 2025-02~2025-03 민원접수 증감과 증감률은?")
    assert "가람시청 | 2025-02=120 | 2025-03=150 | 30 | 25" in first
    assert all(term not in first for term in ("나래시청", "민원처리", "2025-01", "2025-04"))
    monthly, _ = ask("가람시청의 2025년 2월과 3월 민원 접수 증감과 증감률은?")
    assert monthly == first
    second, another = ask("2025-01과 2025-04 민원처리 합계 및 평균을 비교해 주세요.")
    assert "2025-01 | 2 | 0 | 80 | 40" in second
    assert "2025-04 | 2 | 0 | 200 | 100" in second
    assert "민원접수" not in second and "2025-02" not in second and "2025-03" not in second
    whole_range, _ = ask("민원 처리 증감률을 비교해 주세요.")
    assert "민원접수" not in whole_range and "평균" not in whole_range
    assert "가람시청 | 2025-01=20 | 2025-04=80 | 60 | 300" in whole_range
    assert "나래시청 | 2025-01=60 | 2025-04=120 | 60 | 100" in whole_range
    assert c.get(url).json()["excerpt"] == first
    post(c, "pause", item)
    assert c.get(url).status_code == c.get(another).status_code == 404
