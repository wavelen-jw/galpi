from lxml import etree
import pytest

from .flow import fit_empty_rows, fit_heading, _reflow


@pytest.mark.parametrize("fixed,locked", [(False,False),(True,False),(False,True)])
def test_multi_line_title(fixed, locked):
    box = "drawText" if fixed else "run"
    root = etree.fromstring(f"""<sec><p><{box}><tbl lock="{int(locked)}">
        <sz height="1500"/><pos treatAsChar="1"/><inMargin/>
        <tr><tc><cellSpan rowSpan="1"/><cellSz height="1500" width="5000"/>
        <subList><p paraPrIDRef="0"><run charPrIDRef="1"><t>제목 내용이 길어서 줄바꿈</t></run></p></subList>
        </tc></tr></tbl></{box}></p></sec>""")
    header = b'<doc><paraPr id="0"><lineSpacing type="PERCENT" value="100"/></paraPr><charPr id="1" height="1000"/></doc>'
    note = fit_heading(root, header, {root.find(".//subList/p")}, {"P0_1": "제목"})
    assert bool(note) == fixed
    height = root.find(".//cellSz").get("height")
    assert height == root.find(".//sz").get("height")
    assert (int(height)>1500) == (not fixed and not locked)


@pytest.mark.parametrize("text", ["","보존할 내용"])
def test_page_limit_on_cleared_area(text):
    root = etree.fromstring(f"""<sec><pagePr landscape="WIDELY" height="80000"><margin top="5000" bottom="5000"/></pagePr>
        <p><run><tbl pageBreak="CELL"><sz protect="0"/><tr><tc>
        <cellSpan rowSpan="1"/><cellSz height="89000"/><subList><p><run><t>{text}</t></run></p></subList>
        </tc></tr></tbl></run></p></sec>""")
    fit_empty_rows(root, {root.find(".//subList/p")})
    assert root.find(".//cellSz").get("height") == ("89000" if text else "70000")


@pytest.mark.parametrize("content", ["<t/>","<t>내용</t>","<pic/>","<ctrl/>"])
def test_only_move_cleared_strips(content):
    root = etree.fromstring(f"""<sec><p><run><tbl textWrap="IN_FRONT_OF_TEXT"><sz/>
        <pos treatAsChar="0" vertRelTo="PARA" horzRelTo="PARA" vertAlign="TOP" horzOffset="0"/>
        <tr><tc><subList><p><run>{content}</run></p></subList></tc></tr>
        </tbl><tbl><pos treatAsChar="1"/></tbl></run></p></sec>""")
    assert _reflow(root, set()) == 0
    assert _reflow(root, {root.find(".//subList/p")}) == int(content == "<t/>")


@pytest.mark.parametrize("decoration", ["", 'lock="1"', 'href="link"'])
def test_unwrap_only_plain_frames_in_order(decoration):
    from .flow import _flow_boxes

    def frame(y, content):
        return f"""<rect textWrap="IN_FRONT_OF_TEXT" {decoration}>
          <sz width="200" height="40"/><lineShape style="NONE"/>
          <rotationInfo angle="0"/><flip horizontal="0" vertical="0"/>
          <pos vertRelTo="PAPER" horzRelTo="PAPER" vertAlign="TOP" horzAlign="LEFT"
               horzOffset="0" vertOffset="{y}"/>
          <drawText><subList textDirection="HORIZONTAL"><p><run>{content}</run></p></subList></drawText>
        </rect>"""
    title = frame(0,'<tbl><pos treatAsChar="0"/><tc><p><run><t>제목</t></run></p></tc></tbl>')
    body = frame(40,'<t>본문</t>')
    root = etree.fromstring(f'<sec><p><run>{title}{body}</run></p><p><run><pic><pos treatAsChar="1"/></pic></run></p></sec>')
    before = etree.tostring(root)
    assert _flow_boxes(root,root.find(".//tbl"),root.find(".//drawText")) == (not decoration)
    if decoration:
        assert etree.tostring(root) == before
    else:
        assert root[0].find("run/tbl/pos").get("treatAsChar") == "1"
        assert [t.text for t in root.iter("t")] == ["제목","본문"]
        assert root[2].find("run/pic") is not None


def test_appendix_requires_matching_new_picture_and_verified_fit():
    from io import BytesIO
    from zipfile import ZipFile
    from .document import fit_appendix
    from .fixtures import line, package

    raw = package(line("제목") + '<p id="7" pageBreak="0"><run><pic><pos treatAsChar="1"/></pic></run></p>')
    def measure(data, index):
        with ZipFile(BytesIO(data)) as z:
            root = etree.fromstring(z.read("Contents/section0.xml"))
        assert root[1].get("pageBreak") == ("0" if index < 0 else "1")
        return 1

    assert fit_appendix(raw, {"7"}, measure) != raw
    assert fit_appendix(raw, {"8"}, measure) is raw
    assert fit_appendix(raw, {"7"}, lambda _, i: 1 if i < 0 else -1) is raw
    assert fit_appendix(raw, {"7"}, lambda *_: -1) is raw
