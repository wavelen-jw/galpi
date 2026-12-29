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
    assert title.find("{*}pos").get("treatAsChar") == "1"
    assert table.find("{*}pos").get("vertOffset") == "0"
    assert table.get("repeatHeader") == "1" and table.get("pageBreak") == "TABLE"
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
        "| 질문요지 | 답변요지 |\n"
        "| ① 증액 근거는?<br>※ 검토서 | ▪ 노선 추가<br>- 2개 군 [S1]<br>- 심의 전 |\n"
        "| ① 시기는? | ▪ 미정 |"
    )
    result, receipt = render(src, text, slots=layout["slots"], properties=layout["properties"])
    assert not receipt["pending"]
    with ZipFile(BytesIO(result)) as package:
        root = ET.fromstring(package.read("Contents/section0.xml"))
    title, table = root.findall("{*}p/{*}run/{*}tbl")
    assert "참고1" in "".join(title.itertext())
    assert table.get("pageBreak") == "TABLE"
    assert table.find("{*}pos").get("vertOffset") == "0"
    head, row1, row2 = table.findall("{*}tr")
    assert "".join(head.itertext()) == "질문요지답 변 요 지"
    assert "".join(row1.itertext()) == "① 증액 근거는?※ 검토서▪ 노선 추가- 2개 군- 심의 전"
    assert "".join(row2.itertext()) == "② 시기는?▪ 미정"
    question, note = row1[0].findall(".//{*}run")
    assert question.get("charPrIDRef") != note.get("charPrIDRef")
    answer, first, second = row1[1].findall(".//{*}p")
    assert first.get("paraPrIDRef") == second.get("paraPrIDRef") != answer.get("paraPrIDRef")


def test_reopened_sheet_keeps_pairs_together_and_continues_oversized_rows(tmp_path):
    """Check the rendered pages too. HWPX pageBreak alone does not ensure row placement."""
    import json
    from shutil import which
    import subprocess

    import pytest
    from galpi.onedit import weekly
    from galpi.onedit.template_fill import render

    root = Path(__file__).parents[2]
    assets = root / ".onedit/current/runtime/assets"
    node = which("node")
    if not node or not assets.is_dir():
        pytest.skip("Requires the local Onedit engine and Node")
    weekly._engine({"/" + p.name: p.read_bytes() for p in assets.glob("*-rhwp*") if p.is_file()}, tmp_path)
    builder = run_path(str(root / "examples/assembly-qa/build_template.py"))
    src = builder["build"]()
    layout = builder["mapping"](src)
    cases = {"ordinary": [3, 4, 6, 5] * 3, "oversized": [2, 75, 2]}
    for name, heights in cases.items():
        lines = ["| 질문요지 | 답변요지 |", "|---|---|"]
        for i, count in enumerate(heights, 1):
            answer = "<br>".join(f"근거{i}-{j}" for j in range(count))
            lines.append(f"|질문{i}|{answer}|")
        doc, _ = render(src, "\n".join(lines), slots=layout["slots"], properties=layout["properties"])
        (tmp_path / f"{name}.hwpx").write_bytes(doc)

    result = subprocess.run(
        [node, "--input-type=module", "-e", """
        import {readFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        for (const file of process.argv.slice(1)) {
            const original = HwpDocument.openExternalDocument(readFileSync(file), "hwpx");
            const reopened = HwpDocument.openExternalDocument(original.exportHwpx(), "hwpx");
            for (const doc of [original, reopened]) {
                const pages = Array.from({length: doc.pageCount()}, (_, i) =>
                    JSON.parse(doc.getPageTextLayout(i)).runs.filter(r => r.parentParaIdx === 1)
                        .map(r => [r.cellIdx, r.text]));
                console.log(JSON.stringify(pages));
                doc.free();
            }
        }
        """, *(f"{name}.hwpx" for name in cases)],
        cwd=tmp_path, text=True, capture_output=True, timeout=30, check=True,
    )
    layouts = iter(result.stdout.splitlines())
    for name, heights in cases.items():
        for _ in range(2):
            pages = json.loads(next(layouts))
            assert len(pages) > 1
            for page in pages:
                assert "".join(t for c, t in page if c < 2).replace(" ", "") == "질문요지답변요지"
                assert any(c >= 2 for c, _ in page)
            for i, count in enumerate(heights, 1):
                spans = {p for p, page in enumerate(pages) for c, _ in page if c // 2 == i}
                if name == "oversized" and i == 2:
                    assert len(spans) > 1
                else:
                    assert len(spans) == 1
                row = [(c, t) for page in pages for c, t in page if c // 2 == i]
                assert "".join(t for c, t in row if c % 2 == 0) == f"{chr(ord('①')+i-1)} 질문{i}"
                assert "".join(t for c, t in row if c % 2 == 1) == "".join(
                    f"근거{i}-{j}" for j in range(count)
                )
