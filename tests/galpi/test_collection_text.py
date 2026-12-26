"""Full-text facts for HWPX collection reports. All data here is synthetic."""

from io import BytesIO
import json
from zipfile import ZipFile

from galpi import collection_analysis as facts
from galpi.collection_compile import manifest
from galpi.collection_text import MASK
from tests.galpi.test_collection_review import browsers, form, manager, project, site


def test_all_items_long_label_long_cell_and_short_text_after_table():
    label = "현장 검토 " * 30 + "항목"
    decision = "민원 응대 절차를 기관별로 확인했습니다. " * 500 + "최종 결정은 보류"
    rows = [(label, decision)] + [(f"검토 {i}", f"담당 지자체별 안내 {i}") for i in range(2, 13)]
    rows.extend([("추가 의견", "적용 대상에서 제외"), ("처리 건수", "52건")])
    raw = form(rows=rows, extra="<p><run><t>철회</t></run></p>")
    result = facts.analyze(raw)
    body = result["body"]
    assert [label, decision] in result["entries"]
    assert ["추가 의견", "적용 대상에서 제외"] in result["entries"]
    assert result["amounts"] == [("처리 건수", "52", "건")]
    for row, pair in enumerate(rows, 1):
        for col, text in enumerate(pair, 1):
            assert f"[표 1 행 {row} 열 {col}] {text}" in body
    assert body[-1] == "철회"


def test_caption_nested_merged_cell_multiple_runs_and_sections_in_spine_order():
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        z.writestr(
            "Contents/content.hpf",
            """<package><manifest>
          <item id="a" href="section3.xml"/><item id="b" href="Contents/section0.xml"/>
          </manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>""",
        )
        z.writestr(
            "Contents/section3.xml",
            """<sec><p><run>
          <t>첫</t></run><run><t>문단</t><tbl>
          <caption><subList><p><run><t>실적 설명</t></run></p></subList></caption>
          <tr><tc><cellAddr rowAddr="0" colAddr="0"/><cellSpan colSpan="2"/>
          <subList><p><run><t>시작</t>
          <tbl><tr><tc><subList><p><run><t>내부</t></run></p><p><run><t>결정</t></run></p>
          </subList></tc></tr></tbl><t>끝</t></run></p></subList></tc>
          <tc><cellAddr rowAddr="0" colAddr="2"/><subList><p/></subList></tc></tr></tbl>
          <t>뒤 문장</t><fieldBegin type="MEMO"><parameters><t>비공개</t></parameters>
          <subList><p><run><t>메모</t></run></p></subList></fieldBegin></run></p></sec>""",
        )
        z.writestr("Contents/section0.xml", "<sec><p><run><t>다음<lineBreak/>구역</t></run></p></sec>")
        z.writestr("Contents/section10.xml", "<sec><p><run><t>마지막</t></run></p></sec>")
    assert facts.analyze(raw.getvalue())["body"] == [
        "첫문단",
        "[표 1 시작]",
        "[표 1 설명] 실적 설명",
        "[표 1 행 1 열 1] 시작",
        "[표 1 행 1 열 1] [표 2 시작]",
        "[표 2 행 1 열 1] 내부",
        "[표 2 행 1 열 1] 결정",
        "[표 2 끝]",
        "[표 1 행 1 열 1] 끝",
        "[표 1 행 1 열 3]",
        "[표 1 끝]",
        "뒤 문장",
        "다음\n구역",
        "마지막",
    ]


def test_contacts_excluded_without_discarding_surrounding_evidence():
    rows = [
        ("담당자 (필수)", "가상인"),
        ("기관명", "가람시"),
        ("전화 상담 개선", "문의는 010-0000-5566 또는 office@example.org 접수 후 점검"),
        ("주민 편의", "추가 방문 면제"),
    ]
    extra = "<p><run><t>담당자: 시험인, 후속 조치: 대면 접수 유지</t></run></p>"
    body = "\n".join(facts.analyze(form(rows=rows, extra=extra))["body"])
    assert body.count(MASK) == 5
    assert all(s not in body for s in ("가상인", "시험인", "가람시", "@", "5566"))
    assert all(s in body for s in ("추가 방문 면제", "접수 후 점검", "대면 접수 유지", "전화 상담 개선"))
    columns = [("사례명", "성명", "결정"), ("가", "홍모씨", "유지"), ("나", "김모씨", "취소")]
    body = "\n".join(facts.analyze(form(rows=columns))["body"])
    assert "모씨" not in body and "유지" in body and "취소" in body
    extra = "<p><run><t>담당자 성명(필수): 시험인. 재심의 결과는 시행 보류</t></run></p>"
    body = "\n".join(facts.analyze(form(extra=extra))["body"])
    assert "시험인" not in body and "재심의 결과는 시행 보류" in body


def test_upgrades_legacy_extracts_once_and_reuses_full_body(manager, project, monkeypatch):
    _, job, target, deliver = project
    body = "실적 " * 100 + "집계 유보"
    deliver(form("교육 20명", optional=body), 1)
    store = manager.web.work.state.store
    with store.db() as db:
        db.execute("BEGIN IMMEDIATE")
        items = manifest(db, job)
        item = items[0]
        db.execute(
            "INSERT INTO collection_report_facts(job,target,applied,hash,facts) VALUES(?,?,?,?,?)",
            (job, target, item["applied"], item["hash"], json.dumps({"entries": [["비고", "실적"]]})),
        )
    result = facts.collect(store, job, items)
    assert body in "\n".join(result[0]["body"])

    def reread(*args):
        raise AssertionError("unchanged source read again")

    monkeypatch.setattr(facts, "original", reread)
    assert facts.collect(store, job, items)[0]["body"] == result[0]["body"]
