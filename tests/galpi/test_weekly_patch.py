"""Edit one exact paragraph without rebuilding or restyling its neighbours."""

from shutil import which
import subprocess

from fastapi import HTTPException
import pytest

from galpi.onedit import weekly, weekly_plan
from tests.galpi.test_weekly_plan_hwpx import bridge


def test_native_revision_preserves_duplicate_text_runs_and_table_addresses(bridge, tmp_path):
    weekly._engine(bridge.assets, tmp_path)
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync,writeFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.createEmpty();
        d.createBlankDocument();
        const text="○ 💡 3월 16일 설명회 80명 담당자 확인";
        const pos=Array.from(text.slice(0,text.indexOf("80"))).length;
        const bold=JSON.stringify({fontSize:1950,bold:true});
        for (const [i,value] of ["계획\\t초안","","□ 설명회",text,text,""].entries()){
            if(i) d.splitParagraph(0,i-1,d.getParagraphLength(0,i-1));
            if(value) d.insertText(0,i,0,value);
        }
        d.applyCharFormat(0,3,pos,pos+2,bold);
        d.applyParaFormat(0,3,JSON.stringify({spacingBefore:1825}));
        d.createTable(0,5,0,2,2);
        for (const [i,value] of ["업무명","세부 내용","설명회",text].entries())
            d.insertTextInCell(0,5,0,i,0,0,value);
        d.splitParagraphInCell(0,5,0,3,0,d.getCellParagraphLength(0,5,0,3,0));
        d.insertTextInCell(0,5,0,3,1,0,text);
        d.applyCharFormatInCell(0,5,0,3,1,pos,pos+2,bold);
        writeFileSync("saved.hwpx",d.exportHwpx());
        d.free();
    """], cwd=tmp_path, check=True, timeout=20)
    raw = (tmp_path / "saved.hwpx").read_bytes()
    lines = weekly_plan.paragraphs(raw)
    detail = "○ 💡 3월 16일 설명회 80명 담당자 확인"
    assert lines == ["계획\t초안", "□ 설명회", detail, detail, "업무명", "세부 내용", "설명회", detail, detail]
    changes = {2: detail.replace("16일", "17일").replace("80명", "129명"), 8: detail.replace("80명", "54명")}
    output = weekly_plan.revise(bridge, raw, changes)
    assert weekly_plan.paragraphs(output) == [changes.get(i, line) for i, line in enumerate(lines)]
    assert weekly_plan.revise(bridge, output, changes) == output
    assert weekly_plan.paragraphs(raw) == lines
    subprocess.run([which("node"), "--input-type=module", "-e", """
        import {readFileSync} from "node:fs";
        import {HwpDocument,initSync} from "./engine.mjs";
        initSync({module:readFileSync("engine.wasm")});
        const d=HwpDocument.openExternalDocument(readFileSync(0),"hwpx");
        if(JSON.parse(d.getParaPropertiesAt(0,3)).spacingBeforeUnits!==1825) throw Error("Spacing");
        const pos=Array.from("○ 💡 3월 17일 설명회 ").length;
        for(const [n,read] of [[3,i=>d.getCharPropertiesAt(0,3,i)],
                               [2,i=>d.getCellCharPropertiesAt(0,5,0,3,1,i)]])
            for(let i=-1;i<=n;i++){
                const face=JSON.parse(read(pos+i));
                if((i>=0 && i<n)!==(face.bold && face.fontSize===1950)) throw Error("Run changed");
            }
        d.free();
    """], input=output, cwd=tmp_path, check=True, timeout=20)


def test_decline_unsupported_revision_or_invalid_target(bridge):
    raw, _ = weekly_plan.render(bridge, None, "주간업무계획", "작성 기간", [dict(title="현장 점검", details=["안전 확인"])])
    for patches in ({-1: "바꿈"}, {4: "없는 문단"}, {2: ""}, {1: "문단\n추가"}):
        with pytest.raises(HTTPException):
            weekly_plan.revise(bridge, raw, patches)
    with pytest.raises(HTTPException):
        weekly_plan.revise(bridge, b"not a document", {})
