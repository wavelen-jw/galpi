"""Native row expansion, corrections and report facts on disposable forms."""
from base64 import b64decode
import json
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement

import pytest

from galpi import collection_analysis as analysis
from galpi.collection_compile import manifest
from galpi.collection_validation import compare, compare_table
from scripts.form_lab import local_document as local
from tests.galpi.test_collection import JOBS, invitation, manager, start
from tests.galpi.test_form_intake import base, guest
from tests.galpi.test_teams import browsers, site

PLAN = Path("scripts/form_lab/examples/plan.hwpx").read_bytes()
HEAD = ("항목", "인원(명) 필수", "예산(만원)")
EMPTY = ("", "", "")
ONE = ("가", "12", "36")
TWO = ("나", "0", "0")
TOTAL = ("합계", "12", "36")


def native(*body, head=HEAD, span="1", reverse=False):
    """A synthetic native grid, constructed independently for each side."""
    table = Element("tbl", rowCnt=str(len(body) + 1), colCnt=str(len(head)))
    SubElement(table, "sz")
    SubElement(table, "pos")
    for r, row in enumerate((head, *body)):
        tr = SubElement(table, "tr")
        for c, value in enumerate(row):
            tc = SubElement(tr, "tc")
            col = len(row) - 1 - c if reverse and r else c
            SubElement(tc, "cellAddr", rowAddr=str(r), colAddr=str(col))
            SubElement(tc, "cellSz")
            SubElement(tc, "cellSpan", rowSpan="1", colSpan=span if r else "1")
            p = SubElement(SubElement(tc, "subList"), "p")
            SubElement(SubElement(p, "run"), "t").text = value
    return table


def issues(received, source=None):
    return list(compare_table(native(EMPTY) if source is None else source, received, "표 1"))


@pytest.mark.parametrize("reply", [
    native(), native(ONE, TWO, span="2"), native(ONE, TWO, reverse=True),
    native(ONE, TWO, head=HEAD[::-1]), native(ONE, head=("항목", "금액", "예산(만원)")),
    native(ONE, ("가", "12")), native(ONE, TWO, head=(*HEAD, "추가 열")),
    native(*([TWO] * 301)),
])
def test_repeat_rejects_missing_rows_order_header_width_and_merge_changes(reply):
    assert issues(reply)


@pytest.mark.parametrize("source", [
    native(ONE), native(("1차", "", "")), native(EMPTY, head=("구분", "예산", "예산")),
    native(EMPTY, head=("항목", " ", "예산")), native(EMPTY, span="2"),
])
def test_only_unambiguous_blank_tables_can_change_length(source):
    assert "구조" in issues(native(ONE, TWO), source)[0]["reason"]


def test_non_text_prototype_is_not_blank():
    source = native(EMPTY)
    SubElement(source.findall("tr")[1].find("tc/subList/p/run"), "pic")
    assert "구조" in issues(native(ONE, TWO), source)[0]["reason"]


def test_each_new_row_retains_required_fields_formats_and_totals():
    assert not issues(native(ONE, TWO, TOTAL))
    assert not issues(native(ONE), native(EMPTY, EMPTY))
    bad = issues(native(ONE, ("나", "", "0")))
    assert len(bad) == 1 and "3행 2열" in bad[0]["location"] and "필수" in bad[0]["reason"]
    bad = issues(native(ONE, ("나", "한 명", "0")))
    assert any("숫자" in problem["reason"] for problem in bad)
    bad = issues(native(ONE, ("나", "0", "2천원"), TOTAL))
    assert len(bad) == 1 and "3행 3열" in bad[0]["location"] and "단위" in bad[0]["reason"]
    bad = issues(native(ONE, TWO, ("합계", "30", "90")))
    assert len(bad) == 2
    assert all("4행" in problem["location"] and "합계가 일치" in problem["reason"] for problem in bad)


def filled(kind, rows, **values):
    """Use the same native template scanner, row binding and fill as the browser."""
    values["제목"] = "[가상 X031] 독서 교실 " + kind
    source = b64decode(local.example_source(PLAN, values["제목"]))
    try:
        handle = json.dumps({"handle": local._open(source, '{"bounds":[]}')["handle"]})
        mapping = local._run("recipient", handle)["mapping"]
        table, = [t for t in local._run("template-scan", handle)["items"] if t.get("repeatTable")]
        for key in table["repeatTable"]["members"]:
            mapping["slots"].pop(key, None)
            mapping["properties"].pop(key, None)
        mapping["slots"][table["id"]] = "전체"
        mapping["properties"][table["id"]] = {"tableRows": "repeat"}
        headers = table["repeatTable"]["headers"]
        grid = [headers, ["---"] * len(headers), *rows]
        inputs = {k: values.get(k, "합성 시험") for k in mapping["slots"].values() if k != "비우기"}
        inputs["전체"] = "\n".join("| " + " | ".join(r) + " |" for r in grid)
        result = local._run("fill", json.dumps(dict(mapping=mapping, inputs=inputs, text="합성 시험")))
        return source, b64decode(result["file"])
    finally:
        local.dispatch("release", "{}")


def test_replaced_header_can_switch_to_column_records_at_the_same_table_position():
    issued = {(0, 0, (0, 1)): ("사업명", "")}
    form = native(("인원", "10명"), head=("사업명", "기초"))
    assert [pair[3:5] for pair in analysis.cells_of(form, issued)] == [("사업명", "기초"), ("인원", "10명")]
    replaced = native(("기초", "10명"), ("심화", "15명"), head=("사례명", "교육 실적"))
    assert [pair[3:5] for pair in analysis.cells_of(replaced, issued) if pair[1] == 1] == [
        ("교육 실적", "10명"), ("교육 실적", "15명")
    ]


def test_native_repeated_budget_and_horizontal_fields_do_not_mix():
    source, result = filled("예산 검토", [
        ("안내 책자", "100부", "1만 원", "100만 원"),
        ("안내 지도", "50부", "2만 원", "100만 원"),
        ("합계", "150부", "", "200만원"),
    ], 사업명="독서 교실", 총예산="300만 원", 집행액="100만 원", 소요액="200만 원")
    assert not list(compare(source, result))
    report = analysis.analyze(result, dict(analysis.fields(source)))
    assert not report["audit"]["problems"]
    assert report["amounts"] == [
        ("총예산", "300", "만원"), ("집행액", "100", "만원"), ("소요액", "200", "만원"),
        ("수량", "100", "부"), ("수량", "50", "부"), ("금액", "100", "만원"), ("금액", "100", "만원"),
    ]


def test_replaced_template_submission_recheck_and_corrected_report(manager, browsers):
    job = start(manager, names=["가상시"]).json()
    key = job["id"]
    client, auth = browsers(), invitation(job["targets"][0])
    first = ("교육", "시범 운영", "2회")
    second = ("견학", "현장 방문", "1회")
    source, result = filled("추진 현황", [first, second])
    assert manager.post(base + key + "/replace", headers={"X-Edition": "1"}, content=source).is_success
    store = manager.web.work.state.store

    def submit(body):
        received = client.post(guest + "receive", json=auth).json()
        assert b64decode(received["file"]) == source
        sent = client.post(guest + "submit", data={"link": json.dumps(dict(auth, version=received["version"]))},
                           files={"file": ("제출.hwpx", body)}).json()
        assert not sent["review"]
        target = manager.get(JOBS + "/" + key).json()["targets"][0]
        assert sent["id"] == target["applied"]
        sid = next(h["source"] for h in target["history"] if h["id"] == target["applied"])
        assert manager.post(base + key + "/recheck", json=dict(sources=[sid])).json() == {sid: []}
        with store.db() as db:
            items = manifest(db, key)
        record, = analysis.collect(store, key, items)
        assert ["추진과제", "교육"] in record["entries"]
        return record["amounts"]

    assert submit(result) == [("실적", "2", "회"), ("실적", "1", "회")]
    _, corrected = filled("추진 현황", [first, ("토론", "의견 교환", "3회"), ("합계", "", "5회")])
    assert submit(corrected) == [("실적", "2", "회"), ("실적", "3", "회")]
