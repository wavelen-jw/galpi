"""Synthetic round trips for receiver-side discovery, without sending files to AI."""
from base64 import b64decode
from hashlib import sha256

from .fixtures import package, line
from . import document, recipient
from galpi import form_portable as portable


def table(*rows):
    body = ""
    for i, row in enumerate(rows):
        cells = "".join(f'<tc><cellAddr rowAddr="{i}" colAddr="{j}"/><subList>'
                        + line(value) + "</subList></tc>" for j,value in enumerate(row))
        body += "<tr>" + cells + "</tr>"
    return "<p><run><tbl>" + body + "</tbl></run></p>"


def prepare(body):
    raw = package(body)
    stamp = sha256(raw).hexdigest()
    result = recipient.suggest(raw,"local-test",stamp,dict(handle="local-test"))
    mapping = result["mapping"]
    def render(**values):
        filled = document.apply("fill","local-test",dict(mapping=mapping,inputs=values,text="원고"),raw,stamp)
        return portable.reference(b64decode(filled["file"]))["text"]
    return [v for v in mapping["slots"].values() if v!="비우기"], render


def test_grid_preserves_heading_unit_and_separates_rows():
    fields, render = prepare(table(["사업명","예산(만원)","실적"],["","",""],["","",""]))
    assert fields==[f"{name} {n}행" for n in (1,2) for name in ("사업명","예산(만원)","실적")]
    result = render(**{"사업명 1행":"가 사업","예산(만원) 1행":"20","사업명 2행":"나 사업"})
    assert result.splitlines()==["사업명","예산(만원)","실적","가 사업","20","나 사업"]


def test_old_values_and_contacts_removed_even_when_no_replacement():
    fields, render = prepare(table(["사업명","작년 사례"],["소요예산","2억원"],["연락처","010-1234-1234"]))
    assert fields==["사업명","소요예산","연락처"]
    assert render(사업명="새 사업").splitlines()==["사업명","새 사업","소요예산","연락처"]


def test_grouped_headers_are_not_treated_as_values():
    fields, render = prepare(table(["구분","주요 내용"],["제목","지난 제목"],["추진배경","옛 내용"],["개선효과",""]))
    assert fields==["제목","추진배경","개선효과"]
    assert render(제목="새 내용").splitlines()==["구분","주요 내용","제목","새 내용","추진배경","개선효과"]


def test_form_sections_do_not_end_at_original_prose_cut():
    body = line("행정 문서의 예전 제목",1) + line("□ 사업 개요") + line("지난해 추진한 사업의 내용입니다.")
    body += line("□ 향후 추진계획") + line("이 문구를 그대로 쓰지 않아야 합니다.")
    fields, render = prepare(body)
    assert "사업개요" in fields and "향후추진계획" in fields
    text = render(사업개요="공공 사업",향후추진계획="사업 추진")
    assert "지난해" not in text and "추진계획" in text and "사업 추진" in text


def test_names_never_become_generated_field_names():
    fields, render = prepare(table(["홍길동",""],["사업명",""],["추진배경","비공개 사례"]))
    assert fields==["사업명","추진배경"]
    assert "홍길동" not in render(사업명="신규")


def test_separate_release_and_distribution_values():
    body = table(["보도자료"],["보도 시점","지난달","배포","이전 날짜"])
    fields, render = prepare(body+line("이전 소식 제목",1)+line("도시의 지난달 소식을 알려 드립니다."))
    assert set(fields)>={"제목","본문","보도시점","배포일시"}
    result=render(제목="이번 소식",본문="새로운 소식",보도시점="즉시",배포일시="오늘")
    assert "보도자료" in result and "이전" not in result and "지난달" not in result
    assert "즉시" in result and "오늘" in result


def test_free_form_parenthetical_is_not_a_fixed_heading():
    body = table(["사업명","작년"],["사업비","2억원"])+line("□ 사업명(홍길동)")+line("내용")
    fields, render = prepare(body)
    assert fields==["사업명","사업비"]
    assert "홍길동" not in render(사업명="새 사업")


def test_named_placeholders_keep_only_safe_terms():
    fields, render = prepare(line("{{제목}}")+line("{{홍길동}}"))
    assert fields==["제목","항목 1"]
    assert "홍길동" not in render(제목="새 제목")


def test_mixed_run_typography_for_original_and_distributable_copies():
    from galpi.onedit import share_form, template_fill
    from .fixtures import section
    raw=package('<p paraPrIDRef="5" styleIDRef="2">'
                '<run charPrIDRef="0"><t>  </t></run>'
                '<run charPrIDRef="1"><t>강조</t></run>'
                '<run charPrIDRef="2"><t>실제 본문이 들어가는 자리입니다.</t></run>'
                '<run charPrIDRef="1"><t>추가</t></run></p>',
                refs='<charPr id="2" height="1550" textColor="#123456"><spacing hangul="-4"/></charPr>')
    slots={"P0_0":"본문"}
    clean,layout,_=share_form.prepare(raw,dict(slots=slots))
    for data,kw in [(raw,dict(slots=slots)),(clean,layout)]:
        filled,_=template_fill.render(data,"첫 문단\n둘째 문단",inputs={"본문":"첫 문단\n둘째 문단"},**kw)
        root=section(filled)
        assert root.xpath("//run[t/text()]/@charPrIDRef")==["2","2"]
        assert root.xpath("//p/@paraPrIDRef")==["5","5"]
        assert root.xpath("//p/@styleIDRef")==["2","2"]


def test_explicit_marker_overrides_leading_example_style():
    from galpi.onedit import template_fill
    from .fixtures import section
    raw=package('<p><run charPrIDRef="0"><t>기존 안내</t></run>'
                '<run charPrIDRef="1"><t>{{제목}}</t></run></p>')
    result,_=template_fill.render(raw,"## 새 제목",slots={"P0_0":"제목"})
    assert section(result).xpath("//run[t/text()]/@charPrIDRef")==["1"]


def test_multiple_inline_prompts_keep_separate_labels_and_character_shapes():
    from galpi.onedit import share_form, template_fill
    from .fixtures import section
    rows = ['<p paraPrIDRef="5"><run charPrIDRef="0"><t> ○</t></run>'
            f'<run charPrIDRef="1"><t> ({name})</t></run>'
            '<run charPrIDRef="2"><t> 지난 자료를 지우세요</t></run></p>'
            for name in ("사업명","사업내용")]
    raw=package(line("□ 사업 개요")+"".join(rows),refs='<charPr id="2" height="1550"/>')
    mapping=recipient.suggest(raw,"local-test",sha256(raw).hexdigest(),dict(handle="local-test"))["mapping"]
    assert list(mapping["slots"].values())==["사업명","사업내용"]
    clean,layout,details=share_form.prepare(raw,mapping)
    assert "지난" not in details["fixed"]
    for data in (raw,clean):
        filled,_=template_fill.render(data,"사업명: 선택 사업",inputs={"사업명":"선택 사업"},**layout)
        root=section(filled)
        assert root.xpath("//run[t[contains(.,'사업명')]]/@charPrIDRef")==["1"]
        assert root.xpath("//run[t[contains(.,'선택 사업')]]/@charPrIDRef")==["2"]
        assert "사업내용" in "".join(root.itertext())


def test_heading_and_body_do_not_inherit_spacer_character_style():
    from galpi.onedit import template_fill
    from .fixtures import section
    raw=package('<p><run charPrIDRef="0"><t>  </t></run>'
                '<run charPrIDRef="1"><t>일반적인 본문 문장입니다.</t></run></p>'
                '<p><run charPrIDRef="2"><t>▶ 소제목</t></run></p>',
                refs='<charPr id="2" height="1550"/>')
    for text,styles in [("새 본문\n▶ 항목",["1","2"]),("▶ 항목\n새 본문",["2","1"])]:
        result,_=template_fill.render(raw,text,slots={"P0_0":"본문","P0_1":"본문"},inputs={"본문":text})
        assert section(result).xpath("//run[normalize-space(t)]/@charPrIDRef")==styles


def test_year_subtitles_are_preserved_and_do_not_consume_the_parent_answer():
    fields,render=prepare(line("1. 추진현황 및 계획")+line("&lt; ‘ 25년 &gt;")+line("○ 예전 값")+
                          line("&lt; ‘ 26년 &gt;")+line("○ 예전 값")+line("(2) 향후 추진계획")+line("○ 예시"))
    assert fields==["25년 추진현황및계획","26년 추진현황및계획","향후추진계획"]
    text=render(**{fields[1]:"교육 운영"})
    assert "25년" in text and "26년" in text and "교육 운영" in text and "예전 값" not in text


def test_plan_table_after_a_separator_has_period_in_field_names():
    body = line("1. 하반기 주요 추진계획")+line("")+table(["시기","추진사항","비고"],["","",""])
    fields,render=prepare(body)
    assert fields==["하반기 주요추진계획 "+s+" 1행" for s in ("시기","추진사항","비고")]
    assert "하반기 주요 추진계획" in render(**{fields[0]:"10월"})


def test_numbered_title_requires_one_table_and_an_actual_gutter():
    from galpi.form_reply import _numbered_title
    items=[dict(id=str(i),sample=text,length=len(text),cellWidth=width,fontPt=16,
                location=f"구역 1 · 표 2 · 1행 {i}열")
           for i,(text,width) in enumerate([("2-3",5000),("",900),("업무 개선",38000)],1)]
    assert _numbered_title(items)=="3"
    items[2]["location"]="구역 1 · 표 3 · 1행 3열"
    assert _numbered_title(items) is None


def test_chapter_title_prefers_the_task_and_keeps_real_headings():
    fields,render=prepare(line("제2절 가상 대분류",1)+line("4. 이전 업무명",1)+
                          line("가. 추진배경 및 개요")+line("○ 기존 개요")+
                          line("나. 추진내용 및 성과")+line("○ 성과"))
    assert fields[0]=="제목"
    doc=render(제목="새 업무명")
    assert "새 업무명" in doc and "이전 업무명" not in doc
