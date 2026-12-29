"""The shareable question sheet must be reproducible without prior document contents."""

from io import BytesIO
from pathlib import Path
from runpy import run_path
from zipfile import ZipFile

import lxml.etree as ET

from galpi.onedit.reading import BLANK


def test_blank_assembly_qa_template():
    builder = Path(__file__).parents[2] / "examples/assembly-qa/build_template.py"
    build = run_path(str(builder))["build"]
    data = build()
    assert data == build()
    with ZipFile(BytesIO(data)) as package, ZipFile(BLANK) as blank:
        assert set(package.namelist()) == set(blank.namelist()) - {
            "META-INF/rhwp-hwp5-origin", "Preview/PrvImage.png",
        }
        assert not package.read("Preview/PrvText.txt")
        assert ET.fromstring(package.read("Contents/content.hpf")).find(".//{*}meta") is None
        root = ET.fromstring(package.read("Contents/section0.xml"))
        header = ET.fromstring(package.read("Contents/header.xml"))
    assert [s for s in root.itertext() if s.strip()] == [
        "참고1", " 예상쟁점 및 답변 방향", "질문요지", "답 변 요 지",
    ]
    title, table = root.findall("{*}p/{*}run/{*}tbl")
    assert len(list(root.iter("{*}tbl"))) == 2
    assert title.find("{*}sz").get("width") == "45993"
    assert table.find("{*}pos").get("treatAsChar") == "0"
    assert table.get("repeatHeader") == "1" and table.get("pageBreak") == "CELL"
    labels, body = table.findall("{*}tr")
    assert [tc.get("header") for tc in labels] == ["1", "1"]
    assert [tc.find("{*}cellSz").get("width") for tc in body] == ["15796", "30359"]
    left, right = body.findall("{*}tc/{*}subList")
    assert [left.get("vertAlign"), right.get("vertAlign")] == ["CENTER", "TOP"]
    assert len(left) == len(right) == 2 and not any(body.itertext())
    note = left[1].find("{*}run").get("charPrIDRef")
    style = header.find(f".//{{*}}charPr[@id='{note}']")
    assert style.get("textColor") == "#1E7452" and style.find("{*}bold") is not None
    assert style.find("{*}ratio").get("hangul") == "95"


def test_question_sheet_reuses_question_note_and_answer_styles():
    from galpi.onedit.template_fill import render

    builder = run_path(str(Path(__file__).parents[2] / "examples/assembly-qa/build_template.py"))
    src = builder["build"]()
    layout = builder["mapping"](src)
    text = (
        "## 예상쟁점 및 답변 방향\n\n| 질문요지 | 답변요지 |\n|---|---|\n"
        "| ① 증액 근거는?<br>※ 검토서 | ▪ 노선 추가<br>- 2개 군 [S1]<br>- 심의 전 |\n"
        "| ② 시기는? | ▪ 미정 |"
    )
    result, receipt = render(src, text, slots=layout["slots"], properties=layout["properties"])
    assert not receipt["pending"]
    with ZipFile(BytesIO(result)) as package:
        root = ET.fromstring(package.read("Contents/section0.xml"))
    title, table = root.findall("{*}p/{*}run/{*}tbl")
    assert "참고1" in "".join(title.itertext())
    head, row1, row2 = table.findall("{*}tr")
    assert "".join(head.itertext()) == "질문요지답 변 요 지"
    assert "".join(row1.itertext()) == "① 증액 근거는?※ 검토서▪ 노선 추가- 2개 군- 심의 전"
    assert "".join(row2.itertext()) == "② 시기는?▪ 미정"
    question, note = row1[0].findall(".//{*}run")
    assert question.get("charPrIDRef") != note.get("charPrIDRef")
    answer, first, second = row1[1].findall(".//{*}p")
    assert first.get("paraPrIDRef") == second.get("paraPrIDRef") != answer.get("paraPrIDRef")
