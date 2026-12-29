"""Apply accepted new tasks to the reviewed Onedit document."""

from shutil import which
import subprocess

from fastapi import HTTPException
import pytest

from galpi.onedit import weekly, weekly_plan as writer
from tests.galpi.test_weekly_plan_hwpx import bridge, PERIOD, TASKS, TITLE


def test_revise_and_append_keep_reviewed_text_markers_and_styles(bridge):
    raw, _ = writer.render(bridge, None, TITLE, PERIOD, TASKS)
    reviewed = writer.revise(bridge, raw, {2: "■ 현장 설명회", 3: "- 담당자 메모 · 1월 12일 설명회"})
    lines, runs, shape = writer._outline(reviewed)
    additions = [dict(title="이행 점검", details=["1월 14일 합동 점검", "1월 15일 결과 보고"],
                      evidence=[dict(text="본문에 넣지 않을 근거")]),
                 dict(title="운영회의", details=["1월 15일 개선안 논의"])]
    changes = {6: "○ 1월 16일 응답 마감"}
    updated = writer.revise(bridge, reviewed, changes, additions=additions)
    result, styles, structure = writer._outline(updated)
    assert result == [*lines[:-1], changes[6], "■ 이행 점검", "- 1월 14일 합동 점검", "- 1월 15일 결과 보고",
                      "■ 운영회의", "- 1월 15일 개선안 논의"]
    assert styles[:6] == runs[:6] and structure[:len(shape)] == shape
    for index, source in enumerate((2, 3, 3, 2, 3), len(lines)):
        assert styles[index][1][0][0] == runs[source][1][0][0]
        assert structure[index] == shape[source]
    assert writer.paragraphs(reviewed) == lines
    assert writer.revise(bridge, updated, {}, additions=[]) == updated
    assert writer.paragraphs(writer.revise(bridge, updated, {}, additions=TASKS[:1]))[-3] == "■ 현장 설명회"


def test_no_partial_save_on_invalid_append(bridge, tmp_path):
    raw, _ = writer.render(bridge, None, TITLE, PERIOD, TASKS)
    for task in (dict(title="", details=["일정"]), dict(title="행사", details=["본문\n문단"]), {}):
        with pytest.raises(HTTPException):
            writer.revise(bridge, raw, {2: "□ 변경"}, additions=[task])
    weekly._engine(bridge.assets, tmp_path)
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync,writeFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.openExternalDocument(readFileSync(0),"hwpx");
        const i=d.getParagraphCount(0)-1;
        d.splitParagraph(0,i,d.getParagraphLength(0,i));
        d.createTable(0,i+1,0,2,3);
        writeFileSync("mixed.hwpx",d.exportHwpx());
        d.free();
    """], cwd=tmp_path, check=True, input=raw, timeout=20)
    mixed = (tmp_path / "mixed.hwpx").read_bytes()
    with pytest.raises(HTTPException):
        writer.revise(bridge, mixed, {2: "□ 변경"}, additions=TASKS)


def test_append_to_two_column_table_with_multiple_detail_paragraphs(bridge, tmp_path):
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
        for (const [i,text] of ["업무명","세부 내용","기존 업무","이전 자료"].entries())
            d.insertTextInCell(0,1,0,i,0,0,text);
        d.applyCharFormatInCell(0,1,0,2,0,0,5,JSON.stringify({bold:true,fontSize:1780}));
        d.applyParaFormatInCell(0,1,0,2,0,JSON.stringify({spacingBefore:310}));
        writeFileSync("seed.hwpx",d.exportHwpx());
        d.free();
    """], cwd=tmp_path, check=True, timeout=20)
    prior = (tmp_path / "seed.hwpx").read_bytes()
    raw, used = writer.render(bridge, prior, TITLE, PERIOD, [dict(title="회의", details=["직접 작성", "1월 12일"])])
    assert used
    updated = writer.revise(bridge, raw, {6: "1월 13일"}, additions=TASKS)
    assert writer.paragraphs(updated) == [TITLE, PERIOD, "업무명", "세부 내용", "회의", "직접 작성", "1월 13일",
                                          "현장 설명회", "1월 12일 현장 설명회 개최", "1월 14일 후속 회의",
                                          "실태조사", "1월 15일 응답 마감"]
