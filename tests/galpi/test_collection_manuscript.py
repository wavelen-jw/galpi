"""Evidence checks at the boundary between policy formatting and HWPX generation."""

import pytest

from galpi.collection_insight import InvalidManuscript, describe, manuscript, resolve


TEXT = """## 교육 운영 현황
### 조사 개요
○ 교육 이수 인원을 확인
### 제출 현황
○ {기준} {현황}, 기한 {기한}
### 주요 결과
○ 이수 인원은 {M1}
### 향후 조치
○ 이수 명단에서 중복 여부 확인"""
SLOTS = dict(기한="내일", 기준="오늘 기준", 현황="일부 반영", M1="1,035명",
             A1="서해군", A1_1="12명", C1_1="응급처치", A2="서진시", A2_1="23명")


def test_retain_paragraph_identity_across_harmless_format_changes():
    draft = """# **교육 운영 현황**
    □ 1. 조사개요
    - 교육 이수 인원을 확인
    ## 취합 현황
    • { 기준 } {현황}, 기한 {기한}
    ### **주요 성과**
    ◯ [examples] 이수 인원은 1035 명
    ④ 후속 조치
    이수 명단에서 중복 여부 확인"""
    prior = {"lines": {"examples": {"section": "주요 결과"}}, "protected": ["examples"]}
    title, rows = manuscript(draft, SLOTS, prior)
    expected_title, expected = manuscript(TEXT.replace("○ 이수 인원은", "○ [examples] 이수 인원은"), SLOTS, prior)
    assert (title, rows) == (expected_title, expected)
    assert rows[2]["link"] == "examples" and rows[2]["refs"] == ["M1"]


@pytest.mark.parametrize("literal", ["1,035명", "1035.00 명", "{ M1 }명"])
def test_exact_total_keeps_binding_for_future_corrections(literal):
    row = manuscript(TEXT.replace("{M1}", literal + "으로 집계"), SLOTS)[1][2]
    assert row["auto"] == "이수 인원은 1,035명으로 집계"
    assert resolve(row["raw"], dict(SLOTS, M1="1,040명")) == "이수 인원은 1,040명으로 집계"


def test_short_submission_heading_preserves_status_but_not_deadline_as_a_result():
    source = TEXT.replace("### 제출 현황", "### 제출").replace(
        "○ {기준} {현황}, 기한 {기한}", "○ **(현황)** [status] {기준} · {현황} · 제출 기한 {기한}"
    )
    _, rows = manuscript(source, SLOTS)
    assert rows[1]["section"] == "제출 현황" and rows[1]["id"] == "status"
    assert rows[1]["auto"].endswith("제출 기한 내일")
    with pytest.raises(InvalidManuscript) as exc:
        manuscript(source.replace("○ 이수 명단", "○ {기한}까지 이수 명단"), SLOTS)
    assert exc.value.code == "deadline"


def test_verbatim_decision_preserves_punctuation_and_particle():
    assert resolve("『{Q1_1}』을", {"Q1_1": "확인한다."}) == "『확인한다.』를"
    assert resolve("{Q1_1}를", {"Q1_1": "먼저 시험한다."}) == "“먼저 시험한다.”를"


def test_only_independent_supplements_can_be_left_out_after_overflow():
    from galpi.collection_report import manuscripts, overlay

    draft = TEXT.replace("○ 이수 인원은 {M1}", (
        "○ (부연) 이수 인원은 {M1}\n"
        "○ (부연) 별도 시범 교육 운영\n"
        "○ [!analysis2] (부연) 지원 대상에서 제외"
    ))
    previous = {"lines": {"analysis2": {"section": "주요 결과"}}}
    title, rows = manuscript(draft, SLOTS, previous)
    assert rows[2]["auto"] == "이수 인원은 1,035명" and not rows[2].get("supplement")
    assert rows[3]["supplement"] and rows[4]["invalidated"]
    full, short = [text for text, _ in manuscripts(title, overlay(rows, {}))]
    assert "(부연)" not in full and "별도 시범 교육" in full and "별도 시범 교육" not in short
    assert "이수 인원은 1,035명" in short and "지원 대상에서 제외" in short
    edited = overlay(rows, {})
    edited[3].update(edited=True, text="확정한 추가 문장")
    assert all("확정한 추가 문장" in text for text, _ in manuscripts(title, edited))


def test_edited_response_count_tracks_the_answer_when_group_order_changes():
    from galpi.collection_revision import conflict

    slots = dict(SLOTS, G1="5곳", G2="3곳", G3="2곳")

    def findings(left, right):
        data = dict(agencies={}, instruction="", responses={
            "G1": dict(field="단계", answers={"G2": left, "G3": right}),
        })
        text = TEXT.replace("{M1}", "{M1}, " + left + " {G2}, " + right + " {G3}")
        return describe(text, slots, data, {}, [], None, "", {"sha256": "proof"})[1][2]

    old = findings("시범", "정식")
    current = findings("정식", "시범")
    current.update(link="analysis", claim=old["claim"])
    edit = dict(base=old["auto"], subjects=old["subjects"], claim=old["claim"], evidence=old["evidence"])
    assert conflict(dict(edit, text="시범 3곳 우선 지원"), current)
    assert not conflict(dict(edit, text="시범 기관 우선 지원"), current)


def test_unspaced_counter_and_different_scale():
    row = manuscript(TEXT.replace("{M1}", "총1035명임"), SLOTS)[1][2]
    assert row["refs"] == ["M1"]
    with pytest.raises(InvalidManuscript) as error:
        resolve("{M1}억원임", {"M1": "1,035원"})
    assert error.value.code == "unit"


def test_current_figure_cannot_be_reused_as_the_amount_of_change():
    data = dict(agencies={"A1": {}}, instruction="", stage={"currentTotals": ["A1_1", "M1"]})

    def check(clause):
        text = TEXT.replace("이수 인원은 {M1}", "전체 {M1}, {A1}은 " + clause)
        return describe(text, SLOTS, data, {}, [], None, "", {"sha256": "proof"})[1][2]["auto"]

    assert "12명으로 증가" in check("누락분을 반영해 {A1_1}으로 증가")
    for clause in ("누락분 {A1_1} 추가와 조치 변경", "{A1_1}명 추가", "{A1_1}만큼 감소", "{M1} 증가"):
        with pytest.raises(InvalidManuscript) as exc:
            check(clause)
        assert exc.value.code == "change_amount"


@pytest.mark.parametrize("raw", [
    "1036명", "-1035명", "−1035명", "10,35명", "1035명%", "1035명/1035명",
    "1035건", "1035", "서해군 1035명", "{A1} 1035명", "12명",
])
def test_never_repair_unverified_figures(raw):
    with pytest.raises(InvalidManuscript) as error:
        manuscript(TEXT.replace("{M1}", raw), SLOTS)
    assert error.value.code == "number"


def test_reject_equal_totals_or_partial_coverage():
    text = TEXT.replace("{M1}", "1035명")
    with pytest.raises(InvalidManuscript) as error:
        manuscript(text, dict(SLOTS, M2="1,035명"))
    assert error.value.code == "ambiguous_number"
    with pytest.raises(InvalidManuscript) as error:
        manuscript(text, dict(SLOTS, M1="1,035명(일부 기관)"))
    assert error.value.code == "number"


def test_agency_pairing_even_with_an_intervening_aggregate():
    draft = TEXT.replace("{M1}", "{M1}, 최소 {A1_1}({A1}), 최대 {A2_1}({A2})")
    assert manuscript(draft, SLOTS)[1][2]["auto"].endswith("최소 12명(서해군), 최대 23명(서진시)")
    with pytest.raises(InvalidManuscript) as error:
        manuscript(draft.replace("{A1}", "{A2}"), SLOTS)
    assert error.value.code == "owner"


@pytest.mark.parametrize(("raw", "code", "category"), [
    ("{M1}시간", "unit", "number"),
    ("{M1} {A9}", "agency", "agency"),
    ("{M1} {A2} {C1_1}", "owner", "agency"),
    ("{M1} {Q1_1}", "reference", "evidence"),
    ("{M1} {기한}", "deadline", "evidence"),
    ("{M1} http://example.org", "paragraph", "format"),
])
def test_diagnostics_preserve_location_without_echoing_text(raw, code, category):
    draft = TEXT.replace("{M1}", "내부전용 " + raw)
    with pytest.raises(InvalidManuscript) as error:
        describe(draft, SLOTS, {}, {}, [], None, "", {})
    exc = error.value
    assert (exc.code, exc.category) == (code, category)
    assert "주요 결과 1문단" in exc.reason
    assert all(word not in str(exc) for word in ("내부전용", raw, "서진시", "1,035명"))


@pytest.mark.parametrize(("missing", "code"), [
    ("○ 이수 명단에서 중복 여부 확인", "missing_section"),
    ("{현황}", "missing_status"),
    ("{M1}", "missing_total"),
])
def test_missing_evidence_still_blocks_publication(missing, code):
    with pytest.raises(InvalidManuscript) as error:
        manuscript(TEXT.replace(missing, ""), SLOTS)
    assert error.value.code == code


@pytest.mark.parametrize("marker", ["**(직전 확정본 대비)** **{변동요약}**", "(변동) {변동요약}.", "{비교표}"])
def test_lead_and_issue_headings_need_no_empty_sections(marker):
    text = f"""## 교육 현황
○ 이수 인원은 {{M1}}
○ [+] {marker}
### 현장 운영 조건
○ [examples] {{G1}} 기관은 실습 병행
### 제출 현황
○ {{기준}} {{현황}} {{기한}}"""
    previous = {"lines": {"examples": {"section": "주요 결과"}}, "protected": ["examples"]}
    _, rows = manuscript(text, dict(SLOTS, G1="2곳"), previous)
    assert [r["section"] for r in rows] == ["주요 결과", "현장 운영 조건", "제출 현황"]
    assert rows[0]["presentation"] == ("{비교표}" if "비교표" in marker else "{변동요약}")
    assert rows[1]["link"] == "examples" and rows[1]["auto"] == "2곳은 실습 병행"
    with pytest.raises(InvalidManuscript):
        manuscript(text.replace(marker, marker + " 105명 증가"), SLOTS, previous)


def test_only_bind_the_verified_calendar_and_status():
    slots = dict(SLOTS, 기간="2026년 4분기", 대상="51곳", 현황="전체 51곳 중 50곳 반영(98.0%)",
                 기한="2026. 12. 31.", 기준="2026. 12. 27. 12:00 기준")
    text = TEXT.replace("교육 운영", "2026년 4분기 교육 운영").replace("교육 이수", "2026년 4분기 51곳의 교육 이수")
    text = text.replace("{기준} {현황}, 기한 {기한}", "{기준} {현황}, 기한 {기한}".format(**slots))
    title, rows = manuscript(text, slots)
    assert title.startswith("2026년 4분기")
    with_token = text.replace("2026년 4분기", "{기간}", 1)
    assert manuscript(with_token, slots) == (title, rows)
    suffix = with_token.replace("{기간} 교육 운영 현황", "교육 운영 현황 {기간}")
    assert manuscript(suffix, slots) == ("교육 운영 현황 2026년 4분기", rows)
    for extra in ("{기간}", "2026년 4분기", "2026년 3분기", "9명"):
        with pytest.raises(InvalidManuscript):
            manuscript(suffix.replace("현황 {기간}", "현황 {기간} " + extra), slots)
    with pytest.raises(InvalidManuscript):
        manuscript(with_token, SLOTS)
    lead = text.replace("이수 인원은", "2026년 4분기 이수 인원은")
    assert manuscript(lead, slots)[1][2]["refs"] == ["기간", "M1"]
    with pytest.raises(InvalidManuscript):
        manuscript(text.replace("이수 인원은", "2026년 3분기 이수 인원은"), slots)
    assert rows[0]["refs"] == ["기간", "대상"]
    assert rows[1]["refs"] == ["기준", "현황", "기한"]
    for wrong in ("2026년 3분기", "2025년 4분기", "12026년 4분기"):
        with pytest.raises(InvalidManuscript):
            manuscript(text.replace("2026년 4분기", wrong), slots)
    for wrong in ("50곳의", "151곳의"):
        with pytest.raises(InvalidManuscript):
            manuscript(text.replace("51곳의", wrong), slots)
    with pytest.raises(InvalidManuscript):
        manuscript(text.replace("98.0%", "100.0%"), slots)


def test_drop_only_exactly_repeated_subheads_before_typesetting():
    revised = TEXT.replace("{기준}", "(제출 현황) {기준}").replace("이수 인원은", "(이수 인원) 이수 인원 합계는")
    _, rows = manuscript(revised, SLOTS)
    assert rows[1]["auto"].startswith("오늘 기준")
    assert rows[2]["auto"] == "이수 인원 합계는 1,035명"
    _, rows = manuscript(revised.replace("(이수 인원)", "(시범 운영)"), SLOTS)
    assert rows[2]["auto"].startswith("(시범 운영)")


def test_verbatim_gloss_and_quote_print_once_without_removing_qualifications():
    slots = {"Q2_1": "협의 후 변경 가능.", "A2": "가상군"}
    assert resolve("{A2}은 협의 후 변경 가능 {Q2_1}", slots) == "가상군은 협의 후 변경 가능."
    assert resolve("{A2}은 {Q2_1} 협의 후 변경 가능.", slots) == "가상군은 협의 후 변경 가능."
    assert resolve("재협의 후 변경 가능 {Q2_1}", slots) == "재협의 후 변경 가능 협의 후 변경 가능."
    assert resolve("{Q2_1} 협의 후 변경 가능성 검토", slots) == "협의 후 변경 가능. 협의 후 변경 가능성 검토"
