"""Run against synthetic templates only. No corpus or published server required."""
from io import BytesIO
from zipfile import ZipFile

from galpi.backend.store import digest
from galpi.onedit.template_fill import render
from .fixtures import line, package
from galpi.form_analysis import suggest


def table(*rows):
    parts=[]
    for i,row in enumerate(rows):
        cells="".join(f'<tc><cellAddr rowAddr="{i}" colAddr="{j}"/><subList>'
                      +line(text)+"</subList></tc>" for j,text in enumerate(row))
        parts.append("<tr>"+cells+"</tr>")
    return "<p><run><tbl>"+"".join(parts)+"</tbl></run></p>"


def test_labels_and_multiline_value():
    raw=package(line("Ⅱ. 과제",1)+table(("주관부처/부서","전년도","협조기관","전년도")))
    plan=suggest(raw,"test",digest(raw),{})
    assert list(plan["slots"].values())==["주관부처/부서","협조기관"]
    doc,info=render(raw,"입력",slots=plan["slots"],inputs={"주관부처/부서":"가상부","협조기관":"나래시\n다온시"})
    xml=ZipFile(BytesIO(doc)).read("Contents/section0.xml").decode()
    assert all(s in xml for s in ("Ⅱ. 과제","주관부처/부서","협조기관","가상부","나래시","다온시"))
    assert "전년도" not in xml and not info["pending"]


def test_title_in_table_and_no_duplicate_guess():
    raw=package(table(("제목","문서명"),("담당자","가"),("담당자","나")))
    plan=suggest(raw,"test",digest(raw),{})
    assert list(plan["slots"].values())==["제목"]
    assert plan["scan"]["items"][1]["suggestedName"]=="제목"


def test_masthead_and_body():
    raw=package(table(("보도시점","(온라인) 12시"),("","(지 면) 조간"))+
                line("여러 기관의 업무를 지원합니다",1)+line("생활에 필요한 정보를 시민에게 제공합니다."))
    plan=suggest(raw,"test",digest(raw),{"press":True})
    assert {"온라인시점","지면시점","제목","본문"}<=set(plan["slots"].values())


def test_whole_document_requested_explicitly_does_not_cut_after_body():
    raw=package(line("업무 점검 결과",1)+line("진행 상황과 결과를 아래와 같이 보고합니다.")+line("기존 붙임 내용"))
    result=suggest(raw,"test",digest(raw),{"whole":True})
    assert not result["scan"].get("through")
    assert result["slots"]=={"P0_0":"제목","P0_1":"본문","P0_2":"비우기"}
    assert any("붙임" in note for note in result["review"])


def test_skip_narrow_separator_but_keep_empty_writing_cell():
    def fields(width):
        raw=package(table(("전략분야","","넓은 칸"),("과제명","빈칸","기타")).replace(
            '<cellAddr rowAddr="0" colAddr="1"/>',
            f'<cellAddr rowAddr="0" colAddr="1"/><cellSz width="{width}" height="2400"/>'))
        return suggest(raw,"test",digest(raw),{})["slots"]
    assert fields(900).get("P0_3")=="전략분야"
    assert fields(16000).get("P0_2")=="전략분야"


def test_ledger_header_does_not_become_work_value():
    from galpi.form_analysis import annotate
    from galpi.onedit.layout_map import describe
    raw=package(table(("회계","사업명","‘26","‘27"),("일반","신청","100","200")))
    grid=describe(raw,"test",digest(raw))
    assert not annotate(grid)
    assert grid["items"][2]["columnHeading"]
    assert not grid["items"][2].get("suggestedName")


def test_table_flow_requires_eligible_anchor_and_preserves_protected_cells():
    from scripts.form_lab.flow import reflow
    from lxml import etree
    def doc(protect,offset):
        return package('<p><run><tbl textWrap="TOP_AND_BOTTOM"><sz/><pos treatAsChar="0" '
                       'vertRelTo="PARA" horzRelTo="PARA" horzOffset="0" vertAlign="TOP" '
                       f'vertOffset="{offset}"/><tr><tc protect="{protect}"><subList>'+line("내용")+
                       '</subList></tc></tr></tbl></run></p>')
    for raw in (doc(1,100),doc(0,0)):
        assert reflow(raw)==(raw,0)
    copy,n=reflow(doc(0,100))
    assert n==1
    root=etree.fromstring(ZipFile(BytesIO(copy)).read("Contents/section0.xml"))
    assert root.find(".//pos").get("treatAsChar")=="1" and "".join(root.itertext())=="내용"
    assert reflow(copy)==(copy,0)


def test_tail_cleanup_requires_an_explicitly_cleared_run_and_stops_at_objects():
    from lxml import etree
    from galpi.onedit.template_fill import compact_cleared
    src=etree.fromstring("<section><p/><p><run><pic/></run></p><p><run><t/></run></p><p/></section>")
    assert compact_cleared(src,[src[0]])==0
    assert compact_cleared(src,[src[2]])==2
    assert len(src)==2 and src.find(".//pic") is not None
    doc=etree.fromstring("<section><p><run><ctrl><fieldBegin/></ctrl></run></p><p/></section>")
    assert compact_cleared(doc,[doc[1]])==0
    assert len(doc)==2


def test_compaction_keeps_page_anchor_and_first_spacer_before_a_picture():
    from lxml import etree
    from galpi.onedit.template_fill import compact_cleared
    doc=etree.fromstring('<section><p/><p pageBreak="1"/><p/><p/><p><run><pic/></run></p></section>')
    assert compact_cleared(doc,[doc[2]])==2
    assert doc[1].get("pageBreak")=="1" and doc[2].find("run/pic") is not None


def test_alternating_labels_remain_a_form_even_with_center_aligned_values():
    from galpi.form_analysis import annotate
    items=[dict(id=str(i),location=f"구역 1 · 표 1 · {1+i//4}행 {1+i%4}열",
                sample=t,length=len(t),centered=True) for i,t in enumerate(
                    ["기관명","가상부","부서명","시험지원관리센터","담당자","예시","이메일",""])]
    pairs=annotate({"items":items})
    assert pairs["1"]=="기관명" and pairs["3"]=="부서명" and pairs["5"]=="담당자"


def test_compaction_never_crosses_a_field_or_unbalanced_marker():
    from lxml import etree
    from galpi.onedit.template_fill import compact_cleared
    root=etree.fromstring('<section><p><run><ctrl><fieldBegin id="5"/></ctrl></run></p><p/>'
                          '<p><run><ctrl><fieldEnd beginIDRef="8"/></ctrl></run></p><p/></section>')
    assert compact_cleared(root,[root[1],root[3]])==0
    root.find(".//fieldEnd").set("beginIDRef","5")
    assert compact_cleared(root,[root[1],root[3]])==1
    assert len(root)==3 and root[2].find("run/ctrl/fieldEnd") is not None


def test_artwork_preserves_controls_breaks_and_unmapped_field_content():
    from lxml import etree as xml
    from scripts.form_lab.flow import group_artwork
    header = b'<h><paraProperties><paraPr id="1"><heading type="NONE"/></paraPr></paraProperties></h>'
    def paragraph(content="", attrs=""):
        return f'<p paraPrIDRef="1" {attrs}><run>{content}</run></p>'
    picture = paragraph('<pic><pos treatAsChar="1"/></pic>')
    for end in ("1","9"):
        xml_text = (paragraph("<t>intro</t>")+paragraph('<ctrl><fieldBegin type="CLICK_HERE" id="1"/></ctrl>')
                    +paragraph()+paragraph()+paragraph('<ctrl><fieldEnd beginIDRef="'+end+'"/></ctrl>')
                    +paragraph(attrs='pageBreak="1"')+paragraph()+paragraph()+picture)
        root = xml.fromstring("<section>"+xml_text+"</section>")
        original = list(root)
        group_artwork(root,header,{root[2]},[root[2]],{})
        assert list(root) == [p for i,p in enumerate(original) if end!="1" or i not in (2,7)]
        assert len(list(root.iter("pic"))) == 1


def test_artwork_clones_only_overlong_mapped_right_aligned_cells():
    from lxml import etree as xml
    from scripts.form_lab.flow import group_artwork
    header = b'''<h><charPr id="1" height="1000"/><paraProperties itemCnt="1"><paraPr id="1">
      <heading type="NONE"/><align horizontal="RIGHT"/><breakSetting keepWithNext="0"/>
      </paraPr></paraProperties></h>'''
    def block(content):
        return ('<p paraPrIDRef="1"><run><tbl><pos treatAsChar="1"/>'
                '<sz widthRelTo="ABSOLUTE" heightRelTo="ABSOLUTE" height="1800"/>'
                +content+'</tbl></run></p>')
    cells = ''.join('<tc><cellSz width="3000"/><p paraPrIDRef="1"><run charPrIDRef="1"><t>'
                    +text+'</t></run></p></tc>' for text in ('long example','abc','unmapped value'))
    for protected in ("0","1"):
        root = xml.fromstring('<s>'+block(cells)+block('<tc protect="'+protected+'"><pic/></tc>')+'</s>')
        fields = list(root[0].iter("tc"))
        changed = group_artwork(root,header,{x.find('p') for x in fields[:2]},[],{})
        if protected=="1":
            assert not changed and all(p.get("paraPrIDRef")=="1" for p in root.iter("p"))
            continue
        assert root[0].get("paraPrIDRef")!="1"
        assert all(x.find('p').get("paraPrIDRef")=="1" for x in fields[1:])
        props = xml.fromstring(changed)
        assert props.find(".//paraPr[@id='1']/align").get("horizontal")=="RIGHT"
        assert props.find(".//paraPr[@id='"+fields[0].find('p').get('paraPrIDRef')+"']/align").get("horizontal")=="LEFT"


def test_centered_name_is_not_a_fixed_heading():
    from galpi.form_analysis import finish

    raw = package(table(("담당자", "가상인", "가상지원과")))
    scan = suggest(raw, "test", digest(raw), {})["scan"]
    cells = [x for x in scan["items"] if x["length"]]
    for x in cells:
        x["centered"] = True
    plan = finish(dict(scan=scan, slots={x["id"]: "비우기" for x in cells}), False)
    assert cells[0]["id"] not in plan["slots"]
    assert all(plan["slots"][x["id"]] == "비우기" for x in cells[1:])
