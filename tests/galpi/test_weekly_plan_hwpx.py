"""Round-trip the actual editable HWPX from the locally installed Onedit kit."""
from io import BytesIO
from pathlib import Path
from shutil import which
import subprocess
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from galpi import collection_text
from galpi.onedit import weekly, weekly_plan

TITLE = "주간업무계획"
PERIOD = "2027. 1. 11. ~ 1. 17."
TASKS = [
    dict(title="현장 설명회", details=["1월 12일 현장 설명회 개최", "1월 14일 후속 회의"]),
    dict(title="실태조사", details=["1월 15일 응답 마감"]),
]


@pytest.fixture(scope="module")
def bridge():
    runtime = Path(__file__).resolve().parents[2] / ".onedit/current/runtime/assets"
    if not runtime.is_dir() or not which("node") or not which("prlimit"):
        pytest.skip("Requires the local Onedit engine and Node worker")
    return SimpleNamespace(assets={"/"+p.name: p.read_bytes() for p in runtime.glob("*-rhwp*") if p.is_file()})


def lines(raw):
    with ZipFile(BytesIO(raw)) as z:
        assert not z.testzip()
        for name in z.namelist():
            assert "담당자개인메모".encode() not in z.read(name)
            assert b"2024." not in z.read(name)
    return collection_text.paragraphs(collection_text.roots(raw))


def test_personal_plan_reuses_outline_without_copying_old_content(bridge):
    previous, reused = weekly_plan.render(bridge, None, TITLE, "2024. 2. 5.", [
        dict(title="지난 행사", details=["담당자개인메모"])])
    assert not reused
    output, reused = weekly_plan.render(bridge, previous, TITLE, PERIOD, TASKS)
    assert reused
    assert lines(output) == [TITLE, PERIOD, "□ 현장 설명회", "○ 1월 12일 현장 설명회 개최",
                             "○ 1월 14일 후속 회의", "□ 실태조사", "○ 1월 15일 응답 마감"]


@pytest.mark.parametrize("label", ["업무명", "다른 항목"])
def test_rebuild_two_column_plan_or_use_clean_outline_for_unrelated_table(bridge, tmp_path, label):
    weekly._engine(bridge.assets, tmp_path)
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync,writeFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.createEmpty();
        d.createBlankDocument();
        d.insertText(0,0,0,"주간업무계획");
        d.splitParagraph(0,0,d.getParagraphLength(0,0));
        d.createTable(0,1,0,2,2);
        for (const [i,text] of [process.argv[1],"세부 내용","이전 행사","담당자개인메모"].entries())
            d.insertTextInCell(0,1,0,i,0,0,text);
        writeFileSync("seed.hwpx",d.exportHwpx());
        d.free();
    """, label], cwd=tmp_path, check=True, timeout=20)
    previous = (tmp_path / "seed.hwpx").read_bytes()
    output, reused = weekly_plan.render(bridge, previous, TITLE, PERIOD, TASKS)
    assert reused == (label == "업무명")
    result = lines(output)
    if reused:
        assert result == [TITLE, PERIOD, "[표 1 시작]", "[표 1 행 1 열 1] 업무명", "[표 1 행 1 열 2] 세부 내용",
                          "[표 1 행 2 열 1] 현장 설명회", "[표 1 행 2 열 2] 1월 12일 현장 설명회 개최",
                          "[표 1 행 2 열 2] 1월 14일 후속 회의", "[표 1 행 3 열 1] 실태조사",
                          "[표 1 행 3 열 2] 1월 15일 응답 마감", "[표 1 끝]"]
    else:
        assert label not in result and result[2] == "□ 현장 설명회"


def test_department_outline_keeps_original_markers_and_style_when_task_count_changes(bridge, tmp_path):
    weekly._engine(bridge.assets, tmp_path)
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync,writeFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.createEmpty();
        d.createBlankDocument();
        for (const [i,text] of ["원래 제목","2024. 4. 2.","■ 지난 행사","- 담당자개인메모"].entries()){
            if(i) d.splitParagraph(0,i-1,d.getParagraphLength(0,i-1));
            d.insertText(0,i,0,text);
        }
        d.applyCharFormat(0,2,0,d.getParagraphLength(0,2),JSON.stringify({fontSize:1750,bold:true}));
        d.applyParaFormat(0,2,JSON.stringify({spacingBefore:2350}));
        writeFileSync("outline.hwpx",d.exportHwpx());
        d.free();
    """], cwd=tmp_path, check=True, timeout=20)
    previous = (tmp_path / "outline.hwpx").read_bytes()
    output, reused = weekly_plan.render(bridge, previous, TITLE, PERIOD, TASKS)
    assert reused
    assert lines(output) == [TITLE, PERIOD, "■ 현장 설명회", "- 1월 12일 현장 설명회 개최",
                             "- 1월 14일 후속 회의", "■ 실태조사", "- 1월 15일 응답 마감"]
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.openExternalDocument(readFileSync(0),"hwpx");
        for (const para of [2,5]){
            const c=JSON.parse(d.getCharPropertiesAt(0,para,0)), p=JSON.parse(d.getParaPropertiesAt(0,para));
            if (!c.bold || c.fontSize !== 1750 || p.spacingBeforeUnits !== 2350) throw Error("format drift");
        }
        d.free();
    """], input=output, cwd=tmp_path, check=True, timeout=20)
