"""Synthetic multi-page portal downloads. No requests leave the test process."""
import csv
from io import StringIO

import httpx
import pytest

from galpi import connector_portal_standard as export


def metadata():
    return dict(totalCount=3, columList=[dict(columCode="AREA", columNm="지역"),
                                          dict(columCode="VALUE", columNm="면수")],
                tableVO=dict(publicDataPk="123", svcTableNm="tn_pubr_parking_svc",
                             colNmList=["AREA", "VALUE"]))


def pages():
    return [[{"AREA": '새봄, "가람"', "VALUE":"10"}, {"AREA": "나래\n새롬", "VALUE":None}],
            [{"AREA":"누리", "VALUE":"11"}]]


def simulate(monkeypatch, calls, *, info=None, rows=None, last=None, check=lambda: None):
    monkeypatch.setattr(export, "PAGE", 2)
    first = metadata() if info is None else info

    def respond(request):
        assert request.method == "GET"
        assert not ({"cookie", "authorization"} & request.headers.keys())
        endpoint = str(request.url.copy_with(query=None))
        args = request.url.params
        calls.append(endpoint)
        if endpoint == export.COLUMNS:
            assert dict(args) == {"pk":"123", "ext":"CSV"}
            return httpx.Response(200, json=last if last is not None and len(calls) > 1 else first)
        assert endpoint == export.DATA and args["publicDataPk"] == "123"
        assert args.get_list("colNmList") == ["AREA", "VALUE"]
        assert args["svcTableNm"] == "tn_pubr_parking_svc" and args["perPage"] == "2"
        page = (rows or pages())[int(args["page"])-1]
        return page if isinstance(page, httpx.Response) else httpx.Response(200, json=page)

    return export.download("123", lambda endpoint: httpx.MockTransport(respond), check)


def test_whole_csv_preserves_quoted_values_and_final_partial_page(monkeypatch):
    calls = []
    raw, ext = simulate(monkeypatch, calls)
    assert calls == [export.COLUMNS, export.DATA, export.DATA, export.COLUMNS]
    assert ext == "csv"
    assert list(csv.reader(StringIO(raw.decode()))) == [
        ["지역", "면수"], ['새봄, "가람"', "10"], ["나래\n새롬", ""], ["누리", "11"]]


@pytest.mark.parametrize("failure", [
    "number", "table", "column", "duplicate", "count", "short", "missing", "extra", "wrong_type",
    "partial", "redirect", "duplicate_keys", "stale", "repeat", "oversize", "encoded", "truncated",
])
def test_never_analyze_incomplete_or_untrusted_data(monkeypatch, failure):
    calls = []
    info, rows, last = metadata(), pages(), metadata()
    if failure == "number":
        info["tableVO"]["publicDataPk"] = "234"
    elif failure == "table":
        info["tableVO"]["svcTableNm"] = "https://unwanted.invalid/"
    elif failure == "column":
        info["tableVO"]["colNmList"] = ["AREA", "x&query="]
    elif failure == "duplicate":
        info["columList"][1]["columCode"] = "AREA"
    elif failure == "count":
        info["totalCount"] = 400_001
    elif failure == "short":
        rows[1] = []
    elif failure == "missing":
        rows[1][0].pop("AREA")
    elif failure == "extra":
        rows[1][0]["FIELD"] = "미승인"
    elif failure == "wrong_type":
        rows[1][0]["AREA"] = {}
    elif failure == "partial":
        rows[1] = httpx.Response(206, json=rows[1])
    elif failure == "redirect":
        rows[1] = httpx.Response(302, headers={"Location":"https://unwanted.invalid"})
    elif failure == "duplicate_keys":
        rows[1] = httpx.Response(200, content=b'[{"AREA":"x","VALUE":"2","VALUE":"1"}]')
    elif failure == "stale":
        last["totalCount"] = 5
    elif failure == "repeat":
        info["totalCount"] = last["totalCount"] = 4
        rows[1] = rows[0]
    elif failure == "oversize":
        monkeypatch.setattr(export, "MAX_BYTES", 30)
    elif failure == "encoded":
        rows[1] = httpx.Response(200, json=rows[1], headers={"Content-Encoding":"unknown"})
    elif failure == "truncated":
        rows[1] = httpx.Response(200, json=rows[1], headers={"Content-Length":"999"})
    with pytest.raises(ValueError):
        simulate(monkeypatch, calls, info=info, rows=rows, last=last)
    if failure in {"number","table","column","duplicate","count"}:
        assert calls == [export.COLUMNS]


def test_revocation_prevents_next_page(monkeypatch):
    calls = []

    def check():
        if len(calls) == 2:
            raise PermissionError

    with pytest.raises(PermissionError):
        simulate(monkeypatch, calls, check=check)
    assert calls == [export.COLUMNS, export.DATA]
