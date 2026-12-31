"""Verify red example handling in a filled copy and a reviewed, shared blank."""
from copy import deepcopy
from io import BytesIO
from zipfile import ZipFile

import pytest
from lxml import etree

from galpi.onedit import form_color, share_form, template_fill
from .fixtures import line, package
from .fixtures import section


STYLES = (
    '<charProperties itemCnt="2">'
    '<charPr id="2" height="1420" textColor="#FF0000" borderFillIDRef="6">'
    '<fontRef hangul="7"/><spacing hangul="-3"/><italic/></charPr>'
    '<charPr id="3" height="1500" textColor="#0000FF"/>'
    '</charProperties><paraProperties itemCnt="1">'
    '<paraPr id="7"><heading type="BULLET" idRef="1" level="0"/></paraPr>'
    '</paraProperties>'
)


def _header(raw):
    with ZipFile(BytesIO(raw)) as z:
        return z.read("Contents/header.xml")


def test_native_bullet_keeps_style_and_scopes_black_to_new_text():
    src = package(line("예전 안내",2,attrs='paraPrIDRef="7"') + line("일반 칸",2)
                  + line("고정 강조",2) + line("공개 시각",2,attrs='paraPrIDRef="7"'), refs=STYLES)
    runs = section(src).findall(".//run")
    entries = [(runs[0],"사업명",False), (runs[1],"사업기간",False), (runs[3],"보도 시점",False)]
    updated = form_color.apply_colors(entries, _header(src))
    assert [r.get("charPrIDRef") for r in runs] == ["4","5","2","5"]
    chars = etree.fromstring(updated).find(".//charProperties")
    assert chars.get("itemCnt") == "4"
    assert chars[0].get("textColor") == "#FF0000"
    expected = deepcopy(chars[0])
    expected.remove(expected.find("italic"))
    expected.attrib.update({"id":"4","textColor":"#000000"})
    assert etree.tostring(chars[2]) == etree.tostring(expected)
    assert form_color.apply_colors(entries, updated) is None


@pytest.mark.parametrize("color", ["#0000FF", "#B95200", "#FF00CC", "#FF9999", "#990033", "none"])
def test_distinctive_colours_are_not_red_placeholders(color):
    src = package(line("예시",2), refs=STYLES.replace("#FF0000",color))
    run = section(src).find(".//run")
    updated = form_color.apply_colors([(run,"본문",True)], _header(src))
    actual = etree.fromstring(updated).find(".//charProperties")[-1]
    assert actual.get("id")==run.get("charPrIDRef") and actual.get("textColor")==color
    assert actual.find("italic") is None


def test_bullet_label_and_answer_sharing_a_red_run_are_separated():
    src = package(line(" ○ (지원 대상) 학생",2), refs=STYLES)
    root = section(src)
    run = root.find(".//run")
    form_color.apply_colors([(run,"지원대상",True)], _header(src))
    assert [(r.get("charPrIDRef"),r.findtext("t")) for r in root.findall(".//run")] == [
        ("2"," ○ (지원 대상) "), ("4","학생")]


def test_private_and_shared_input_only_recolour_answers_after_bullets():
    src = package('<p><run charPrIDRef="2"><t> ○</t></run>'
                  '<run charPrIDRef="2"><t> (사업명)</t></run>'
                  '<run charPrIDRef="2"><t> 작년 사례</t></run></p>'
                  + line("이전 예산",2) + line("고정 문구",2)
                  + line("시점 안내",2) + line("기존 내용",2,attrs='paraPrIDRef="7"'), refs=STYLES)
    layout = dict(slots={"P0_0":"사업명","P0_1":"예산","P0_3":"보도시점","P0_4":"대상"},
                  properties={"P0_0":{"prefix":" ○ (사업명) ","label":"hide"}})
    fresh, mapped, details = share_form.prepare(src, layout)
    assert "작년" not in details["fixed"]
    inputs = {"사업명":"새 사업","예산":"1억원","보도시점":"내일","대상":"지역 주민"}
    for data, props in ((src,layout), (fresh,mapped)):
        result, _ = template_fill.render(data, "계획", inputs=inputs, **props)
        root = section(result)
        assert root.xpath("//run[t/text()]/@charPrIDRef") == ["2","2","4","5","2","5","4"]
        assert "작년" not in "".join(root.itertext())
        chars = etree.fromstring(_header(result)).find(".//charProperties")
        assert chars.get("itemCnt") == "4"
        assert chars[0].find("italic") is not None
        assert all(c.find("italic") is None for c in chars[2:])
        assert [c.get("textColor") for c in chars[2:]] == ["#000000","#FF0000"]


def test_keeps_same_run_marker_red_in_shared_form_and_does_not_double_it():
    src = package(line(" ○ 예전 사업",2), refs=STYLES)
    layout = dict(slots={"P0_0":"사업명"})
    clean, mapping, details = share_form.prepare(src, layout)
    assert "예전" not in details["fixed"]
    for data in (src, clean):
        result, _ = template_fill.render(data, "계획", inputs={"사업명":"새 사업"}, **mapping)
        assert [(r.get("charPrIDRef"), r.findtext("t")) for r in section(result).findall(".//run")] == [
            ("2"," ○ "), ("4","새 사업")]


def test_red_without_bullets_stays_red_even_when_release_time_shares_the_style():
    src = package(line("예시",2) + line("공개 일시",2), refs=STYLES.split("<paraProperties")[0])
    runs = section(src).findall(".//run")
    updated = form_color.apply_colors([(runs[0],"예산",False),(runs[1],"보도시점",True)], _header(src))
    assert [r.get("charPrIDRef") for r in runs] == ["4","4"]
    style = etree.fromstring(updated).find(".//charProperties")[-1]
    assert style.get("textColor") == "#FF0000" and style.find("italic") is None


def test_plain_multiline_answers_keep_black_bold_and_spacing_without_italics():
    style = STYLES.replace("#FF0000","#000000").replace("<italic/>","<bold/><italic/>")
    raw = package(line("입력 예시",2)+line("고정 안내",2),refs=style)
    out,_ = template_fill.render(raw,"첫 문단\n다음 문단",slots={"P0_0":"본문"},inputs={"본문":"첫 문단\n다음 문단"})
    assert section(out).xpath("//run[t/text()]/@charPrIDRef")==["4","4","2"]
    chars = etree.fromstring(_header(out)).find(".//charProperties")
    assert chars[0].find("italic") is not None and chars[-1].find("italic") is None
    assert chars[-1].find("bold") is not None and chars[-1].find("spacing").get("hangul")=="-3"


def test_fixed_words_and_two_values_in_one_italic_line():
    src = package(line("기관 {{기관}} 담당 {{담당}} 귀하",2),refs=STYLES)
    result,_ = template_fill.render(src,"계획",inputs={"기관":"행정실","담당":"기획팀"})
    assert [(r.get("charPrIDRef"),r.findtext("t")) for r in section(result).findall(".//run")] == [
        ("2","기관 "),("4","행정실"),("2"," 담당 "),("4","기획팀"),("2"," 귀하")]
